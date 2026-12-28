import uuid
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

User = get_user_model()


class Kendra(models.Model):
    """Multi-tenant workspace representing one Aaple Sarkar / SETU Kendra."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    code = models.SlugField(max_length=50, unique=True)
    district = models.CharField(max_length=80, blank=True)
    taluka = models.CharField(max_length=80, blank=True)
    whatsapp_number = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        super().clean()
        self._normalize_whatsapp_number()

    def save(self, *args, **kwargs):
        self._normalize_whatsapp_number()
        super().save(*args, **kwargs)

    def _normalize_whatsapp_number(self):
        if self.whatsapp_number:
            from core.services.whatsapp_service import normalize_phone

            self.whatsapp_number = normalize_phone(self.whatsapp_number)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=("whatsapp_number",),
                condition=~models.Q(whatsapp_number=""),
                name="unique_kendra_whatsapp_number",
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class KendraMembership(models.Model):
    """Explicit user-to-Kendra access grant for tenant isolation."""

    class Role(models.TextChoices):
        OPERATOR = "operator", "Operator"
        MANAGER = "manager", "Manager"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="kendra_memberships"
    )
    kendra = models.ForeignKey(Kendra, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.OPERATOR)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "kendra"), name="unique_kendra_user_membership")
        ]
        ordering = ["kendra__name", "user__username"]

    def __str__(self):
        return f"{self.user} — {self.kendra} ({self.role})"


class ServiceType(models.Model):
    """Government certificate service with Marathi menu label & required docs."""

    slug = models.SlugField(max_length=60, unique=True)
    name_en = models.CharField(max_length=120)
    name_mr = models.CharField(max_length=120)
    required_docs_json = models.JSONField(
        default=list,
        help_text="List of doc types e.g. ['aadhaar', 'ration_card', 'income_proof']",
    )
    # JSON-driven selector mapping for the Week 3 Chrome Extension
    portal_selector_map = models.JSONField(
        default=dict,
        blank=True,
        help_text="Maps extracted field keys to CSS selectors on the target web portal",
    )
    sla_days = models.PositiveIntegerField(default=15)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name_en"]

    def __str__(self):
        return f"{self.name_en} / {self.name_mr}"


class Citizen(models.Model):
    """Citizen record scoped to a Kendra (tenant)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kendra = models.ForeignKey(Kendra, on_delete=models.CASCADE, related_name="citizens")
    mobile_number = models.CharField(max_length=20, db_index=True)
    full_name_en = models.CharField(max_length=150, blank=True)
    full_name_mr = models.CharField(max_length=150, blank=True)
    consent_given_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when citizen explicitly accepted the Marathi privacy notice",
    )
    pending_service_type = models.ForeignKey(
        "core.ServiceType",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="pending_citizens",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("kendra", "mobile_number")
        ordering = ["-created_at"]

    def __str__(self):
        return self.full_name_en or self.mobile_number


class Application(models.Model):
    """Single certificate application flowing through the 5-stage workflow."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft / Intake"
        DOCS_PENDING = "docs_pending", "Docs Pending (Re-upload)"
        READY_FOR_REVIEW = "ready_for_review", "Ready for Operator Review"
        APPROVED = "approved", "Approved (Ready to Auto-Fill)"
        SUBMITTED = "submitted", "Submitted on Portal"
        READY = "ready", "Certificate Ready"
        DELIVERED = "delivered", "Delivered on WhatsApp"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kendra = models.ForeignKey(Kendra, on_delete=models.CASCADE, related_name="applications")
    citizen = models.ForeignKey(Citizen, on_delete=models.CASCADE, related_name="applications")
    service_type = models.ForeignKey(ServiceType, on_delete=models.PROTECT)

    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    portal_application_id = models.CharField(
        max_length=80,
        blank=True,
        db_index=True,
        help_text="Official Aaple Sarkar / MahaOnline Application ID logged after submission",
    )

    # Verified / editable structured fields used by the Chrome Extension auto-filler
    applicant_name_en = models.CharField(max_length=150, blank=True)
    applicant_name_mr = models.CharField(max_length=150, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    district = models.CharField(max_length=80, blank=True)
    taluka = models.CharField(max_length=80, blank=True)
    village = models.CharField(max_length=80, blank=True)
    pincode = models.CharField(max_length=12, blank=True)
    annual_income = models.CharField(max_length=40, blank=True)
    masked_aadhaar = models.CharField(
        max_length=20,
        blank=True,
        help_text="Stored masked only (e.g. XXXX-XXXX-1234) for privacy",
    )

    # AI metadata & operator review flags
    mismatch_warnings = models.JSONField(default=list, blank=True)
    field_confidence = models.JSONField(default=dict, blank=True)
    operator_notes = models.TextField(blank=True)

    reviewed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_apps"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_sla_overdue(self) -> bool:
        if self.status in (self.Status.READY, self.Status.DELIVERED):
            return False
        base_time = self.submitted_at or self.created_at
        return timezone.now() > base_time + timedelta(days=self.service_type.sla_days)

    def __str__(self):
        label = self.applicant_name_en or self.citizen.mobile_number
        return f"{self.service_type.name_en} — {label} ({self.status})"


def default_expiry():
    return timezone.now() + timedelta(days=settings.RAW_DOC_RETENTION_DAYS)


class Document(models.Model):
    """Uploaded raw ID document + auto-resized portal-ready version."""

    class DocType(models.TextChoices):
        AADHAAR = "aadhaar", "Aadhaar Card"
        RATION_CARD = "ration_card", "Ration Card"
        PAN = "pan", "PAN Card"
        PHOTO = "photo", "Applicant Photo (160x212, 5-20KB)"
        SIGNATURE = "signature", "Signature (256x64, 5-20KB)"
        INCOME_PROOF = "income_proof", "Income Proof / Talathi Report"
        LEAVING_CERT = "leaving_cert", "School Leaving Certificate"
        FINAL_CERT = "final_cert", "Final Ready Certificate (Keep)"
        OTHER = "other", "Other Supporting Document"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="documents"
    )
    doc_type = models.CharField(max_length=32, choices=DocType.choices, default=DocType.OTHER)
    original_filename = models.CharField(max_length=255)
    sanitized_filename = models.CharField(max_length=255)

    # Paths relative to PRIVATE_MEDIA_ROOT (never publicly exposed)
    raw_file_path = models.CharField(max_length=500, blank=True)
    processed_file_path = models.CharField(max_length=500, blank=True)
    processed_mime = models.CharField(max_length=80, blank=True)
    raw_size_kb = models.FloatField(default=0)
    processed_size_kb = models.FloatField(default=0)
    portal_preset_used = models.CharField(max_length=80, blank=True)

    # AI OCR results
    ocr_engine = models.CharField(max_length=50, default="mock")
    extracted_data = models.JSONField(default=dict, blank=True)
    is_blurry_or_incomplete = models.BooleanField(default=False)
    quality_feedback_mr = models.CharField(max_length=300, blank=True)

    # DPDP Act retention & deletion tracking
    expires_at = models.DateTimeField(default=default_expiry, null=True, blank=True)
    raw_deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.get_doc_type_display()} ({self.sanitized_filename})"


class AuditLog(models.Model):
    """Immutable-style audit trail for operator actions & privacy purges."""

    kendra = models.ForeignKey(
        Kendra, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs"
    )
    application = models.ForeignKey(
        Application, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs"
    )
    actor = models.CharField(max_length=120, default="system")
    action = models.CharField(max_length=80)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.actor}: {self.action}"


class WhatsAppMessage(models.Model):
    """Stores inbound/outbound WhatsApp messages for webhook idempotency & debugging."""

    class Direction(models.TextChoices):
        INBOUND = "inbound", "Inbound"
        OUTBOUND = "outbound", "Outbound"

    wa_message_id = models.CharField(max_length=120, unique=True, db_index=True)
    direction = models.CharField(max_length=12, choices=Direction.choices)
    phone_number = models.CharField(max_length=24, db_index=True)
    message_type = models.CharField(max_length=30, default="text")
    body = models.TextField(blank=True)
    delivery_mode = models.CharField(
        max_length=20,
        default="mock",
        help_text="'cloud_api' when sent live via Meta, or 'mock' in local dev",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"[{self.direction}] {self.phone_number}: {self.body[:40]}"

