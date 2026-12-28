"""
DPDP Act 2023 Privacy Purge Command.

Deletes raw citizen ID files (Aadhaar, PAN, Ration Card, etc.) whose retention
window (`expires_at`) has elapsed, while preserving final certificates and
non-sensitive audit records.

Run daily via cron or Celery Beat:
    python manage.py purge_expired_docs
"""

from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import AuditLog, Document
from core.services.desktop_export import sync_application_folder


class Command(BaseCommand):
    help = "Auto-delete expired raw identity documents (keeps final certificates)."

    def handle(self, *args, **options):
        now = timezone.now()
        media_root = Path(settings.PRIVATE_MEDIA_ROOT)
        expired_docs = Document.objects.filter(
            raw_deleted_at__isnull=True,
            expires_at__lte=now,
        ).exclude(doc_type=Document.DocType.FINAL_CERT)

        deleted_count = 0
        for doc in expired_docs:
            for rel_path in (doc.raw_file_path, doc.processed_file_path):
                if rel_path:
                    target = media_root / rel_path
                    if target.exists() and target.is_file():
                        target.unlink()

            doc.raw_file_path = ""
            doc.processed_file_path = ""
            doc.raw_deleted_at = now
            doc.save(update_fields=["raw_file_path", "processed_file_path", "raw_deleted_at"])
            deleted_count += 1
            sync_application_folder(doc.application)

            AuditLog.objects.create(
                kendra=doc.application.kendra,
                application=doc.application,
                actor="privacy-purge-job",
                action="raw_document_deleted",
                details={
                    "document_id": str(doc.id),
                    "doc_type": doc.doc_type,
                    "sanitized_filename": doc.sanitized_filename,
                },
            )

        self.stdout.write(
            self.style.SUCCESS(f"Purged {deleted_count} expired raw identity document(s).")
        )
