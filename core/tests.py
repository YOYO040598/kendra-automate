import io
import tempfile
from unittest import mock
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image

from .models import Application, Citizen, Document, Kendra, KendraMembership, ServiceType
from .services.desktop_export import build_workbook
from .services.ocr_service import extract_document_data
from .services.document_processor import process_document_for_portal, sanitize_filename
from .services.mismatch_detector import detect_mismatches, mask_aadhaar
from .services.whatsapp_service import handle_incoming_message, _build_my_certificates_message


def _make_sample_image_bytes(width=800, height=1000, color=(40, 90, 140)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    # Add light pixel variance so JPEG compression produces realistic byte sizes
    pixels = img.load()
    for y in range(0, height, 4):
        for x in range(0, width, 4):
            pixels[x, y] = ((x * 7) % 255, (y * 5) % 255, (x + y) % 255)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


class DocumentProcessorTests(TestCase):
    def test_sanitize_filename_removes_special_chars(self):
        name = sanitize_filename("My Aadhaar & Card (Final)!.pdf", "aadhaar", "pdf")
        self.assertTrue(name.startswith("aadhaar_"))
        self.assertTrue(name.endswith(".pdf"))
        self.assertNotIn(" ", name)
        self.assertNotIn("&", name)

    def test_photo_preset_matches_aaple_sarkar_spec(self):
        raw = _make_sample_image_bytes(900, 1200)
        res = process_document_for_portal(raw, "selfie.jpg", "photo")
        self.assertEqual(res.mime_type, "image/jpeg")
        self.assertLessEqual(res.processed_size_kb, 20.0)
        self.assertGreaterEqual(res.processed_size_kb, 1.0)
        out_img = Image.open(io.BytesIO(res.content))
        self.assertEqual(out_img.size, (160, 212))

    def test_signature_preset_matches_aaple_sarkar_spec(self):
        raw = _make_sample_image_bytes(1000, 300, color=(240, 240, 240))
        res = process_document_for_portal(raw, "sign.png", "signature")
        self.assertEqual(res.mime_type, "image/jpeg")
        self.assertLessEqual(res.processed_size_kb, 20.0)
        out_img = Image.open(io.BytesIO(res.content))
        self.assertEqual(out_img.size, (256, 64))

    def test_image_converted_to_supporting_pdf_under_256kb(self):
        raw = _make_sample_image_bytes(1800, 2400)
        res = process_document_for_portal(raw, "aadhaar front.jpg", "aadhaar")
        self.assertEqual(res.mime_type, "application/pdf")
        self.assertTrue(res.content.startswith(b"%PDF"))
        self.assertLess(res.processed_size_kb, 256.0)


class PrivacyAndMismatchTests(TestCase):
    def test_mask_aadhaar(self):
        self.assertEqual(mask_aadhaar("1234 5678 9012"), "XXXX-XXXX-9012")
        self.assertEqual(mask_aadhaar("4821"), "XXXX-XXXX-4821")
        self.assertEqual(mask_aadhaar(""), "")

    def test_detect_mismatches_flags_name_and_dob(self):
        warnings = detect_mismatches([
            {
                "doc_label": "Aadhaar",
                "extracted_data": {"full_name_en": "Yogesh Patil", "date_of_birth": "1998-05-04"},
            },
            {
                "doc_label": "Ration Card",
                "extracted_data": {"full_name_en": "Suresh Deshmukh", "date_of_birth": "1997-01-01"},
            },
        ])
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any("Name mismatch" in w for w in warnings))
        self.assertTrue(any("DOB mismatch" in w for w in warnings))


