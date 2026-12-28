"""
Meta WhatsApp Business Cloud API Service (Marathi-First Intake & Alerts).

Features:
- HMAC-SHA256 webhook signature verification (`X-Hub-Signature-256`)
- Idempotent inbound message deduplication via `WhatsAppMessage.wa_message_id`
- Marathi service menu & exact required-document checklists
- DPDP Act 2023 Marathi privacy consent prompt on intake
- `माझे दाखले` (My Certificates) lookup by citizen mobile number
- Receipt & certificate-ready alerts (live Meta Cloud API or safe local mock)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import urllib.request
import uuid
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from core.models import Application, AuditLog, Citizen, Kendra, ServiceType, WhatsAppMessage

logger = logging.getLogger(__name__)

DOC_LABELS_MR = {
    "aadhaar": "आधार कार्ड (Aadhaar Card)",
    "ration_card": "रेशन कार्ड (Ration Card)",
    "pan": "पॅन कार्ड (PAN Card)",
    "photo": "पासपोर्ट साईझ फोटो (Photo)",
    "signature": "सहीचा स्पष्ट फोटो (Signature)",
    "income_proof": "तलाठी उत्पन्न दाखला / पगार स्लिप",
    "leaving_cert": "शाळा सोडल्याचा दाखला (LC)",
}

DPDP_CONSENT_MR = (
    "🔒 गोपनीयता सूचना: आपली कागदपत्रे केवळ अर्ज प्रक्रियेसाठी वापरली जातील "
    "आणि मूळ ओळखपत्रे १५ दिवसांत आपोआप हटवली जातील."
)


def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    """
    Verify Meta's `X-Hub-Signature-256: sha256=<hex>` header.
    If WHATSAPP_APP_SECRET is blank, only local DEBUG mode may bypass verification.
    """
    secret = getattr(settings, "WHATSAPP_APP_SECRET", "")
    if not secret:
        return bool(settings.DEBUG)
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    provided = signature_header.split("sha256=", 1)[1].strip()
    return hmac.compare_digest(expected, provided)


def normalize_phone(phone: str) -> str:
    cleaned = "".join(ch for ch in (phone or "") if ch.isdigit())
    if cleaned and not cleaned.startswith("91") and len(cleaned) == 10:
        cleaned = "91" + cleaned
    return f"+{cleaned}" if cleaned else (phone or "")


def send_text_message(to_number: str, text: str) -> WhatsAppMessage:
    """
    Send a WhatsApp text reply via Meta Cloud API when configured, or record
    it locally in mock mode (zero API cost during dev/testing).
    """
    normalized = normalize_phone(to_number)
    token = getattr(settings, "WHATSAPP_ACCESS_TOKEN", "")
    phone_id = getattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "")
    version = getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "v21.0")
    out_id = f"out_{uuid.uuid4().hex[:16]}"
    mode = "mock"

    if token and phone_id:
        url = f"https://graph.facebook.com/{version}/{phone_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": normalized.lstrip("+"),
            "type": "text",
            "text": {"body": text},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                out_id = body.get("messages", [{}])[0].get("id", out_id)
                mode = "cloud_api"
        except Exception as exc:  # pragma: no cover - network error fallback
            logger.warning("WhatsApp Cloud API send failed, recorded locally: %s", exc)
            mode = "mock-fallback"

    return WhatsAppMessage.objects.create(
        wa_message_id=out_id,
        direction=WhatsAppMessage.Direction.OUTBOUND,
        phone_number=normalized,
        message_type="text",
        body=text,
        delivery_mode=mode,
    )


def _get_active_services() -> list[ServiceType]:
    return list(ServiceType.objects.filter(is_active=True).order_by("name_en"))


MAX_MEDIA_BYTES = 10 * 1024 * 1024
MIME_EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
                   "application/pdf": ".pdf"}
CAPTION_HINTS = {
    "aadhaar": ("aadhaar", "aadhar", "आधार"),
    "ration_card": ("ration", "रेशन"),
    "pan": ("pan card", "पॅन"),
    "photo": ("photo", "फोटो"),
    "signature": ("signature", "sign", "सही"),
    "income_proof": ("income", "उत्पन्न", "पगार"),
    "leaving_cert": ("leaving", "शाळा"),
}


def _graph_get(url: str, limit: int) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("Media URL must be HTTPS")
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"}
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("File is too large")
    return data


def download_media(media_id: str) -> tuple[bytes, str]:
    """Meta gives a short-lived URL for a media id; both calls need the token."""
    version = settings.WHATSAPP_GRAPH_API_VERSION
    info = json.loads(_graph_get(
        f"https://graph.facebook.com/{version}/{quote(media_id, safe='')}", 64 * 1024
    ))
    return _graph_get(info["url"], MAX_MEDIA_BYTES), info.get("mime_type", "")


def _doc_type_from_caption(caption: str) -> str:
    words = (caption or "").lower()
    for doc_type, hints in CAPTION_HINTS.items():
        if any(hint in words for hint in hints):
            return doc_type
    return "auto"


def _receive_document(kendra: Kendra, phone: str, media: dict | None) -> str:
    """Save a photo or PDF into the customer's latest open application. Returns the reply."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from core.forms import DocumentUploadForm
    from core.services.intake import ingest_document

    application = (
        Application.objects.select_related("kendra", "citizen", "service_type")
        .filter(
            kendra=kendra, citizen__mobile_number=phone, citizen__consent_given_at__isnull=False,
            status__in=("draft", "docs_pending", "ready_for_review"),
        )
        .order_by("-created_at")
        .first()
    )
    if application is None:
        return "कागदपत्र पाठवण्यापूर्वी दाखला निवडा. मेनूसाठी *नमस्कार* पाठवा."
    retry = "क्षमस्व, फाईल घेता आली नाही. कृपया स्पष्ट फोटो किंवा PDF पुन्हा पाठवा."
    if not (media and media.get("id") and settings.WHATSAPP_ACCESS_TOKEN):
        return retry
    try:
        data, mime = download_media(media["id"])
        extension = MIME_EXTENSIONS.get(mime.split(";")[0])
        if not extension:
            return retry
        upload = SimpleUploadedFile(f"whatsapp{extension}", data)
        form = DocumentUploadForm({"doc_type": "other"}, {"file": upload})
        if not form.is_valid():
            return retry
        doc = ingest_document(
            application, data, upload.name, mime.split(";")[0],
            _doc_type_from_caption(media.get("caption", "")), "whatsapp-bot",
        )
    except Exception:
        logger.warning("Could not receive WhatsApp media", exc_info=True)
        return retry
    if doc.is_blurry_or_incomplete:
        return doc.quality_feedback_mr or retry
    label = DOC_LABELS_MR.get(doc.doc_type, "कागदपत्र")
    have = set(application.documents.values_list("doc_type", flat=True))
    missing = [
        DOC_LABELS_MR.get(key, key)
        for key in application.service_type.required_docs_json if key not in have
    ]
    reply = f"✅ {label} मिळाले."
    if missing:
        return reply + "\n\nअजून पाठवा:\n" + "\n".join(f"• {item}" for item in missing)
    return reply + "\n\nसर्व कागदपत्रे मिळाली. ऑपरेटर तपासणी करतील."


