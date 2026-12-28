"""One pipeline for documents, whether uploaded at the counter or sent on WhatsApp."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from core.models import Application, AuditLog, Document

from .desktop_export import sync_application_folder
from .document_processor import process_document_for_portal
from .mismatch_detector import detect_mismatches
from .ocr_service import extract_document_data

FIELD_MAP = {
    "full_name_en": "applicant_name_en",
    "full_name_mr": "applicant_name_mr",
    "gender": "gender",
    "address": "address",
    "district": "district",
    "taluka": "taluka",
    "village": "village",
    "pincode": "pincode",
    "annual_income": "annual_income",
    "masked_aadhaar": "masked_aadhaar",
}


def _save_private_file(app_id: str, filename: str, content: bytes) -> str:
    rel_path = Path(str(app_id)) / filename
    full_path = Path(settings.PRIVATE_MEDIA_ROOT) / rel_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_bytes(content)
    return str(rel_path)


def _apply_extracted_fields(application, extracted: dict, confidence: dict) -> None:
    """Fill blank columns only, so operator edits are never overwritten."""
    for src, dst in FIELD_MAP.items():
        value = (extracted.get(src) or "").strip()
        if dst == "pincode":
            value = re.sub(r"\s", "", value)
            if not re.fullmatch(r"[1-9][0-9]{5}", value):
                continue
        if value and not getattr(application, dst):
            limit = application._meta.get_field(dst).max_length
            setattr(application, dst, value[:limit] if limit else value)

    dob = (extracted.get("date_of_birth") or "").strip()
    if dob and not application.date_of_birth:
        try:
            parsed = date.fromisoformat(dob)
        except ValueError:
            parsed = None
        if parsed and date(1900, 1, 1) <= parsed <= timezone.localdate():
            application.date_of_birth = parsed

    if confidence:
        application.field_confidence = {**(application.field_confidence or {}), **confidence}


def ingest_document(application, raw_bytes: bytes, filename: str, content_type: str,
                    doc_type: str, actor: str) -> Document:
    """
    Read, resize, store and export one document. doc_type "auto" lets OCR decide.
    Raises if the file cannot be processed.
    """
    ocr = None
    if doc_type == "auto":
        ocr = extract_document_data(raw_bytes, content_type, "auto")
        detected = ocr.get("document_type", "")
        allowed = set(Document.DocType.values) - {Document.DocType.FINAL_CERT}
        doc_type = detected if detected in allowed else Document.DocType.OTHER

    processed = process_document_for_portal(raw_bytes, filename, doc_type)
    if ocr is None:
        ocr = extract_document_data(raw_bytes, content_type, doc_type)
    if doc_type in ("photo", "signature", "final_cert"):
        ocr = {**ocr, "extracted_data": {}, "confidence": {}}

    raw_rel = _save_private_file(application.id, f"raw_{processed.sanitized_filename}", raw_bytes)
    proc_rel = _save_private_file(application.id, processed.sanitized_filename, processed.content)
    is_final = doc_type == Document.DocType.FINAL_CERT

    doc = Document.objects.create(
        application=application,
        doc_type=doc_type,
        original_filename=filename[:255],
        sanitized_filename=processed.sanitized_filename,
        raw_file_path=raw_rel,
        processed_file_path=proc_rel,
        processed_mime=processed.mime_type,
        raw_size_kb=processed.raw_size_kb,
        processed_size_kb=processed.processed_size_kb,
        portal_preset_used=processed.preset_used,
        ocr_engine=ocr["engine"],
        extracted_data=ocr["extracted_data"],
        is_blurry_or_incomplete=ocr["is_blurry_or_incomplete"],
        quality_feedback_mr=ocr["quality_feedback_mr"][:300],
        expires_at=None if is_final else timezone.now() + timedelta(days=settings.RAW_DOC_RETENTION_DAYS),
    )

    if is_final:
        application.status = Application.Status.READY
    else:
        _apply_extracted_fields(application, ocr["extracted_data"], ocr["confidence"])
        application.mismatch_warnings = detect_mismatches([
            {"doc_label": d.get_doc_type_display(), "extracted_data": d.extracted_data}
            for d in application.documents.all() if d.extracted_data
        ])
        if ocr["is_blurry_or_incomplete"]:
            application.status = Application.Status.DOCS_PENDING
        elif application.status == Application.Status.DRAFT:
            application.status = Application.Status.READY_FOR_REVIEW
    application.save()

    AuditLog.objects.create(
        kendra=application.kendra,
        application=application,
        actor=actor,
        action="document_uploaded",
        details={"doc_type": doc_type, "raw_kb": processed.raw_size_kb,
                 "processed_kb": processed.processed_size_kb, "ocr_engine": ocr["engine"]},
    )
    sync_application_folder(application)
    return doc
