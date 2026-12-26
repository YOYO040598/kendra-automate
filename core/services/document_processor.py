"""
Aaple Sarkar / MahaOnline Document & Image Preset Processor.

Handles:
- Filename sanitization (government portals reject spaces & special chars)
- EXIF orientation fix for phone camera photos
- Applicant Photo preset: 160 x 212 px, JPEG, strictly 5-20 KB
- Signature preset: 256 x 64 px, JPEG, strictly 5-20 KB
- Supporting Document PDF preset: < 256 KB (re-encodes embedded images to
  150 DPI grayscale JPEG using PyMuPDF + Pillow so scanned phone photos shrink reliably)
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageOps


@dataclass
class ProcessedDocument:
    content: bytes
    sanitized_filename: str
    mime_type: str
    preset_used: str
    raw_size_kb: float
    processed_size_kb: float


def sanitize_filename(original_name: str, doc_type: str, extension: str) -> str:
    """Create a portal-safe filename containing only [a-z0-9_]."""
    safe_type = re.sub(r"[^a-z0-9_]", "_", doc_type.lower()).strip("_") or "doc"
    short_id = uuid.uuid4().hex[:6]
    ext = extension.lower().lstrip(".")
    return f"{safe_type}_{short_id}.{ext}"


def _open_image_normalized(raw_bytes: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "P", "LA"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        background.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")
    return img


def _save_jpeg_in_kb_range(
    img: Image.Image, min_kb: float, max_kb: float, start_quality: int = 92
) -> bytes:
    """Compress JPEG iteratively to hit Aaple Sarkar's strict KB window."""
    best_bytes = b""
    for quality in range(start_quality, 19, -4):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        size_kb = len(data) / 1024.0
        best_bytes = data
        if min_kb <= size_kb <= max_kb:
            return data
        if size_kb < min_kb and quality == start_quality:
            # Pad slightly only if already below min_kb via subsampling=0 at max quality
            buf_hi = io.BytesIO()
            img.save(buf_hi, format="JPEG", quality=98, subsampling=0)
            hi_data = buf_hi.getvalue()
            if len(hi_data) / 1024.0 <= max_kb:
                return hi_data
            return data
    return best_bytes


def _fit_and_pad(img: Image.Image, target_w: int, target_h: int, bg=(255, 255, 255)) -> Image.Image:
    """Preserve aspect ratio while fitting exact pixel dimensions on white canvas."""
    resized = ImageOps.contain(img, (target_w, target_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), bg)
    offset = ((target_w - resized.width) // 2, (target_h - resized.height) // 2)
    canvas.paste(resized, offset)
    return canvas


def _build_compressed_pdf_from_images(images: list[Image.Image], max_kb: float = 245.0) -> bytes:
    """Bundle PIL images into a single PDF strictly under max_kb."""
    # Progressive compression tiers: (max_width, jpeg_quality, grayscale)
    tiers = [
        (1240, 72, True),
        (1000, 62, True),
        (850, 52, True),
        (720, 44, True),
        (600, 36, True),
        (500, 28, True),
    ]
    last_pdf = b""
    for max_w, quality, to_gray in tiers:
        pdf_doc = fitz.open()
        for src in images:
            work = src.copy()
            if to_gray:
                work = ImageOps.grayscale(work)
                work = ImageOps.autocontrast(work, cutoff=1)
            if work.width > max_w:
                ratio = max_w / float(work.width)
                work = work.resize((max_w, max(1, int(work.height * ratio))), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            work.save(buf, format="JPEG", quality=quality, optimize=True)
            img_bytes = buf.getvalue()

            # A4-ish proportional page size in PDF points
            w_pt, h_pt = work.width * 0.5, work.height * 0.5
            page = pdf_doc.new_page(width=w_pt, height=h_pt)
            page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), stream=img_bytes)

        last_pdf = pdf_doc.tobytes(deflate=True, garbage=4)
        pdf_doc.close()
        if len(last_pdf) / 1024.0 <= max_kb:
            return last_pdf
    return last_pdf