def _build_menu_message(services: list[ServiceType]) -> str:
    lines = ["नमस्कार! आपले सरकार सेवा केंद्रात आपले स्वागत आहे. 🙏", ""]
    lines.append("कृपया आवश्यक दाखल्याचा क्रमांक पाठवा:")
    for idx, svc in enumerate(services, start=1):
        lines.append(f"{idx}. {svc.name_mr} ({svc.name_en})")
    lines.append("")
    lines.append("📄 तयार दाखले पाहण्यासाठी *माझे दाखले* टाइप करा.")
    lines.append(DPDP_CONSENT_MR)
    return "\n".join(lines)


def _build_checklist_message(service: ServiceType, app_id: str) -> str:
    docs = service.required_docs_json or []
    lines = [
        f"✅ *{service.name_mr}* ({service.name_en}) साठी अर्ज सुरू झाला आहे.",
        f"अर्ज संदर्भ क्रमांक: `{app_id[:8]}`",
        "",
        "कृपया खालील कागदपत्रांचे स्पष्ट फोटो किंवा PDF पाठवा:",
    ]
    for i, doc_key in enumerate(docs, start=1):
        lines.append(f"{i}. {DOC_LABELS_MR.get(doc_key, doc_key)}")
    lines.append("")
    lines.append("टीप: फोटो अस्पष्ट असल्यास पुन्हा पाठवण्याची सूचना दिली जाईल.")
    lines.append(DPDP_CONSENT_MR)
    return "\n".join(lines)


