"""OCR and document text-extraction service (isolated from API route handlers).

Engine selection:
- Text-based PDFs: `pypdf` extracts embedded text directly (fast, exact, zero OCR noise).
- Scanned PDFs: `pypdfium2` renders pages without requiring system `poppler`.
- Images / scanned pages: Pillow preprocessing + Tesseract OCR (`pytesseract`).
  Tesseract is chosen over PaddleOCR to keep Docker/CI footprints compact while
  supporting word-level confidence scores. No LLM is required.
"""
from dataclasses import dataclass
from pathlib import Path
import shutil

from PIL import Image, ImageFilter, ImageOps
from pypdf import PdfReader
import pypdfium2 as pdfium
import pytesseract
from pytesseract import Output

from app.core.config import get_settings

_MIN_PDF_TEXT_CHARS = 20
_MIN_IMAGE_WIDTH = 1200
_MAX_IMAGE_WIDTH = 3000


class OcrEngineUnavailableError(RuntimeError):
    """Raised when Tesseract OCR binary is not installed on the server."""


class AiProviderUnavailableError(RuntimeError):
    """Raised when an optional AI extraction provider is configured but unavailable."""


@dataclass(frozen=True)
class OcrResult:
    text: str
    engine: str
    confidence: float | None
    page_count: int


def preprocess_image(image: Image.Image) -> Image.Image:
    """Apply EXIF rotation correction, grayscale, resize, autocontrast, and denoising."""
    corrected = ImageOps.exif_transpose(image)
    gray = corrected.convert("L")

    width, height = gray.size
    if width > 0 and height > 0:
        if width < _MIN_IMAGE_WIDTH:
            scale = _MIN_IMAGE_WIDTH / width
            gray = gray.resize((int(width * scale), int(height * scale)), Image.Resampling.LANCZOS)
        elif width > _MAX_IMAGE_WIDTH:
            scale = _MAX_IMAGE_WIDTH / width
            gray = gray.resize((int(width * scale), int(height * scale)), Image.Resampling.LANCZOS)

    contrasted = ImageOps.autocontrast(gray, cutoff=1)
    denoised = contrasted.filter(ImageFilter.MedianFilter(size=3))
    return denoised


def _configure_tesseract() -> str:
    configured = get_settings().tesseract_cmd.strip()
    if configured:
        if not Path(configured).exists():
            raise OcrEngineUnavailableError(
                f"Configured TESSERACT_CMD '{configured}' does not exist."
            )
        pytesseract.pytesseract.tesseract_cmd = configured
        return configured

    detected = shutil.which("tesseract")
    if not detected:
        raise OcrEngineUnavailableError(
            "Tesseract OCR is not installed on this server. Install 'tesseract-ocr' "
            "or run via Docker Compose to scan images and scanned PDFs."
        )
    pytesseract.pytesseract.tesseract_cmd = detected
    return detected


def is_tesseract_available() -> bool:
    configured = get_settings().tesseract_cmd.strip()
    if configured:
        return Path(configured).exists()
    return shutil.which("tesseract") is not None


def run_tesseract_ocr(image: Image.Image) -> tuple[str, float | None]:
    _configure_tesseract()
    processed = preprocess_image(image)
    data = pytesseract.image_to_data(processed, output_type=Output.DICT, config="--oem 3 --psm 6")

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
    with Image.open(path) as img:
        text, confidence = run_tesseract_ocr(img)
    return OcrResult(text=text, engine="tesseract", confidence=confidence, page_count=1)


def render_pdf_pages(path: Path, page_indices: list[int], scale: float = 2.0) -> list[Image.Image]:
    pdf = pdfium.PdfDocument(str(path))
    rendered: list[Image.Image] = []
    try:
        for index in page_indices:
            page = pdf[index]
            bitmap = page.render(scale=scale)
            rendered.append(bitmap.to_pil())
            page.close()
    finally:
        pdf.close()
    return rendered


def extract_text_from_pdf(path: Path, max_pages: int) -> OcrResult:
    reader = PdfReader(str(path))
    page_count = len(reader.pages)
    if page_count > max_pages:
        raise ValueError(f"PDF exceeds maximum allowed pages ({max_pages}).")

    page_texts: list[str] = []
    ocr_needed_indices: list[int] = []

    for index, page in enumerate(reader.pages):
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
            f"AI extraction provider '{provider}' is configured, but AI_EXTRACTION_API_KEY is not set."
        )
    raise AiProviderUnavailableError(
        f"Optional AI extraction provider '{provider}' is not enabled in this build. "
        "Clear AI_EXTRACTION_PROVIDER to use the built-in OCR parser."
    )
