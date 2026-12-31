"""OCR and document text-extraction service (isolated from API route handlers).

Engine selection:
- Text-based PDFs: `pypdf` extracts embedded text directly (fast, exact, zero OCR noise).
- Scanned PDFs: `pypdfium2` renders pages without requiring system `poppler`.
- Images / scanned pages: Pillow preprocessing + Tesseract OCR (`pytesseract`).
  Tesseract is chosen over PaddleOCR to keep Docker/CI footprints compact while
  supporting word-level confidence scores. No LLM is required.
"""
from dataclasses import dataclass
import logging
import math
import os
from pathlib import Path
import shutil
import threading

from PIL import Image, ImageFilter, ImageOps
from pypdf import PdfReader
import pypdfium2 as pdfium
import pytesseract
from pytesseract import Output

from app.core.config import get_settings
from app.services.document_storage import DocumentValidationError, validate_image_dimensions

logger = logging.getLogger(__name__)

_MIN_PDF_TEXT_CHARS = 20
_MIN_IMAGE_WIDTH = 1200

_tesseract_lock = threading.Lock()
_tesseract_configured_setting: str | None = None
_tesseract_resolved_path: str | None = None


class OcrEngineUnavailableError(RuntimeError):
    """Raised when Tesseract OCR binary is not installed on the server."""


class OcrProcessingTimeoutError(RuntimeError):
    """Raised when Tesseract OCR exceeds the configured execution timeout."""


class AiProviderUnavailableError(RuntimeError):
    """Raised when an optional AI extraction provider is configured but unavailable."""


@dataclass(frozen=True)
class OcrResult:
    text: str
    engine: str
    confidence: float | None
    page_count: int


def preprocess_image(image: Image.Image) -> Image.Image:
    """Apply dimension checks, EXIF rotation, grayscale, bounded resize, contrast, and denoise."""
    settings = get_settings()
    orig_w, orig_h = image.size
    validate_image_dimensions(orig_w, orig_h)

    corrected = ImageOps.exif_transpose(image)
    gray = corrected.convert("L")

    width, height = gray.size
    max_dim = settings.document_max_preprocessed_dimension
    if width > 0 and height > 0:
        if width < _MIN_IMAGE_WIDTH:
            # Cap scale on BOTH axes so tall narrow images can never explode into gigapixel buffers.
            scale = min(_MIN_IMAGE_WIDTH / width, max_dim / max(width, height))
            if scale != 1.0:
                new_w = max(1, min(max_dim, int(width * scale)))
                new_h = max(1, min(max_dim, int(height * scale)))
                gray = gray.resize((new_w, new_h), Image.Resampling.LANCZOS)
        elif max(width, height) > max_dim:
            scale = max_dim / max(width, height)
            new_w = max(1, min(max_dim, int(width * scale)))
            new_h = max(1, min(max_dim, int(height * scale)))
            gray = gray.resize((new_w, new_h), Image.Resampling.LANCZOS)

    contrasted = ImageOps.autocontrast(gray, cutoff=1)
    denoised = contrasted.filter(ImageFilter.MedianFilter(size=3))
    return denoised


def resolve_tesseract_executable(tesseract_cmd: str = "") -> str:
    """Resolve and validate the Tesseract executable path without mutating global state."""
    configured = tesseract_cmd.strip()
    if configured:
        candidate = Path(configured)
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            raise OcrEngineUnavailableError(
                "Configured Tesseract OCR binary could not be found on the server."
            )
        return str(candidate)

    detected = shutil.which("tesseract")
    if not detected:
        raise OcrEngineUnavailableError(
            "Tesseract OCR is not installed on this server. Install 'tesseract-ocr' "
            "or run via Docker Compose to scan images and scanned PDFs."
        )
    return detected


def configure_tesseract_once(tesseract_cmd: str | None = None) -> str | None:
    """Configure pytesseract's executable path once during application startup."""
    global _tesseract_configured_setting, _tesseract_resolved_path
    setting_value = (
        get_settings().tesseract_cmd.strip()
        if tesseract_cmd is None
        else tesseract_cmd.strip()
    )
    with _tesseract_lock:
        if _tesseract_configured_setting == setting_value and _tesseract_resolved_path is not None:
            return _tesseract_resolved_path
        try:
            resolved = resolve_tesseract_executable(setting_value)
        except OcrEngineUnavailableError:
            _tesseract_configured_setting = None
            _tesseract_resolved_path = None
            logger.warning("Tesseract OCR executable is not available at startup")
            return None

        # Set process-global pytesseract command strictly once at startup (under lock).
        pytesseract.pytesseract.tesseract_cmd = resolved
        _tesseract_configured_setting = setting_value
        _tesseract_resolved_path = resolved
        return resolved


def reset_tesseract_configuration() -> None:
    """Clear cached startup Tesseract configuration (intended for tests)."""
    global _tesseract_configured_setting, _tesseract_resolved_path
    with _tesseract_lock:
        _tesseract_configured_setting = None
        _tesseract_resolved_path = None


def _configure_tesseract() -> str:
    """Return the validated Tesseract path without mutating process-global state."""
    configured = get_settings().tesseract_cmd.strip()
    if _tesseract_resolved_path is not None and _tesseract_configured_setting == configured:
        return _tesseract_resolved_path
    return resolve_tesseract_executable(configured)


def is_tesseract_available() -> bool:
    try:
        resolve_tesseract_executable(get_settings().tesseract_cmd)
        return True
    except OcrEngineUnavailableError:
        return False