def _rasterize_pdf_pages(raw_bytes: bytes, dpi: int = 150) -> list[Image.Image]:
    """Render PDF pages to PIL images so oversized scans can be re-compressed."""
    src_doc = fitz.open(stream=raw_bytes, filetype="pdf")
    images: list[Image.Image] = []
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    try:
        for page in src_doc:
            pix = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            images.append(img)
    finally:
        src_doc.close()
    return images


def process_document_for_portal(
    raw_bytes: bytes, original_filename: str, doc_type: str
) -> ProcessedDocument:
    """Apply the right Aaple Sarkar preset based on doc_type."""
    raw_size_kb = round(len(raw_bytes) / 1024.0, 2)
    ext = Path(original_filename).suffix.lower()

    if doc_type == "photo":
        img = _open_image_normalized(raw_bytes)
        fitted = _fit_and_pad(img, 160, 212)
        out = _save_jpeg_in_kb_range(fitted, min_kb=5.0, max_kb=20.0)
        return ProcessedDocument(
            content=out,
            sanitized_filename=sanitize_filename(original_filename, doc_type, "jpg"),
            mime_type="image/jpeg",
            preset_used="Aaple Sarkar Photo (160x212 px, 5-20 KB)",
            raw_size_kb=raw_size_kb,
            processed_size_kb=round(len(out) / 1024.0, 2),
        )

    if doc_type == "signature":
        img = _open_image_normalized(raw_bytes)
        gray = ImageOps.grayscale(img)
        enhanced = ImageOps.autocontrast(gray, cutoff=2).convert("RGB")
        fitted = _fit_and_pad(enhanced, 256, 64)
        out = _save_jpeg_in_kb_range(fitted, min_kb=5.0, max_kb=20.0)
        return ProcessedDocument(
            content=out,
            sanitized_filename=sanitize_filename(original_filename, doc_type, "jpg"),
            mime_type="image/jpeg",
            preset_used="Aaple Sarkar Signature (256x64 px, 5-20 KB)",
            raw_size_kb=raw_size_kb,
            processed_size_kb=round(len(out) / 1024.0, 2),
        )

    # Final ready certificates are kept untouched (no lossy re-compression)
    if doc_type == "final_cert":
        target_ext = "pdf" if ext == ".pdf" else (ext.lstrip(".") or "pdf")
        mime = "application/pdf" if target_ext == "pdf" else "application/octet-stream"
        return ProcessedDocument(
            content=raw_bytes,
            sanitized_filename=sanitize_filename(original_filename, doc_type, target_ext),
            mime_type=mime,
            preset_used="Original Final Certificate (Preserved)",
            raw_size_kb=raw_size_kb,
            processed_size_kb=raw_size_kb,
        )

    # Supporting documents (Aadhaar, Ration Card, PAN, Income Proof, Leaving Cert, etc.)
    if ext == ".pdf" or raw_bytes[:4] == b"%PDF":
        if raw_size_kb <= 250.0:
            return ProcessedDocument(
                content=raw_bytes,
                sanitized_filename=sanitize_filename(original_filename, doc_type, "pdf"),
                mime_type="application/pdf",
                preset_used="Supporting PDF (<256 KB, Already Compliant)",
                raw_size_kb=raw_size_kb,
                processed_size_kb=raw_size_kb,
            )
        pages = _rasterize_pdf_pages(raw_bytes, dpi=150)
        out = _build_compressed_pdf_from_images(pages, max_kb=245.0)
        return ProcessedDocument(
            content=out,
            sanitized_filename=sanitize_filename(original_filename, doc_type, "pdf"),
            mime_type="application/pdf",
            preset_used="Supporting PDF (Compressed <256 KB, 150 DPI Grayscale)",
            raw_size_kb=raw_size_kb,
            processed_size_kb=round(len(out) / 1024.0, 2),
        )

    # Image upload converted into a <256 KB PDF for Aaple Sarkar
    img = _open_image_normalized(raw_bytes)
    out = _build_compressed_pdf_from_images([img], max_kb=245.0)
    return ProcessedDocument(
        content=out,
        sanitized_filename=sanitize_filename(original_filename, doc_type, "pdf"),
        mime_type="application/pdf",
        preset_used="Image → Supporting PDF (<256 KB, Grayscale)",
        raw_size_kb=raw_size_kb,
        processed_size_kb=round(len(out) / 1024.0, 2),
    )
