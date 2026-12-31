from io import BytesIO
import logging
from pathlib import Path, PurePath
import re
import shutil
import uuid

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.config import get_settings

logger = logging.getLogger(__name__)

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
UPLOAD_CHUNK_SIZE = 64 * 1024  # 64 KiB controlled read chunks

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")


class DocumentValidationError(ValueError):
    """Raised when an uploaded file fails extension, MIME, dimension, or content checks."""


class DocumentSizeLimitError(DocumentValidationError):
    """Raised when an uploaded file exceeds the configured byte-size limit."""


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


def validate_extension_and_mime(filename: str, declared_content_type: str | None) -> str:
    """Validate file extension and declared MIME type before reading any bytes."""
    ext = PurePath(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            "Unsupported file type. Allowed formats: JPG, JPEG, PNG, PDF."
        )

    if declared_content_type and declared_content_type.lower() not in ALLOWED_MIME_TYPES[ext]:
        raise DocumentValidationError(
            f"MIME type '{declared_content_type}' does not match file extension '{ext}'."
        )
    return ext


def validate_image_dimensions(width: int, height: int) -> None:
    """Reject empty, oversized, or decompression-bomb image dimensions before decode."""
    settings = get_settings()
    if width <= 0 or height <= 0:
        raise DocumentValidationError("Image has invalid dimensions.")
    if width > settings.document_max_image_width or height > settings.document_max_image_height:
        raise DocumentValidationError(
            f"Image dimensions ({width}x{height}) exceed the maximum allowed size "
            f"({settings.document_max_image_width}x{settings.document_max_image_height})."
        )
    if width * height > settings.document_max_image_pixels:
        raise DocumentValidationError(
            f"Image exceeds the maximum allowed pixel count ({settings.document_max_image_pixels:,} pixels)."
        )


def _validate_pdf_file(path: Path) -> int:
    settings = get_settings()
    max_pages = settings.document_max_pdf_pages
    max_pt = settings.pdf_max_page_dimension_pt

    with path.open("rb") as fh:
        header = fh.read(5)
    if header != b"%PDF-":
        raise DocumentValidationError("File content is not a valid PDF document.")

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise DocumentValidationError("Encrypted PDF documents are not supported.")
        page_count = len(reader.pages)
        if page_count < 1:
            raise DocumentValidationError("PDF document contains no pages.")
        if page_count > max_pages:
            raise DocumentValidationError(
                f"PDF exceeds the maximum limit of {max_pages} pages ({page_count} found)."
            )
        for index, page in enumerate(reader.pages):
            box = page.mediabox
            width_pt = float(box.width)
            height_pt = float(box.height)
            if width_pt <= 0 or height_pt <= 0:
                raise DocumentValidationError(f"PDF page {index + 1} has invalid dimensions.")
            if width_pt > max_pt or height_pt > max_pt:
                raise DocumentValidationError(
                    f"PDF page {index + 1} dimensions exceed the maximum allowed size."
                )
    except DocumentValidationError:
        raise
    except (PdfReadError, Exception) as exc:
        raise DocumentValidationError("Malformed or unreadable PDF document.") from exc

    return page_count