def run_tesseract_ocr(image: Image.Image) -> tuple[str, float | None]:
    settings = get_settings()
    _configure_tesseract()
    processed = preprocess_image(image)
    timeout = max(1, settings.ocr_timeout_seconds)

    try:
        data = pytesseract.image_to_data(
            processed,
            output_type=Output.DICT,
            config="--oem 3 --psm 6",
            timeout=timeout,
        )
    except RuntimeError as exc:
        if "timeout" in str(exc).lower():
            raise OcrProcessingTimeoutError(
                "Document OCR timed out. Please try a smaller or clearer image."
            ) from exc
        raise

    lines_map: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []

    count = len(data.get("text", []))
    for idx in range(count):
        word = (data["text"][idx] or "").strip()
        if not word:
            continue
        key = (
            int(data["block_num"][idx]),
            int(data["par_num"][idx]),
            int(data["line_num"][idx]),
        )
        lines_map.setdefault(key, []).append(word)
        raw_conf = data.get("conf", [])[idx]
        try:
            conf_val = float(raw_conf)
            if conf_val >= 0:
                confidences.append(conf_val)
        except (TypeError, ValueError):
            pass

    lines = [" ".join(words) for words in lines_map.values() if words]
    text = "\n".join(lines).strip()
    avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else None
    return text, avg_conf


def extract_text_from_image(path: Path) -> OcrResult:
    try:
        with Image.open(path) as img:
            # Check header metadata BEFORE Pillow decodes pixel data.
            width, height = img.size
            validate_image_dimensions(width, height)
            text, confidence = run_tesseract_ocr(img)
    except Image.DecompressionBombError as exc:
        raise DocumentValidationError("Image exceeds safe decompression limits.") from exc
    return OcrResult(text=text, engine="tesseract", confidence=confidence, page_count=1)


def compute_safe_pdf_render_scale(width_pt: float, height_pt: float, requested_scale: float = 2.0) -> float:
    """Clamp PDF rasterization scale to enforce max dimension and pixel budgets."""
    settings = get_settings()
    if width_pt <= 0 or height_pt <= 0:
        raise ValueError("PDF page has invalid dimensions.")
    if width_pt > settings.pdf_max_page_dimension_pt or height_pt > settings.pdf_max_page_dimension_pt:
        raise ValueError("PDF page dimensions exceed the maximum allowed size.")

    dim_limit_scale = settings.pdf_max_render_dimension / max(width_pt, height_pt)
    pixel_limit_scale = math.sqrt(settings.pdf_max_render_pixels / (width_pt * height_pt))
    return max(0.1, min(requested_scale, dim_limit_scale, pixel_limit_scale))


def render_pdf_pages(path: Path, page_indices: list[int], scale: float = 2.0) -> list[Image.Image]:
    pdf = pdfium.PdfDocument(str(path))
    rendered: list[Image.Image] = []
    try:
        for index in page_indices:
            page = pdf[index]
            try:
                width_pt, height_pt = page.get_size()
                safe_scale = compute_safe_pdf_render_scale(width_pt, height_pt, requested_scale=scale)
                bitmap = page.render(scale=safe_scale)
                rendered.append(bitmap.to_pil())
            finally:
                page.close()
    finally:
        pdf.close()
    return rendered


def extract_text_from_pdf(path: Path, max_pages: int) -> OcrResult:
    settings = get_settings()
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise DocumentValidationError("Encrypted PDF documents are not supported.")

    page_count = len(reader.pages)
    if page_count > max_pages:
        raise ValueError(f"PDF exceeds maximum allowed pages ({max_pages}).")

    page_texts: list[str] = []
    ocr_needed_indices: list[int] = []

    for index, page in enumerate(reader.pages):
        box = page.mediabox
        if float(box.width) > settings.pdf_max_page_dimension_pt or float(box.height) > settings.pdf_max_page_dimension_pt:
            raise ValueError(f"PDF page {index + 1} dimensions exceed the maximum allowed size.")
        extracted = (page.extract_text() or "").strip()
        if len("".join(extracted.split())) >= _MIN_PDF_TEXT_CHARS:
            page_texts.append(extracted)
        else:
            page_texts.append("")
            ocr_needed_indices.append(index)

    confidences: list[float] = []
    used_pypdf = any(bool(text) for text in page_texts)
    used_tesseract = False

    if ocr_needed_indices:
        images = render_pdf_pages(path, ocr_needed_indices)
        for index, img in zip(ocr_needed_indices, images):
            text, conf = run_tesseract_ocr(img)
            page_texts[index] = text
            if conf is not None:
                confidences.append(conf)
        used_tesseract = True

    if used_pypdf and used_tesseract:
        engine = "pypdf+tesseract"
    elif used_tesseract:
        engine = "tesseract"
    else:
        engine = "pypdf"

    combined_text = "\n\n".join(text for text in page_texts if text).strip()
    avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else None
    return OcrResult(
        text=combined_text,
        engine=engine,
        confidence=avg_conf,
        page_count=page_count,
    )


def extract_document_text(path: Path, content_type: str) -> OcrResult:
    if content_type == "application/pdf":
        return extract_text_from_pdf(path, max_pages=get_settings().document_max_pdf_pages)
    return extract_text_from_image(path)


def check_optional_ai_provider() -> None:
    """Validate optional AI extraction provider configuration (no mandatory LLM)."""
    settings = get_settings()
    provider = settings.ai_extraction_provider.strip().lower()
    if not provider:
        return
    if not settings.ai_extraction_api_key.strip():
        raise AiProviderUnavailableError(
            "Optional AI extraction provider is configured without an API key."
        )
    raise AiProviderUnavailableError(
        "Optional AI extraction provider is not enabled in this build."
    )