def _build_my_certificates_message(phone_number: str, kendra: Kendra) -> str:
    apps = (
        Application.objects.select_related("service_type", "citizen")
        .filter(citizen__mobile_number=phone_number, kendra=kendra)
        .order_by("-created_at")[:5]
    )
    if not apps:
        return (
            "आपल्या मोबाईल नंबरवर सध्या कोणतेही अर्ज आढळले नाहीत.\n"
            "नवीन अर्जासाठी *नमस्कार* टाइप करा."
        )

    lines = ["📄 *आपले अलीकडील अर्ज आणि दाखले:*", ""]
    for app in apps:
        portal_id = app.portal_application_id or "प्रक्रियेत"
        lines.append(
            f"• {app.service_type.name_mr} — स्थिती: *{app.get_status_display()}* | ID: `{portal_id}`"
        )
    lines.append("")
    lines.append("नवीन अर्जासाठी *मेनू* किंवा *1/2/3* पाठवा.")
    return "\n".join(lines)


def handle_incoming_message(
    wa_message_id: str, from_number: str, text: str, message_type: str = "text",
    kendra: Kendra | None = None, media: dict | None = None,
) -> tuple[bool, WhatsAppMessage | None]:
    """
    Process a single inbound WhatsApp message idempotently.

    Returns:
        (processed, outbound_reply) — processed=False if duplicate wa_message_id.
    """
    normalized = normalize_phone(from_number)

    # Idempotency guard: ignore duplicate retries from Meta webhooks
    if WhatsAppMessage.objects.filter(wa_message_id=wa_message_id).exists():
        return False, None

    WhatsAppMessage.objects.create(
        wa_message_id=wa_message_id,
        direction=WhatsAppMessage.Direction.INBOUND,
        phone_number=normalized,
        message_type=message_type,
        body=text or "",
        delivery_mode="cloud_api" if settings.WHATSAPP_ACCESS_TOKEN else "mock",
    )

    if kendra is None and settings.DEBUG:
        kendra = Kendra.objects.filter(is_active=True).first()
    if kendra is None:
        logger.warning("Ignoring WhatsApp intake without a mapped Kendra workspace.")
        return False, None

    cleaned = (text or "").strip()
    lower = cleaned.lower()

    citizen = Citizen.objects.filter(kendra=kendra, mobile_number=normalized).select_related(
        "pending_service_type"
    ).first()
    if citizen and citizen.pending_service_type_id:
        if lower in {"हो", "yes", "agree", "i agree"}:
            chosen_pending = citizen.pending_service_type
            citizen.consent_given_at = timezone.now()
            citizen.pending_service_type = None
            citizen.save(update_fields=["consent_given_at", "pending_service_type"])
            app = Application.objects.create(
                kendra=kendra, citizen=citizen, service_type=chosen_pending,
                status=Application.Status.DRAFT,
            )
            AuditLog.objects.create(
                kendra=kendra, application=app, actor="whatsapp-bot",
                action="whatsapp_intake_created",
                details={"service": chosen_pending.slug, "from": normalized, "consent": "explicit"},
            )
            reply = send_text_message(
                normalized, _build_checklist_message(chosen_pending, str(app.id))
            )
            return True, reply
        if lower in {"नाही", "no", "decline"}:
            citizen.pending_service_type = None
            citizen.save(update_fields=["pending_service_type"])
            return True, send_text_message(normalized, "ठीक आहे. आपली सहमती नोंदवली नाही आणि अर्ज तयार केलेला नाही.")
        return True, send_text_message(
            normalized, "कृपया गोपनीयता सूचनेसाठी *हो* किंवा *नाही* असे उत्तर द्या. सहमती मिळेपर्यंत अर्ज तयार होणार नाही."
        )

    if message_type in ("image", "document"):
        return True, send_text_message(normalized, _receive_document(kendra, normalized, media))

    # 1. Citizen asks for ready certificates / status
    if any(kw in lower for kw in ("माझे दाखले", "दखले", "my cert", "status", "daakhle")):
        reply = send_text_message(normalized, _build_my_certificates_message(normalized, kendra))
        return True, reply

    services = _get_active_services()

    # 2. Citizen picks a service from the numbered menu
    chosen: ServiceType | None = None
    if cleaned.isdigit():
        idx = int(cleaned) - 1
        if 0 <= idx < len(services):
            chosen = services[idx]
    else:
        for svc in services:
            if svc.name_mr in cleaned or svc.name_en.lower() in lower:
                chosen = svc
                break

    if chosen is not None:
        citizen, _ = Citizen.objects.get_or_create(
            kendra=kendra,
            mobile_number=normalized,
        )
        if not citizen.consent_given_at:
            citizen.pending_service_type = chosen
            citizen.save(update_fields=["pending_service_type"])
            consent_prompt = (
                f"{DPDP_CONSENT_MR}\n\n"
                "अर्ज तयार करण्यासाठी वरील सूचना वाचून सहमती असल्यास *हो* पाठवा. "
                "सहमती नसेल तर *नाही* पाठवा. सहमतीपूर्वी अर्ज तयार केला जाणार नाही."
            )
            return True, send_text_message(normalized, consent_prompt)

        app = Application.objects.create(
            kendra=kendra,
            citizen=citizen,
            service_type=chosen,
            status=Application.Status.DRAFT,
        )
        AuditLog.objects.create(
            kendra=kendra,
            application=app,
            actor="whatsapp-bot",
            action="whatsapp_intake_created",
            details={"service": chosen.slug, "from": normalized, "consent": "previously_recorded"},
        )
        reply = send_text_message(
            normalized, _build_checklist_message(chosen, str(app.id))
        )
        return True, reply

    # 4. Default Marathi service menu
    reply = send_text_message(normalized, _build_menu_message(services))
    return True, reply