@override_settings(DEBUG=True)
class WorkflowIntegrationTests(TestCase):
    def setUp(self):
        call_command("seed_demo")
        self.kendra = Kendra.objects.first()
        self.service = ServiceType.objects.get(slug="income-certificate")

    def test_operator_cannot_access_another_kendras_applications(self):
        from django.contrib.auth import get_user_model
        user_model = get_user_model()
        operator_a = user_model.objects.create_user(username="operator-a", password="test-password-123")
        operator_b = user_model.objects.create_user(username="operator-b", password="test-password-123")
        kendra_b = Kendra.objects.create(name="Other Kendra", code="other-kendra")
        KendraMembership.objects.create(user=operator_a, kendra=self.kendra)
        KendraMembership.objects.create(user=operator_b, kendra=kendra_b)
        citizen_a = Citizen.objects.create(kendra=self.kendra, mobile_number="+919800000001")
        citizen_b = Citizen.objects.create(kendra=kendra_b, mobile_number="+919800000002")
        app_a = Application.objects.create(kendra=self.kendra, citizen=citizen_a, service_type=self.service, status=Application.Status.APPROVED)
        app_b = Application.objects.create(kendra=kendra_b, citizen=citizen_b, service_type=self.service, status=Application.Status.APPROVED)

        with override_settings(DEBUG=False):
            self.client.force_login(operator_a)
            response = self.client.get(reverse("application_detail", args=[app_b.pk]))
            self.assertEqual(response.status_code, 404)
            listed = self.client.get(reverse("applications_list_api"))
            self.assertEqual([row["id"] for row in listed.json()["applications"]], [str(app_a.pk)])

    def test_operator_data_requires_login_in_production(self):
        with override_settings(DEBUG=False):
            dashboard = self.client.get(reverse("dashboard"))
            self.assertEqual(dashboard.status_code, 302)
            self.assertIn("/operator-login/", dashboard["Location"])

            api = self.client.get(reverse("applications_list_api"))
            self.assertEqual(api.status_code, 401)

            from django.contrib.auth import get_user_model
            user = get_user_model().objects.create_user(username="operator-test", password="test-password-123")
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
            self.assertEqual(self.client.get(reverse("applications_list_api")).status_code, 200)

    def test_full_intake_upload_review_autofill_api(self):
        # 1. Create application via intake form
        resp = self.client.post(
            reverse("application_create"),
            {
                "kendra": str(self.kendra.pk),
                "service_type": str(self.service.pk),
                "mobile_number": "+919876543210",
                "consent_confirmed": "on",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        app = Application.objects.first()
        self.assertIsNotNone(app)
        self.assertIsNotNone(app.citizen.consent_given_at)

        # 2. Upload an Aadhaar image (runs resizer + mock Gemini OCR)
        sample_file = SimpleUploadedFile(
            "aadhaar test!.jpg", _make_sample_image_bytes(800, 1000), content_type="image/jpeg"
        )
        self.client.post(
            reverse("application_detail", args=[app.pk]),
            {"upload_doc": "1", "doc_type": "aadhaar", "file": sample_file},
            follow=True,
        )
        app.refresh_from_db()
        self.assertEqual(app.status, Application.Status.READY_FOR_REVIEW)
        self.assertEqual(app.applicant_name_en, "Yogesh Ramesh Patil")
        self.assertEqual(app.masked_aadhaar, "XXXX-XXXX-4821")

        # 3. Approve application
        self.client.post(
            reverse("application_detail", args=[app.pk]),
            {
                "approve_app": "1",
                "applicant_name_en": app.applicant_name_en,
                "applicant_name_mr": app.applicant_name_mr,
                "date_of_birth": "1998-05-04",
                "gender": app.gender,
                "district": app.district,
                "taluka": app.taluka,
                "village": app.village,
                "pincode": app.pincode,
                "annual_income": "95000",
                "masked_aadhaar": app.masked_aadhaar,
                "address": app.address,
                "portal_application_id": "",
                "operator_notes": "",
            },
            follow=True,
        )
        app.refresh_from_db()
        self.assertEqual(app.status, Application.Status.APPROVED)

        # 4. Verify Chrome Extension JSON payload API
        api_resp = self.client.get(reverse("autofill_payload_api", args=[app.pk]))
        self.assertEqual(api_resp.status_code, 200)
        data = api_resp.json()
        self.assertEqual(data["fields"]["applicant_name_en"], "Yogesh Ramesh Patil")
        self.assertIn("applicant_name_en", data["selector_map"])
        self.assertEqual(len(data["documents"]), 1)

    def test_purge_expired_docs_keeps_final_cert(self):
        citizen = Citizen.objects.create(kendra=self.kendra, mobile_number="+919111111111")
        app = Application.objects.create(
            kendra=self.kendra, citizen=citizen, service_type=self.service
        )
        media_dir = Path(settings.PRIVATE_MEDIA_ROOT) / str(app.id)
        media_dir.mkdir(parents=True, exist_ok=True)
        raw_path = media_dir / "expired_aadhaar.pdf"
        raw_path.write_bytes(b"%PDF-1.4 fake")
        cert_path = media_dir / "final_cert.pdf"
        cert_path.write_bytes(b"%PDF-1.4 cert")

        expired_doc = Document.objects.create(
            application=app,
            doc_type=Document.DocType.AADHAAR,
            original_filename="aadhaar.pdf",
            sanitized_filename="expired_aadhaar.pdf",
            processed_file_path=f"{app.id}/expired_aadhaar.pdf",
            expires_at=timezone.now() - timedelta(days=1),
        )
        final_doc = Document.objects.create(
            application=app,
            doc_type=Document.DocType.FINAL_CERT,
            original_filename="cert.pdf",
            sanitized_filename="final_cert.pdf",
            processed_file_path=f"{app.id}/final_cert.pdf",
            expires_at=None,
        )

        call_command("purge_expired_docs")
        expired_doc.refresh_from_db()
        final_doc.refresh_from_db()
        self.assertIsNotNone(expired_doc.raw_deleted_at)
        self.assertFalse(raw_path.exists())
        self.assertIsNone(final_doc.raw_deleted_at)
        self.assertTrue(cert_path.exists())

    def test_mock_portal_and_applications_list_api(self):
        citizen = Citizen.objects.create(kendra=self.kendra, mobile_number="+919222222222")
        app = Application.objects.create(
            kendra=self.kendra,
            citizen=citizen,
            service_type=self.service,
            applicant_name_en="Yogesh Ramesh Patil",
            status=Application.Status.APPROVED,
        )
        portal_resp = self.client.get(reverse("mock_portal"))
        self.assertEqual(portal_resp.status_code, 200)
        self.assertContains(portal_resp, "MOCK Aaple Sarkar")
        self.assertContains(portal_resp, "ddlDistrict")

        list_resp = self.client.get(reverse("applications_list_api"))
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(list_resp["Access-Control-Allow-Origin"], "*")
        items = list_resp.json()["applications"]
        self.assertTrue(any(item["id"] == str(app.id) for item in items))


@override_settings(DEBUG=True)
class WhatsAppWebhookTests(TestCase):
    def setUp(self):
        call_command("seed_demo")
        self.kendra = Kendra.objects.first()
        self.service = ServiceType.objects.get(slug="income-certificate")

    def test_whatsapp_intake_waits_for_explicit_privacy_consent(self):
        phone = "+919876543210"
        handled, _ = handle_incoming_message("wa-consent-choice", phone, "1")
        self.assertTrue(handled)
        citizen = Citizen.objects.get(kendra=self.kendra, mobile_number=phone)
        self.assertIsNone(citizen.consent_given_at)
        self.assertIsNotNone(citizen.pending_service_type_id)
        self.assertFalse(Application.objects.filter(citizen=citizen).exists())

        handled, _ = handle_incoming_message("wa-consent-accept", phone, "हो")
        self.assertTrue(handled)
        citizen.refresh_from_db()
        self.assertIsNotNone(citizen.consent_given_at)
        self.assertIsNone(citizen.pending_service_type_id)
        self.assertTrue(Application.objects.filter(citizen=citizen).exists())

    def test_whatsapp_certificate_lookup_is_kendra_scoped(self):
        other = Kendra.objects.create(name="Second Kendra", code="second-kendra")
        other_service = ServiceType.objects.create(
            slug="other-private-service",
            name_en="Second Secret Service",
            name_mr="दुसरी सेवा",
        )
        phone = "+919876543219"
        first_citizen = Citizen.objects.create(kendra=self.kendra, mobile_number=phone)
        other_citizen = Citizen.objects.create(kendra=other, mobile_number=phone)
        Application.objects.create(kendra=self.kendra, citizen=first_citizen, service_type=self.service)
        Application.objects.create(kendra=other, citizen=other_citizen, service_type=other_service)

        message = _build_my_certificates_message(phone, self.kendra)
        self.assertIn(self.service.name_mr, message)
        self.assertNotIn(other_service.name_mr, message)

    def _build_meta_payload(self, wa_id: str, from_num: str, text: str) -> bytes:
        import json

        return json.dumps({
            "object": "whatsapp_business_account",
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{
                            "id": wa_id,
                            "from": from_num,
                            "type": "text",
                            "text": {"body": text},
                        }]
                    }
                }]
            }],
        }).encode("utf-8")

    def test_get_webhook_verification(self):
        with self.settings(WHATSAPP_VERIFY_TOKEN="secret-token-123"):
            ok = self.client.get(
                reverse("whatsapp_webhook"),
                {"hub.mode": "subscribe", "hub.verify_token": "secret-token-123", "hub.challenge": "998877"},
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.content.decode(), "998877")

            bad = self.client.get(
                reverse("whatsapp_webhook"),
                {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "998877"},
            )
            self.assertEqual(bad.status_code, 403)

    def test_post_signature_verification_and_idempotency(self):
        import hashlib
        import hmac
        from .models import WhatsAppMessage

        secret = "my-app-secret"
        body = self._build_meta_payload("wamid.TEST001", "919876543210", "1")
        valid_sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

        with self.settings(WHATSAPP_APP_SECRET=secret):
            bad = self.client.post(
                reverse("whatsapp_webhook"), data=body, content_type="application/json",
                HTTP_X_HUB_SIGNATURE_256="sha256=deadbeef",
            )
            self.assertEqual(bad.status_code, 403)

            ok1 = self.client.post(
                reverse("whatsapp_webhook"), data=body, content_type="application/json",
                HTTP_X_HUB_SIGNATURE_256=valid_sig,
            )
            self.assertEqual(ok1.status_code, 200)
            self.assertEqual(ok1.json()["processed"], 1)
            self.assertEqual(Application.objects.count(), 0)

            consent_body = self._build_meta_payload("wamid.TEST002", "919876543210", "हो")
            consent_sig = "sha256=" + hmac.new(secret.encode(), consent_body, hashlib.sha256).hexdigest()
            consent = self.client.post(
                reverse("whatsapp_webhook"), data=consent_body, content_type="application/json",
                HTTP_X_HUB_SIGNATURE_256=consent_sig,
            )
            self.assertEqual(consent.status_code, 200)
            self.assertEqual(consent.json()["processed"], 1)
            self.assertEqual(Application.objects.count(), 1)

            ok2 = self.client.post(
                reverse("whatsapp_webhook"), data=body, content_type="application/json",
                HTTP_X_HUB_SIGNATURE_256=valid_sig,
            )
            self.assertEqual(ok2.status_code, 200)
            self.assertEqual(ok2.json()["processed"], 0)
            self.assertEqual(Application.objects.count(), 1)
            self.assertTrue(WhatsAppMessage.objects.filter(wa_message_id="wamid.TEST001").exists())

    def test_marathi_menu_intake_and_my_certificates_lookup(self):
        from .models import WhatsAppMessage

        # 1. Greeting -> Marathi menu
        self.client.post(
            reverse("whatsapp_webhook"),
            data=self._build_meta_payload("wamid.HI1", "919333333333", "नमस्कार"),
            content_type="application/json",
        )
        menu_reply = WhatsAppMessage.objects.filter(direction="outbound").last()
        self.assertIn("आपले सरकार सेवा केंद्रात", menu_reply.body)

        # 2. Pick service 1 -> creates Application + checklist
        self.client.post(
            reverse("whatsapp_webhook"),
            data=self._build_meta_payload("wamid.OPT1", "919333333333", "1"),
            content_type="application/json",
        )
        self.assertEqual(Application.objects.filter(citizen__mobile_number="+919333333333").count(), 0)
        self.client.post(
            reverse("whatsapp_webhook"),
            data=self._build_meta_payload("wamid.CONSENT1", "919333333333", "हो"),
            content_type="application/json",
        )
        self.assertEqual(Application.objects.filter(citizen__mobile_number="+919333333333").count(), 1)

        # 3. Lookup via माझे दाखले
        self.client.post(
            reverse("whatsapp_webhook"),
            data=self._build_meta_payload("wamid.LIST1", "919333333333", "माझे दाखले"),
            content_type="application/json",
        )
        status_reply = WhatsAppMessage.objects.filter(direction="outbound").last()
        self.assertIn("आपले अलीकडील अर्ज", status_reply.body)

    def test_whatsapp_simulator_renders(self):
        resp = self.client.get(reverse("whatsapp_simulator"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "WhatsApp Marathi Simulator")

    def test_healthz_endpoint(self):
        resp = self.client.get(reverse("healthz"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok", "service": "kendra-automate"})


@override_settings(DEBUG=False, GEMINI_API_KEY="", WHATSAPP_ACCESS_TOKEN="")
class ProductionSafetyTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        call_command("seed_demo")
        self.kendra = Kendra.objects.first()
        self.service = ServiceType.objects.get(slug="income-certificate")
        self.client.force_login(
            get_user_model().objects.create_superuser("boss", "b@example.com", "test-password-123")
        )

    def _create(self):
        self.client.post(reverse("application_create"), {
            "kendra": self.kendra.pk, "service_type": self.service.pk,
            "mobile_number": "98765 43210", "consent_confirmed": "on",
        })
        return Application.objects.get()

    def test_counter_and_whatsapp_use_same_number(self):
        self.assertEqual(self._create().citizen.mobile_number, "+919876543210")

    def test_damaged_files_do_not_crash(self):
        url = reverse("application_detail", args=[self._create().pk])
        for name, data, doc_type in (
            ("a.txt", b"hello", "aadhaar"),
            ("a.jpg", b"bad", "photo"),
            ("a.pdf", b"%PDF junk", "aadhaar"),
        ):
            upload = SimpleUploadedFile(name, data)
            response = self.client.post(
                url, {"upload_doc": "1", "doc_type": doc_type, "file": upload}, follow=True
            )
            self.assertEqual(response.status_code, 200, name)
        self.assertFalse(Document.objects.exists())

    def test_no_mock_data_and_no_cors(self):
        self.assertEqual(extract_document_data(b"x", "image/jpeg", "aadhaar")["extracted_data"], {})
        response = self.client.get(
            reverse("applications_list_api"), HTTP_ORIGIN="chrome-extension://someone-else"
        )
        self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_consent_prompt_and_media_reply(self):
        _, prompt = handle_incoming_message("m1", "919876500000", "1", kendra=self.kendra)
        self.assertNotIn("\\n", prompt.body)
        _, reply = handle_incoming_message(
            "m2", "919876511111", "", message_type="image", kendra=self.kendra
        )
        self.assertIn("दाखला निवडा", reply.body)

    def test_kendra_number_is_normalized_and_unique(self):
        from django.core.exceptions import ValidationError

        first = Kendra.objects.create(name="A", code="a", whatsapp_number="919000000009")
        self.assertEqual(first.whatsapp_number, "+919000000009")
        with self.assertRaises(ValidationError):
            Kendra(name="B", code="b", whatsapp_number="9000000009").full_clean()


@override_settings(DEBUG=True, GEMINI_API_KEY="", WHATSAPP_ACCESS_TOKEN="test-token", WHATSAPP_PHONE_NUMBER_ID="")
class WhatsAppDesktopTests(TestCase):
    def setUp(self):
        call_command("seed_demo")
        self.kendra = Kendra.objects.first()
        self.desktop = tempfile.TemporaryDirectory()
        self.media = tempfile.TemporaryDirectory()
        override = override_settings(
            KENDRA_DESKTOP_DIR=self.desktop.name, PRIVATE_MEDIA_ROOT=Path(self.media.name)
        )
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(self.desktop.cleanup)
        self.addCleanup(self.media.cleanup)
        handle_incoming_message("d1", "919876500000", "1", kendra=self.kendra)
        handle_incoming_message("d2", "919876500000", "हो", kendra=self.kendra)

    def _send_photo(self):
        photo = (_make_sample_image_bytes(), "image/jpeg")
        with mock.patch("core.services.whatsapp_service.download_media", return_value=photo):
            _, reply = handle_incoming_message(
                "d3", "919876500000", "", message_type="image", kendra=self.kendra,
                media={"id": "123"},
            )
        return reply

    def test_photo_creates_named_folder_and_fills_columns(self):
        reply = self._send_photo()
        self.assertIn("मिळाले", reply.body)
        application = Application.objects.get()
        self.assertEqual(application.pincode, "422209")
        folder = next(Path(self.desktop.name).glob("Yogesh Ramesh Patil - 0000 - *"))
        self.assertTrue((folder / "details.xlsx").is_file())
        self.assertEqual(len(list(folder.glob("aadhaar_*.pdf"))), 1)
        sheet = load_workbook(Path(self.desktop.name) / f"Register - {self.kendra.code}.xlsx").active
        self.assertEqual(sheet["A2"].value, "Yogesh Ramesh Patil")

    def test_purge_removes_desktop_copy(self):
        self._send_photo()
        Document.objects.update(expires_at=timezone.now() - timedelta(days=1))
        call_command("purge_expired_docs")
        self.assertEqual(list(Path(self.desktop.name).rglob("aadhaar_*")), [])

    def test_formula_text_stays_text(self):
        self._send_photo()
        Application.objects.update(applicant_name_en="=HYPERLINK(1)")
        cell = build_workbook(Application.objects.all()).active["A2"]
        self.assertEqual(cell.data_type, "s")

    def test_tunnel_requests_need_login_even_in_debug(self):
        with override_settings(ALLOWED_HOSTS=["x.trycloudflare.com"]):
            response = self.client.get(reverse("dashboard"), HTTP_HOST="x.trycloudflare.com")
        self.assertEqual(response.status_code, 302)

    def test_export_downloads_excel(self):
        response = self.client.get(reverse("export_register"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])

