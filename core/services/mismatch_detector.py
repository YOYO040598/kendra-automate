"""
Privacy & Cross-Document Verification helpers.

- Aadhaar masking (never store or display full 12-digit Aadhaar in logs/UI)
- Fuzzy mismatch detection across uploaded documents (Name / DOB)
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher


def mask_aadhaar(raw_value: str) -> str:
    """Mask first 8 digits of an Aadhaar number: '1234 5678 9012' -> 'XXXX-XXXX-9012'."""
    if not raw_value:
        return ""
    digits = re.sub(r"\D", "", raw_value)
    if len(digits) < 4:
        return ""
    return f"XXXX-XXXX-{digits[-4:]}"


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def detect_mismatches(documents_data: list[dict]) -> list[str]:
    """
    Compare extracted Name (EN) and DOB across multiple documents belonging to
    the same application and return human-readable operator warnings.
    """
    warnings: list[str] = []

    names: list[tuple[str, str]] = []
    dobs: list[tuple[str, str]] = []

    for item in documents_data:
        doc_label = item.get("doc_label", "Document")
        data = item.get("extracted_data") or {}
        name_en = _normalize_text(data.get("full_name_en", ""))
        dob = _normalize_text(data.get("date_of_birth", ""))

        if name_en:
            names.append((doc_label, name_en))
        if dob:
            dobs.append((doc_label, dob))

    if len(names) >= 2:
        base_label, base_name = names[0]
        for other_label, other_name in names[1:]:
            ratio = SequenceMatcher(None, base_name, other_name).ratio()
            if ratio < 0.88:
                warnings.append(
                    f"Name mismatch ({int(ratio * 100)}% match): "
                    f"{base_label}='{base_name.title()}' vs {other_label}='{other_name.title()}'"
                )

    if len(dobs) >= 2:
        base_label, base_dob = dobs[0]
        for other_label, other_dob in dobs[1:]:
            if base_dob != other_dob:
                warnings.append(
                    f"DOB mismatch: {base_label}='{base_dob}' vs {other_label}='{other_dob}'"
                )

    return warnings
