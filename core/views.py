import json
import logging
import uuid
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .forms import ApplicationReviewForm, DocumentUploadForm, NewApplicationForm
from .models import Application, AuditLog, Citizen, Document, Kendra, KendraMembership, WhatsAppMessage
from .services.desktop_export import build_workbook, sync_application_folder
from .services.intake import ingest_document
from .services.whatsapp_service import (
    handle_incoming_message,
    normalize_phone,
    send_certificate_ready_notification,
    send_receipt_notification,
    verify_webhook_signature,
)

logger = logging.getLogger(__name__)


def _local_demo(request) -> bool:
    host = request.get_host().rsplit(":", 1)[0]
    return settings.DEBUG and host in ("localhost", "127.0.0.1", "testserver")


def operator_required(view):
    """Require an authenticated operator in production; keep local demo friction low."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if _local_demo(request) or request.user.is_authenticated:
            return view(request, *args, **kwargs)
        if request.path.startswith("/api/") or request.path.startswith("/documents/"):
            return _with_extension_cors(
                JsonResponse({"error": "Authentication required"}, status=401), request
            )
        return redirect_to_login(request.get_full_path(), "/operator-login/")
    return wrapped


def _visible_kendra_ids(user):
    if user.is_superuser:
        return Kendra.objects.all().values_list("pk", flat=True)
    if user.is_authenticated:
        return KendraMembership.objects.filter(
            user=user
        ).values_list("kendra_id", flat=True)
    if settings.DEBUG:  # only reachable through _local_demo
        return Kendra.objects.filter(is_active=True).values_list("pk", flat=True)
    return Kendra.objects.none().values_list("pk", flat=True)


@operator_required
def dashboard(request):
    query = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()

    visible_kendra_ids = _visible_kendra_ids(request.user)
    apps = Application.objects.select_related("kendra", "citizen", "service_type").filter(kendra_id__in=visible_kendra_ids)
    if query:
        apps = apps.filter(
            Q(applicant_name_en__icontains=query)
            | Q(applicant_name_mr__icontains=query)
            | Q(citizen__mobile_number__icontains=query)
            | Q(portal_application_id__icontains=query)
        )
    if status_filter:
        apps = apps.filter(status=status_filter)

    all_apps = Application.objects.filter(kendra_id__in=visible_kendra_ids)
    metrics = {
        "total": all_apps.count(),
        "review": all_apps.filter(status=Application.Status.READY_FOR_REVIEW).count(),
        "approved": all_apps.filter(status=Application.Status.APPROVED).count(),
        "submitted": all_apps.filter(status=Application.Status.SUBMITTED).count(),
        "ready": all_apps.filter(
            status__in=(Application.Status.READY, Application.Status.DELIVERED)
        ).count(),
    }

    apps = list(apps.prefetch_related("documents")[:200])
    for app in apps:
        received = {d.doc_type for d in app.documents.all()}
        app.checklist = [
            (Document.DocType(key).label, key in received)
            for key in app.service_type.required_docs_json if key in Document.DocType.values
        ]
        app.received_count = sum(done for _, done in app.checklist)

    return render(
        request,
        "core/dashboard.html",
        {
            "applications": apps,
            "metrics": metrics,
            "query": query,
            "status_filter": status_filter,
            "status_choices": Application.Status.choices,
            "gemini_live": bool(settings.GEMINI_API_KEY),
        },
    )


@operator_required
def export_register(request):
    """All visible applications as one Excel sheet."""
    rows = Application.objects.select_related("citizen", "service_type").filter(
        kendra_id__in=_visible_kendra_ids(request.user)
    )
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="register-{timezone.localdate()}.xlsx"'
    build_workbook(rows).save(response)
    return response


@operator_required
def application_create(request):
    if request.method == "POST":
        form = NewApplicationForm(request.POST, user=request.user)
        if form.is_valid():
            kendra = form.cleaned_data["kendra"]
            service_type = form.cleaned_data["service_type"]
            mobile = form.cleaned_data["mobile_number"].strip()

            citizen, _ = Citizen.objects.get_or_create(
                kendra=kendra,
                mobile_number=mobile,
                defaults={"consent_given_at": timezone.now()},
            )
            if not citizen.consent_given_at:
                citizen.consent_given_at = timezone.now()
                citizen.save(update_fields=["consent_given_at"])

            application = Application.objects.create(
                kendra=kendra,
                citizen=citizen,
                service_type=service_type,
                status=Application.Status.DRAFT,
            )
            AuditLog.objects.create(
                kendra=kendra,
                application=application,
                actor=request.user.username if request.user.is_authenticated else "operator",
                action="application_created",
                details={"service": service_type.slug, "mobile": mobile},
            )
            sync_application_folder(application)
            messages.success(request, "Application created. Upload citizen documents below.")
            return redirect("application_detail", pk=application.pk)
    else:
        form = NewApplicationForm(user=request.user)

    return render(request, "core/application_create.html", {"form": form})


@operator_required
def application_detail(request, pk):
    application = get_object_or_404(
        Application.objects.select_related("kendra", "citizen", "service_type").filter(
            kendra_id__in=_visible_kendra_ids(request.user)
        ),
        pk=pk,
    )
    upload_form = DocumentUploadForm()
    review_form = ApplicationReviewForm(instance=application)

    if request.method == "POST":
        if "upload_doc" in request.POST:
            upload_form = DocumentUploadForm(request.POST, request.FILES)
            if upload_form.is_valid():
                doc_type = upload_form.cleaned_data["doc_type"]
                uploaded = upload_form.cleaned_data["file"]
                raw_bytes = uploaded.read()

                actor = request.user.username if request.user.is_authenticated else "operator"
                try:
                    doc = ingest_document(
                        application, raw_bytes, uploaded.name,
                        uploaded.content_type or "image/jpeg", doc_type, actor,
                    )
                except Exception:
                    logger.warning("Could not process upload", exc_info=True)
                    messages.error(request, "This file is damaged or not a readable image/PDF.")
                    return redirect("application_detail", pk=application.pk)
                if doc.doc_type == Document.DocType.FINAL_CERT:
                    send_certificate_ready_notification(application)
                messages.success(
                    request,
                    f"Uploaded {doc.get_doc_type_display()}: "
                    f"{doc.raw_size_kb} KB → {doc.processed_size_kb} KB ({doc.portal_preset_used})",
                )
                return redirect("application_detail", pk=application.pk)

        elif "save_review" in request.POST or "approve_app" in request.POST:
            review_form = ApplicationReviewForm(request.POST, instance=application)
            if review_form.is_valid():
                app = review_form.save(commit=False)
                if "approve_app" in request.POST:
                    app.status = Application.Status.APPROVED
                    app.approved_at = timezone.now()
                    if request.user.is_authenticated:
                        app.reviewed_by = request.user
                    action_name = "application_approved"
                    messages.success(request, "Application approved and ready for Chrome Extension auto-fill.")
                elif app.portal_application_id and app.status == Application.Status.APPROVED:
                    app.status = Application.Status.SUBMITTED
                    app.submitted_at = timezone.now()
                    action_name = "application_submitted"
                    send_receipt_notification(app)
                    messages.success(request, "Portal Application ID logged & Marathi WhatsApp receipt sent.")
                else:
                    action_name = "application_updated"
                    messages.success(request, "Application details saved.")
                app.save()
                sync_application_folder(app)
                AuditLog.objects.create(
                    kendra=app.kendra,
                    application=app,
                    actor=request.user.username if request.user.is_authenticated else "operator",
                    action=action_name,
                    details={"portal_application_id": app.portal_application_id},
                )
                return redirect("application_detail", pk=application.pk)

    return render(
        request,
        "core/application_detail.html",
        {
            "application": application,
            "documents": application.documents.all(),
            "upload_form": upload_form,
            "review_form": review_form,
            "audit_logs": application.audit_logs.all()[:10],
            "gemini_live": bool(settings.GEMINI_API_KEY),
        },
    )


def _with_extension_cors(response, request):
    """CORS for local development only. In production the extension uses host permissions."""
    if not settings.DEBUG:
        return response
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Content-Type"
    return response


def mock_portal(request):
    """Safe local test harness simulating an Aaple Sarkar / MahaOnline form."""
    return render(request, "core/mock_portal.html")


@operator_required
def applications_list_api(request):
    """Lightweight JSON list of approved/review-ready applications for the Chrome Extension."""
    apps = (
        Application.objects.select_related("service_type", "citizen")
        .filter(
            kendra_id__in=_visible_kendra_ids(request.user),
            status__in=(
                Application.Status.APPROVED,
                Application.Status.READY_FOR_REVIEW,
            )
        )
        .order_by("-updated_at")[:25]
    )
    data = [
        {
            "id": str(a.id),
            "applicant_name_en": a.applicant_name_en or a.citizen.mobile_number,
            "service_name_en": a.service_type.name_en,
            "status": a.status,
            "mobile_number": a.citizen.mobile_number,
        }
        for a in apps
    ]
    return _with_extension_cors(JsonResponse({"applications": data}), request)


@operator_required
def download_processed_document(request, doc_id):
    """Serve processed file from private_media safely (no public media URL)."""
    doc = get_object_or_404(
        Document.objects.select_related("application").filter(
            application__kendra_id__in=_visible_kendra_ids(request.user)
        ), pk=doc_id
    )
    if not doc.processed_file_path:
        raise Http404("Document file has been purged per privacy policy.")

    media_root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    target = (media_root / doc.processed_file_path).resolve()
    if media_root not in target.parents or not target.is_file():
        raise Http404("File not found.")

    response = FileResponse(
        open(target, "rb"),
        as_attachment=True,
        filename=doc.sanitized_filename,
        content_type=doc.processed_mime or "application/octet-stream",
    )
    return _with_extension_cors(response, request)


@operator_required
def autofill_payload_api(request, pk):
    """
    JSON payload consumed by the Week 3 Chrome Extension (Manifest V3).
    Includes verified form fields, portal selector mapping, and document download URLs.
    """
    application = get_object_or_404(
        Application.objects.select_related("service_type", "citizen").filter(
            kendra_id__in=_visible_kendra_ids(request.user)
        ),
        pk=pk,
    )
    payload = {
        "application_id": str(application.id),
        "service_slug": application.service_type.slug,
        "service_name_en": application.service_type.name_en,
        "service_name_mr": application.service_type.name_mr,
        "status": application.status,
        "selector_map": application.service_type.portal_selector_map,
        "fields": {
            "applicant_name_en": application.applicant_name_en,
            "applicant_name_mr": application.applicant_name_mr,
            "date_of_birth": application.date_of_birth.isoformat() if application.date_of_birth else "",
            "gender": application.gender,
            "district": application.district,
            "taluka": application.taluka,
            "village": application.village,
            "pincode": application.pincode,
            "annual_income": application.annual_income,
            "address": application.address,
            "mobile_number": application.citizen.mobile_number,
        },
        "file_selectors": {
            "photo": "#filePhoto",
            "signature": "#fileSignature",
            "aadhaar": "#fileAadhaar",
            "ration_card": "#fileRationCard",
            "income_proof": "#fileIncomeProof",
        },
        "documents": [
            {
                "doc_type": doc.doc_type,
                "filename": doc.sanitized_filename,
                "mime_type": doc.processed_mime,
                "size_kb": doc.processed_size_kb,
                "download_url": request.build_absolute_uri(
                    f"/documents/{doc.id}/download/"
                ),
            }
            for doc in application.documents.filter(raw_deleted_at__isnull=True)
            if doc.processed_file_path
        ],
    }
    return _with_extension_cors(JsonResponse(payload), request)


@require_POST
@operator_required
def delete_application_raw_docs(request, pk):
    """Manual privacy purge trigger for a single application (keeps final cert)."""
    application = get_object_or_404(
        Application.objects.filter(kendra_id__in=_visible_kendra_ids(request.user)), pk=pk
    )
    media_root = Path(settings.PRIVATE_MEDIA_ROOT)
    now = timezone.now()
    count = 0
    for doc in application.documents.filter(raw_deleted_at__isnull=True).exclude(
        doc_type=Document.DocType.FINAL_CERT
    ):
        for rel in (doc.raw_file_path, doc.processed_file_path):
            if rel:
                p = media_root / rel
                if p.exists() and p.is_file():
                    p.unlink()
        doc.raw_file_path = ""
        doc.processed_file_path = ""
        doc.raw_deleted_at = now
        doc.save(update_fields=["raw_file_path", "processed_file_path", "raw_deleted_at"])
        count += 1
    AuditLog.objects.create(
        kendra=application.kendra,
        application=application,
        actor=request.user.username if request.user.is_authenticated else "operator",
        action="manual_privacy_purge",
        details={"deleted_count": count},
    )
    sync_application_folder(application)
    messages.success(request, f"Deleted {count} raw identity document(s) immediately.")
    return redirect("application_detail", pk=application.pk)


@csrf_exempt
def whatsapp_webhook(request):
    """
    Meta WhatsApp Business Cloud API webhook.
    - GET: Verification handshake (`hub.mode`, `hub.verify_token`, `hub.challenge`)
    - POST: HMAC-SHA256 signature verification + idempotent message processing
    """
    if request.method == "GET":
        mode = request.GET.get("hub.mode")
        token = request.GET.get("hub.verify_token")
        challenge = request.GET.get("hub.challenge", "")
        if mode == "subscribe" and token == settings.WHATSAPP_VERIFY_TOKEN:
            return HttpResponse(challenge, content_type="text/plain", status=200)
        return HttpResponse("Forbidden", status=403)

    if request.method == "POST":
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not verify_webhook_signature(request.body, signature):
            return JsonResponse({"error": "Invalid signature"}, status=403)

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        processed_count = 0
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                display_number = (value.get("metadata") or {}).get("display_phone_number", "")
                normalized_display_number = normalize_phone(display_number)
                matches = [
                    workspace for workspace in Kendra.objects.filter(is_active=True).exclude(whatsapp_number="")
                    if normalize_phone(workspace.whatsapp_number) == normalized_display_number
                ]
                mapped_kendra = matches[0] if len(matches) == 1 else None
                if len(matches) > 1:
                    logger.warning("WhatsApp business number is mapped to multiple Kendra workspaces.")
                for msg in value.get("messages", []):
                    wa_id = msg.get("id", "")
                    from_number = msg.get("from", "")
                    msg_type = msg.get("type", "text")
                    text_body = ""
                    media = None
                    if msg_type == "text":
                        text_body = (msg.get("text") or {}).get("body", "")
                    elif msg_type in ("image", "document"):
                        media = msg.get(msg_type) or None
                    if wa_id and from_number:
                        did_process, _ = handle_incoming_message(
                            wa_id, from_number, text_body, message_type=msg_type, kendra=mapped_kendra, media=media
                        )
                        if did_process:
                            processed_count += 1

        return JsonResponse({"status": "ok", "processed": processed_count})

    return HttpResponse("Method not allowed", status=405)


@operator_required
def whatsapp_simulator(request):
    """Local browser simulator to test Marathi WhatsApp intake & lookup at ₹0."""
    if not settings.DEBUG and not request.user.is_superuser:
        raise Http404("The WhatsApp simulator is available only in local development.")
    active_phone = normalize_phone(
        request.POST.get("phone_number")
        or request.GET.get("phone")
        or "+919876543210"
    )
    if request.method == "POST":
        text = (request.POST.get("message_text") or "").strip()
        if text:
            handle_incoming_message(
                f"sim_{uuid.uuid4().hex[:14]}", active_phone, text, message_type="text",
                kendra=Kendra.objects.filter(is_active=True).first(),
            )
            return redirect(f"/whatsapp-simulator/?phone={active_phone.replace('+', '%2B')}")

    chat_messages = WhatsAppMessage.objects.filter(phone_number=active_phone).order_by(
        "created_at"
    )
    return render(
        request,
        "core/whatsapp_simulator.html",
        {
            "active_phone": active_phone,
            "chat_messages": chat_messages,
            "cloud_api_live": bool(
                settings.WHATSAPP_ACCESS_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID
            ),
            "quick_replies": ["नमस्कार", "1", "2", "3", "माझे दाखले"],
        },
    )


def healthz(request):
    """Lightweight liveness endpoint for Docker / VPS uptime monitors."""
    return JsonResponse({"status": "ok", "service": "kendra-automate"})