def _validate_image_file(path: Path, ext: str) -> None:
    with path.open("rb") as fh:
        header = fh.read(8)
    if ext in (".jpg", ".jpeg") and not header.startswith(b"\xff\xd8\xff"):
        raise DocumentValidationError("File content is not a valid JPEG image.")
    if ext == ".png" and header != b"\x89PNG\r\n\x1a\n":
        raise DocumentValidationError("File content is not a valid PNG image.")

    try:
        # Reading img.size parses only header metadata without allocating full pixel buffers.
        with Image.open(path) as img:
            width, height = img.size
            validate_image_dimensions(width, height)
            detected_format = (img.format or "").upper()
            img.verify()
    except DocumentValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise DocumentValidationError("Image exceeds safe decompression limits.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise DocumentValidationError("Malformed or unreadable image file.") from exc

    expected_formats = {".jpg": {"JPEG"}, ".jpeg": {"JPEG"}, ".png": {"PNG"}}[ext]
    if detected_format not in expected_formats:
        raise DocumentValidationError(
            f"Image content ({detected_format or 'unknown'}) does not match extension '{ext}'."
        )


def validate_document_file(
    path: Path,
    ext: str,
    declared_content_type: str | None,
) -> tuple[str, str, int, int]:
    """Validate an already-streamed file on disk and return metadata."""
    validate_extension_and_mime(f"file{ext}", declared_content_type)
    file_size = path.stat().st_size
    max_bytes = get_settings().document_max_file_size_mb * 1024 * 1024
    if file_size == 0:
        raise DocumentValidationError("Uploaded file is empty.")
    if file_size > max_bytes:
        raise DocumentSizeLimitError(
            f"File exceeds the {get_settings().document_max_file_size_mb} MB limit."
        )

    if ext == ".pdf":
        page_count = _validate_pdf_file(path)
        return ext, CANONICAL_MIME[ext], file_size, page_count

    _validate_image_file(path, ext)
    return ext, CANONICAL_MIME[ext], file_size, 1


async def stream_upload_to_disk(
    household_id: uuid.UUID,
    filename: str,
    upload_file: UploadFile,
    chunk_size: int = UPLOAD_CHUNK_SIZE,
) -> tuple[str, str, int, int, str]:
    """Stream an UploadFile in fixed chunks, enforcing byte-size limits incrementally.

    Returns (extension, canonical_mime, file_size_bytes, page_count, stored_filename).
    Always removes partial or invalid files before raising.
    """
    settings = get_settings()
    max_bytes = settings.document_max_file_size_mb * 1024 * 1024
    ext = validate_extension_and_mime(filename, upload_file.content_type)

    stored_filename = f"{uuid.uuid4().hex}{ext}"
    path = resolve_stored_path(household_id, stored_filename)
    path.parent.mkdir(parents=True, exist_ok=True)

    total_bytes = 0
    try:
        with path.open("wb") as out_file:
            while True:
                chunk = await upload_file.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise DocumentSizeLimitError(
                        f"File exceeds the {settings.document_max_file_size_mb} MB limit."
                    )
                out_file.write(chunk)

        if total_bytes == 0:
            raise DocumentValidationError("Uploaded file is empty.")

        ext, canonical_mime, file_size, page_count = validate_document_file(
            path,
            ext,
            upload_file.content_type,
        )
        return ext, canonical_mime, file_size, page_count, stored_filename
    except Exception:
        path.unlink(missing_ok=True)
        raise


def validate_document_bytes(
    filename: str,
    declared_content_type: str | None,
    raw_bytes: bytes,
) -> tuple[str, str, int, int]:
    """Validate in-memory bytes (retained for direct unit-test compatibility)."""
    settings = get_settings()
    max_bytes = settings.document_max_file_size_mb * 1024 * 1024
    ext = validate_extension_and_mime(filename, declared_content_type)

    file_size = len(raw_bytes)
    if file_size == 0:
        raise DocumentValidationError("Uploaded file is empty.")
    if file_size > max_bytes:
        raise DocumentSizeLimitError(
            f"File exceeds the {settings.document_max_file_size_mb} MB limit."
        )

    if ext == ".pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise DocumentValidationError("File content is not a valid PDF document.")
        try:
            reader = PdfReader(BytesIO(raw_bytes))
            if reader.is_encrypted:
                raise DocumentValidationError("Encrypted PDF documents are not supported.")
            page_count = len(reader.pages)
            if page_count < 1:
                raise DocumentValidationError("PDF document contains no pages.")
            if page_count > settings.document_max_pdf_pages:
                raise DocumentValidationError(
                    f"PDF exceeds the maximum limit of {settings.document_max_pdf_pages} pages ({page_count} found)."
                )
        except DocumentValidationError:
            raise
        except (PdfReadError, Exception) as exc:
            raise DocumentValidationError("Malformed or unreadable PDF document.") from exc
        return ext, CANONICAL_MIME[ext], file_size, page_count

    if ext in (".jpg", ".jpeg") and not raw_bytes.startswith(b"\xff\xd8\xff"):
        raise DocumentValidationError("File content is not a valid JPEG image.")
    if ext == ".png" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise DocumentValidationError("File content is not a valid PNG image.")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            width, height = img.size
            validate_image_dimensions(width, height)
            detected_format = (img.format or "").upper()
            img.verify()
    except DocumentValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise DocumentValidationError("Image exceeds safe decompression limits.") from exc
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


def delete_household_upload_dir(household_id: uuid.UUID) -> bool:
    """Safely remove a household's upload directory after DB deletion commits.

    Never creates missing directories, refuses to traverse symlinks or escape
    the configured storage root, and logs filesystem errors without raising so
    a committed database deletion is never corrupted.
    """
    if not isinstance(household_id, uuid.UUID):
        logger.warning("Refusing household upload cleanup for non-UUID identifier")
        return False

    try:
        root = Path(get_settings().document_storage_dir).resolve()
        candidate = root / str(household_id)

        if not root.exists():
            return True
        if candidate.is_symlink():
            logger.warning(
                "Refusing to delete symlinked upload directory for household_id=%s",
                household_id,
            )
            return False

        target = candidate.resolve()
        if target == root:
            logger.warning("Refusing to delete storage root for household_id=%s", household_id)
            return False
        target.relative_to(root)

        if not target.exists():
            return True
        if not target.is_dir():
            logger.warning(
                "Expected directory at household upload path for household_id=%s; skipping",
                household_id,
            )
            return False

        shutil.rmtree(target)
        return True
    except ValueError:
        logger.warning(
            "Path traversal guard blocked upload cleanup for household_id=%s",
            household_id,
        )
        return False
    except OSError:
        logger.exception(
            "Failed to clean up uploaded files for deleted household_id=%s",
            household_id,
        )
        return False


def cleanup_orphaned_household_upload_dirs(existing_household_ids: set[uuid.UUID]) -> list[str]:
    """Remove UUID-named upload directories whose household no longer exists in the DB.

    Intended for maintenance sweeps to recover files orphaned if the process
    crashed between database commit and post-commit directory cleanup.
    """
    root = Path(get_settings().document_storage_dir).resolve()
    if not root.exists() or not root.is_dir():
        return []

    removed: list[str] = []
    for entry in root.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            dir_uuid = uuid.UUID(entry.name)
        except ValueError:
            continue
        if dir_uuid not in existing_household_ids and delete_household_upload_dir(dir_uuid):
            removed.append(str(dir_uuid))
    return removed
