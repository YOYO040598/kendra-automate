"""
Mirror each application into a folder on the Kendra computer's desktop:

    Kendra Customers/
        Register - <kendra code>.xlsx      one row per application
        <Name> - <last 4 of mobile> - <ref>/
            details.xlsx
            aadhaar_1a2b3c.pdf

Only the portal-ready copies are exported. Purged documents are removed again.
Disabled when KENDRA_DESKTOP_DIR is empty.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from django.conf import settings
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

logger = logging.getLogger(__name__)

COLUMNS = [
    ("Name", lambda a: a.applicant_name_en),
    ("नाव", lambda a: a.applicant_name_mr),
    ("Mobile", lambda a: a.citizen.mobile_number),
    ("Service", lambda a: a.service_type.name_en),
    ("Date of birth", lambda a: a.date_of_birth.strftime("%d-%m-%Y") if a.date_of_birth else ""),
    ("Gender", lambda a: a.gender),
    ("Village", lambda a: a.village),
    ("Taluka", lambda a: a.taluka),
    ("District", lambda a: a.district),
    ("Pincode", lambda a: a.pincode),
    ("Annual income", lambda a: a.annual_income),
    ("Aadhaar (masked)", lambda a: a.masked_aadhaar),
    ("Address", lambda a: a.address),
    ("Status", lambda a: a.get_status_display()),
    ("Portal ID", lambda a: a.portal_application_id),
]

# Files this module creates. Anything else the operator adds is left alone.
_MANAGED = re.compile(r"^[a-z_]+_[0-9a-f]{6}\.[a-z0-9]+$")


def build_workbook(applications) -> Workbook:
    book = Workbook()
    sheet = book.active
    sheet.title = "Register"
    sheet.append([title for title, _ in COLUMNS])
    for row, application in enumerate(applications, start=2):
        for col, (_, value) in enumerate(COLUMNS, start=1):
            text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value(application) or ""))
            cell = sheet.cell(row=row, column=col, value=text)
            cell.data_type = "s"  # never let document text run as an Excel formula
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="232A63")
    for col, (title, _) in enumerate(COLUMNS, start=1):
        sheet.column_dimensions[sheet.cell(1, col).column_letter].width = 44 if title == "Address" else 19
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    return book


def _safe(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text or "").strip(" .")[:60]


def _folder_for(root: Path, application) -> Path:
    ref = str(application.id)[:8]
    name = _safe(application.applicant_name_en) or "New customer"
    wanted = root / f"{name} - {application.citizen.mobile_number[-4:]} - {ref}"
    existing = next((p for p in root.glob(f"* - {ref}") if p.is_dir()), None)
    if existing and existing != wanted:
        try:
            existing.rename(wanted)
        except OSError:  # folder is open in another program
            return existing
    wanted.mkdir(parents=True, exist_ok=True)
    return wanted


def sync_application_folder(application) -> Path | None:
    """Bring the desktop copy up to date. Never breaks the request that called it."""
    if not settings.KENDRA_DESKTOP_DIR:
        return None
    try:
        root = Path(settings.KENDRA_DESKTOP_DIR)
        root.mkdir(parents=True, exist_ok=True)
        folder = _folder_for(root, application)
        media = Path(settings.PRIVATE_MEDIA_ROOT)
        keep = set()
        for doc in application.documents.filter(raw_deleted_at__isnull=True):
            source = media / doc.processed_file_path
            if doc.processed_file_path and source.is_file():
                shutil.copy2(source, folder / doc.sanitized_filename)
                keep.add(doc.sanitized_filename)
        for path in folder.iterdir():
            if path.is_file() and _MANAGED.match(path.name) and path.name not in keep:
                path.unlink()
    except OSError:
        logger.warning("Could not update the desktop folder", exc_info=True)
        return None

    # Separate step: Excel on Windows locks an open file
    try:
        build_workbook([application]).save(folder / "details.xlsx")
        rows = application.kendra.applications.select_related("citizen", "service_type")
        build_workbook(rows).save(root / f"Register - {application.kendra.code}.xlsx")
    except OSError:
        logger.warning("Close the Excel file so it can be updated", exc_info=True)
    return folder
