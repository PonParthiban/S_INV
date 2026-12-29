from io import BytesIO
from pathlib import Path, PurePath
import re
import uuid

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.config import get_settings

ALLOWED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".pdf"})
ALLOWED_MIME_TYPES = {
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".png": ("image/png",),
    ".pdf": ("application/pdf",),
}
CANONICAL_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


class DocumentValidationError(ValueError):
    """Raised when an uploaded file fails extension, MIME, size, or content checks."""


def sanitize_original_filename(raw_name: str | None) -> str:
    if not raw_name:
        return "document"
    cleaned = _CTRL_RE.sub("", raw_name).replace("\\", "/")
    basename = PurePath(cleaned).name.strip() or "document"
    return basename[:255]


def _get_storage_root() -> Path:
    root = Path(get_settings().document_storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_stored_path(household_id: uuid.UUID, stored_filename: str) -> Path:
    """Resolve a server-generated filename safely inside the household directory."""
    safe_name = PurePath(stored_filename).name
    if safe_name != stored_filename or "/" in stored_filename or "\\" in stored_filename:
        raise DocumentValidationError("Invalid stored filename")
    root = _get_storage_root()
    target = (root / str(household_id) / safe_name).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise DocumentValidationError("Invalid storage path") from exc
    return target


def validate_document_bytes(
    filename: str,
    declared_content_type: str | None,
    raw_bytes: bytes,
) -> tuple[str, str, int, int]:
    """Validate extension, MIME type, size limit, and actual file contents.

    Returns (extension, canonical_content_type, file_size_bytes, page_count).
    """
    settings = get_settings()
    max_bytes = settings.document_max_file_size_mb * 1024 * 1024
    max_pages = settings.document_max_pdf_pages

    ext = PurePath(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            "Unsupported file type. Allowed formats: JPG, JPEG, PNG, PDF."
        )

    if declared_content_type and declared_content_type.lower() not in ALLOWED_MIME_TYPES[ext]:
        raise DocumentValidationError(
            f"MIME type '{declared_content_type}' does not match file extension '{ext}'."
        )

    file_size = len(raw_bytes)
    if file_size == 0:
        raise DocumentValidationError("Uploaded file is empty.")
    if file_size > max_bytes:
        raise DocumentValidationError(
            f"File exceeds the {settings.document_max_file_size_mb} MB limit."
        )

    if ext == ".pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise DocumentValidationError("File content is not a valid PDF document.")
        try:
            reader = PdfReader(BytesIO(raw_bytes))
            page_count = len(reader.pages)
        except (PdfReadError, Exception) as exc:
            raise DocumentValidationError("Malformed or unreadable PDF document.") from exc
        if page_count < 1:
            raise DocumentValidationError("PDF document contains no pages.")
        if page_count > max_pages:
            raise DocumentValidationError(
                f"PDF exceeds the maximum limit of {max_pages} pages ({page_count} found)."
            )
        return ext, CANONICAL_MIME[ext], file_size, page_count

    # Validate actual image magic bytes and decodable contents via Pillow.
    if ext in (".jpg", ".jpeg") and not raw_bytes.startswith(b"\xff\xd8\xff"):
        raise DocumentValidationError("File content is not a valid JPEG image.")
    if ext == ".png" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise DocumentValidationError("File content is not a valid PNG image.")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
            detected_format = (img.format or "").upper()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise DocumentValidationError("Malformed or unreadable image file.") from exc

    expected_formats = {".jpg": {"JPEG"}, ".jpeg": {"JPEG"}, ".png": {"PNG"}}[ext]
    if detected_format not in expected_formats:
        raise DocumentValidationError(
            f"Image content ({detected_format or 'unknown'}) does not match extension '{ext}'."
        )

    return ext, CANONICAL_MIME[ext], file_size, 1


def save_document_file(household_id: uuid.UUID, ext: str, raw_bytes: bytes) -> tuple[str, Path]:
    stored_filename = f"{uuid.uuid4().hex}{ext}"
    path = resolve_stored_path(household_id, stored_filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw_bytes)
    return stored_filename, path


def delete_document_file(household_id: uuid.UUID, stored_filename: str) -> None:
    try:
        path = resolve_stored_path(household_id, stored_filename)
        path.unlink(missing_ok=True)
    except DocumentValidationError:
        pass