def send_receipt_notification(application: Application) -> WhatsAppMessage:
    """Send Marathi receipt alert after operator logs the Portal Application ID."""
    msg = (
        f"✅ *अर्ज सादर झाला!*\n"
        f"सेवा: {application.service_type.name_mr} ({application.service_type.name_en})\n"
        f"पोर्टल अर्ज क्रमांक: `{application.portal_application_id}`\n\n"
        f"दाखला तयार झाल्यावर तो थेट या WhatsApp वर पाठवला जाईल. "
        f"कधीही स्थिती पाहण्यासाठी *माझे दाखले* टाइप करा."
    )
    return send_text_message(application.citizen.mobile_number, msg)


def send_certificate_ready_notification(application: Application) -> WhatsAppMessage:
    """Send Marathi alert when operator uploads the final ready PDF certificate."""
    msg = (
        f"🎉 *आपला दाखला तयार आहे!*\n"
        f"सेवा: {application.service_type.name_mr} ({application.service_type.name_en})\n"
        f"पोर्टल अर्ज क्रमांक: `{application.portal_application_id or '—'}`\n\n"
        f"केंद्रावरून डाउनलोड करून घ्या किंवा *माझे दाखले* टाइप करा."
    )
    return send_text_message(application.citizen.mobile_number, msg)
