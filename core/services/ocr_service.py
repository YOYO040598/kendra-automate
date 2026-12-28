"""
Gemini Flash Structured OCR & Clarity Check Service.

Uses Pydantic schema enforcement with the official `google-genai` SDK when
GEMINI_API_KEY is configured. When unset, returns a deterministic mock payload
so the entire Week 1 workflow can be tested locally at ₹0 cost.
"""

from __future__ import annotations

import logging
from typing import Optional

from django.conf import settings
from pydantic import BaseModel, Field

from .mismatch_detector import mask_aadhaar

logger = logging.getLogger(__name__)


class DocumentExtraction(BaseModel):
    document_type: str = Field(
        default="other",
        description="One of: aadhaar, ration_card, pan, photo, signature, income_proof, leaving_cert, other",
    )
    full_name_en: str = Field(default="", description="Applicant full name in English")
    full_name_mr: str = Field(default="", description="Applicant full name in Marathi (Devanagari)")
    date_of_birth: str = Field(default="", description="DOB in YYYY-MM-DD format if visible")
    gender: str = Field(default="", description="Male / Female / Other")
    address: str = Field(default="", description="Full address as printed")
    district: str = Field(default="", description="Maharashtra district name")
    taluka: str = Field(default="", description="Taluka / Tehsil name")
    village: str = Field(default="", description="Village or city name")
    pincode: str = Field(default="", description="6-digit Indian pincode")
    annual_income: str = Field(default="", description="Annual family income if present")
    id_number_last4: str = Field(default="", description="ONLY last 4 digits of Aadhaar/PAN/ID")
    is_blurry_or_incomplete: bool = Field(
        default=False,
        description="True if document photo is blurry, cropped, unreadable, or dark",
    )
    quality_feedback_mr: str = Field(
        default="",
        description="Short Marathi message asking citizen to re-upload if blurry/incomplete",
    )
    confidence_name: float = Field(default=0.95, ge=0.0, le=1.0)
    confidence_dob: float = Field(default=0.95, ge=0.0, le=1.0)
    confidence_address: float = Field(default=0.90, ge=0.0, le=1.0)


AUTO_HINT = "unknown type: first set `document_type` to what this file actually is"

PROMPT_TEMPLATE = """
You are an AI pre-check assistant for a Maharashtra Aaple Sarkar Seva Kendra.
Inspect this uploaded citizen document ({doc_type}).
1. Check if the photo/scan is sharp, fully visible, and readable.
   If blurry, cut off, or too dark, set `is_blurry_or_incomplete=true` and write a polite
   one-line Marathi message in `quality_feedback_mr` asking for a clear re-upload.
2. Extract structured fields accurately in BOTH English and Marathi (Devanagari).
3. PRIVACY RULE: Never output the full 12-digit Aadhaar number — output ONLY the last 4 digits
   in `id_number_last4`.
4. Provide realistic confidence scores (0.0 to 1.0) for name, DOB, and address.
"""


def _mock_extract(doc_type: str) -> dict:
    """Safe synthetic response used when GEMINI_API_KEY is not configured."""
    if doc_type in ("photo", "signature", "final_cert"):
        return {
            "engine": "mock-skip",
            "extracted_data": {},
            "is_blurry_or_incomplete": False,
            "quality_feedback_mr": "",
            "confidence": {},
        }

    return {
        "engine": "mock-demo",
        "extracted_data": {
            "full_name_en": "Yogesh Ramesh Patil",
            "full_name_mr": "योगेश रमेश पाटील",
            "date_of_birth": "1998-05-04",
            "gender": "Male",
            "address": "At Post Pimpalgaon Baswant, Taluka Niphad, District Nashik",
            "district": "Nashik",
            "taluka": "Niphad",
            "village": "Pimpalgaon Baswant",
            "pincode": "422209",
            "annual_income": "95000" if doc_type == "income_proof" else "",
            "masked_aadhaar": "XXXX-XXXX-4821" if doc_type == "aadhaar" else "",
        },
        "is_blurry_or_incomplete": False,
        "quality_feedback_mr": "",
        "confidence": {
            "name": 0.96,
            "dob": 0.94,
            "address": 0.82,  # Intentionally < 0.90 so dashboard highlights review UX
        },
    }


def extract_document_data(file_bytes: bytes, mime_type: str, doc_type: str) -> dict:
    """
    Run Gemini Flash structured OCR on an uploaded document, or return a safe
    mock result when GEMINI_API_KEY is missing.
    """
    if doc_type in ("photo", "signature", "final_cert"):
        return {
            "engine": "skipped",
            "extracted_data": {},
            "is_blurry_or_incomplete": False,
            "quality_feedback_mr": "",
            "confidence": {},
        }

    api_key = getattr(settings, "GEMINI_API_KEY", "")
    if not api_key:
        if settings.DEBUG:
            if doc_type == "auto":
                return {**_mock_extract("aadhaar"), "document_type": "aadhaar"}
            return _mock_extract(doc_type)
        return {
            "engine": "disabled",
            "extracted_data": {},
            "is_blurry_or_incomplete": False,
            "quality_feedback_mr": "",
            "confidence": {},
        }

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[
                types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
                PROMPT_TEMPLATE.format(doc_type=AUTO_HINT if doc_type == "auto" else doc_type),
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=DocumentExtraction,
                temperature=0.0,
            ),
        )
        parsed = DocumentExtraction.model_validate_json(response.text)
        kind = parsed.document_type.strip().lower() if doc_type == "auto" else doc_type
        masked = mask_aadhaar(parsed.id_number_last4) if kind == "aadhaar" else ""

        return {
            "engine": settings.GEMINI_MODEL,
            "document_type": kind,
            "extracted_data": {
                "full_name_en": parsed.full_name_en,
                "full_name_mr": parsed.full_name_mr,
                "date_of_birth": parsed.date_of_birth,
                "gender": parsed.gender,
                "address": parsed.address,
                "district": parsed.district,
                "taluka": parsed.taluka,
                "village": parsed.village,
                "pincode": parsed.pincode,
                "annual_income": parsed.annual_income,
                "masked_aadhaar": masked,
            },
            "is_blurry_or_incomplete": parsed.is_blurry_or_incomplete,
            "quality_feedback_mr": parsed.quality_feedback_mr,
            "confidence": {
                "name": round(parsed.confidence_name, 2),
                "dob": round(parsed.confidence_dob, 2),
                "address": round(parsed.confidence_address, 2),
            },
        }
    except Exception as exc:  # pragma: no cover - network/API error fallback
        logger.warning("Gemini OCR failed, falling back to manual review: %s", exc)
        return {
            "engine": "gemini-error-fallback",
            "extracted_data": {},
            "is_blurry_or_incomplete": False,
            "quality_feedback_mr": "AI तपासणी अयशस्वी झाली — कृपया ऑपरेटरने स्वतः तपासावे.",
            "confidence": {},
        }
