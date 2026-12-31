import asyncio
from io import BytesIO
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
import pytest
from starlette.requests import Request

from app.core.config import Settings, get_settings, validate_runtime_settings, validate_secret_key
from app.core.rate_limit import get_client_ip, reset_rate_limiter
from app.main import create_app
from app.services.document_storage import (
    DocumentSizeLimitError,
    DocumentValidationError,
    stream_upload_to_disk,
    validate_image_dimensions,
)
from app.services.ocr_service import (
    OcrProcessingTimeoutError,
    compute_safe_pdf_render_scale,
    preprocess_image,
    run_tesseract_ocr,
)


def _make_png_bytes(width: int = 100, height: int = 100) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _make_encrypted_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret-pdf-pw")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_huge_mediabox_pdf_bytes(width_pt: float = 25000, height_pt: float = 25000) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=width_pt, height=height_pt)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _register_and_login(client: TestClient, email: str, full_name: str = "User") -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Sec Kitchen") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


class _FakeChunkedUpload:
    """Simulated UploadFile that tracks chunk reads and stops if oversized."""

    def __init__(self, payload: bytes, content_type: str, fail_after_chunks: int | None = None) -> None:
        self._payload = payload
        self.content_type = content_type
        self._offset = 0
        self.read_calls: list[int] = []
        self._fail_after_chunks = fail_after_chunks

    async def read(self, size: int = -1) -> bytes:
        self.read_calls.append(size)
        if self._fail_after_chunks is not None and len(self.read_calls) > self._fail_after_chunks:
            raise OSError("Simulated network disconnect mid-upload")
        if self._offset >= len(self._payload):
            return b""
        if size <= 0:
            chunk = self._payload[self._offset :]
            self._offset = len(self._payload)
            return chunk
        chunk = self._payload[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


def test_stream_upload_chunks_enforces_limit_and_cleans_partial_files(
    tmp_path: Path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "uploads"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("DOCUMENT_MAX_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    household_id = uuid.uuid4()

    # 3 MB stream should abort shortly after exceeding 1 MB without reading all 3 MB
    oversized = _FakeChunkedUpload(
        b"\x89PNG\r\n\x1a\n" + b"A" * (3 * 1024 * 1024),
        content_type="image/png",
    )
    with pytest.raises(DocumentSizeLimitError):
        asyncio.run(
            stream_upload_to_disk(
                household_id=household_id,
                filename="bomb.png",
                upload_file=oversized,  # type: ignore[arg-type]
                chunk_size=64 * 1024,
            )
        )
    assert all(call_size == 64 * 1024 for call_size in oversized.read_calls)
    # 1 MB / 64 KB = 16 chunks; 17th chunk triggers abort (never reads ~48 chunks)
    assert len(oversized.read_calls) == 17
    hh_dir = storage_dir / str(household_id)
    assert not hh_dir.exists() or list(hh_dir.iterdir()) == []

    # Mid-stream failure must clean up partial file
    broken = _FakeChunkedUpload(
        b"\x89PNG\r\n\x1a\n" + b"B" * (512 * 1024),
        content_type="image/png",
        fail_after_chunks=2,
    )
    with pytest.raises(OSError, match="mid-upload"):
        asyncio.run(
            stream_upload_to_disk(
                household_id=household_id,
                filename="partial.png",
                upload_file=broken,  # type: ignore[arg-type]
                chunk_size=64 * 1024,
            )
        )
    assert list(hh_dir.iterdir()) == []
    get_settings.cache_clear()


def test_image_dimension_pixel_and_resize_limits(monkeypatch) -> None:
    monkeypatch.setenv("DOCUMENT_MAX_IMAGE_WIDTH", "4000")
    monkeypatch.setenv("DOCUMENT_MAX_IMAGE_HEIGHT", "4000")
    monkeypatch.setenv("DOCUMENT_MAX_IMAGE_PIXELS", "1000000")
    monkeypatch.setenv("DOCUMENT_MAX_PREPROCESSED_DIMENSION", "1500")
    get_settings.cache_clear()
    try:
        with pytest.raises(DocumentValidationError, match="dimensions"):
            validate_image_dimensions(4001, 100)
        with pytest.raises(DocumentValidationError, match="dimensions"):
            validate_image_dimensions(100, 4001)
        with pytest.raises(DocumentValidationError, match="pixel count"):
            validate_image_dimensions(1200, 1200)

        # Tall narrow image (1x2000) must NOT explode into 1200x2,400,000 when preprocessed
        tall = Image.new("RGB", (1, 2000), color=(255, 255, 255))
        processed = preprocess_image(tall)
        assert max(processed.size) <= 1500

        # Normal image scales cleanly within bounds
        normal = Image.new("RGB", (800, 600), color=(255, 255, 255))
        processed_normal = preprocess_image(normal)
        assert processed_normal.size == (1200, 900)
    finally:
        get_settings.cache_clear()


def test_upload_rejects_oversized_image_dimensions_and_encrypted_pdf(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("DOCUMENT_MAX_IMAGE_WIDTH", "500")
    monkeypatch.setenv("DOCUMENT_MAX_IMAGE_HEIGHT", "500")
    get_settings.cache_clear()

    headers = _register_and_login(client, "imgsec@example.com")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"

    too_wide = client.post(
        f"{base}/upload",
        files={"file": ("wide.png", _make_png_bytes(600, 100), "image/png")},
        headers=headers,
    )
    assert too_wide.status_code == 422
    assert "dimensions" in too_wide.json()["detail"].lower()

    encrypted_pdf = client.post(
        f"{base}/upload",
        files={"file": ("locked.pdf", _make_encrypted_pdf_bytes(), "application/pdf")},
        headers=headers,
    )
    assert encrypted_pdf.status_code == 422
    assert "encrypted" in encrypted_pdf.json()["detail"].lower()

    huge_pdf = client.post(
        f"{base}/upload",
        files={"file": ("huge_page.pdf", _make_huge_mediabox_pdf_bytes(), "application/pdf")},
        headers=headers,
    )
    assert huge_pdf.status_code == 422
    assert "dimensions" in huge_pdf.json()["detail"].lower()

    # No orphaned files left behind in household directory
    hh_dir = tmp_path / "uploads" / hid
    assert not hh_dir.exists() or list(hh_dir.iterdir()) == []


def test_pdf_render_scale_clamping(monkeypatch) -> None:
    monkeypatch.setenv("PDF_MAX_PAGE_DIMENSION_PT", "10000")
    monkeypatch.setenv("PDF_MAX_RENDER_DIMENSION", "2000")
    monkeypatch.setenv("PDF_MAX_RENDER_PIXELS", "4000000")
    get_settings.cache_clear()
    try:
        # Standard US Letter (612x792 pt) keeps requested 2.0 scale safely within limits
        letter_scale = compute_safe_pdf_render_scale(612, 792, requested_scale=2.0)
        assert letter_scale == 2.0

        # Large poster (5000x5000 pt) is clamped well below 2.0
        poster_scale = compute_safe_pdf_render_scale(5000, 5000, requested_scale=2.0)
        assert poster_scale <= 0.4
        assert 5000 * poster_scale <= 2000

        with pytest.raises(ValueError, match="dimensions"):
            compute_safe_pdf_render_scale(15000, 500)
    finally:
        get_settings.cache_clear()


def test_ocr_timeout_and_sanitized_error_messages(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("OCR_TIMEOUT_SECONDS", "5")
    get_settings.cache_clear()

    # Unit check: pytesseract timeout raises clean OcrProcessingTimeoutError
    with monkeypatch.context() as mp:
        mp.setattr("app.services.ocr_service._configure_tesseract", lambda: "/usr/bin/tesseract")
        recorded_timeout: list[int] = []

        def _timeout_image_to_data(*_args, **kwargs):
            recorded_timeout.append(kwargs.get("timeout"))
            raise RuntimeError("Tesseract process timeout")

        mp.setattr("app.services.ocr_service.pytesseract.image_to_data", _timeout_image_to_data)
        with pytest.raises(OcrProcessingTimeoutError, match="timed out"):
            run_tesseract_ocr(Image.new("RGB", (200, 200), color=(255, 255, 255)))
        assert recorded_timeout == [5]

    # Integration check: API never leaks TESSERACT_CMD filesystem path in error_message
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("TESSERACT_CMD", "/secret/internal/path/tesseract")
    get_settings.cache_clear()

    headers = _register_and_login(client, "ocrerr@example.com")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"
    upload = client.post(
        f"{base}/upload",
        files={"file": ("scan.png", _make_png_bytes(300, 300), "image/png")},
        headers=headers,
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    proc = client.post(f"{base}/{doc_id}/process", headers=headers)
    assert proc.status_code == 200
    body = proc.json()
    assert body["processing_status"] == "FAILED"
    assert "/secret/internal/path" not in body["error_message"]
    assert "unavailable" in body["error_message"].lower()


def test_rate_limiting_auth_upload_process_and_notifications(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("RATE_LIMIT_AUTH_REGISTER_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_AUTH_LOGIN_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_UPLOAD_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_PROCESS_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_NOTIFICATIONS_GENERATE_PER_MINUTE", "2")
    get_settings.cache_clear()
    reset_rate_limiter()

    # Register limit (also verify query string cannot bypass)
    assert client.post("/auth/register", json={"email": "u1@example.com", "full_name": "U1", "password": "StrongPassword1!"}).status_code == 201
    assert client.post("/auth/register?bypass=1", json={"email": "u2@example.com", "full_name": "U2", "password": "StrongPassword1!"}).status_code == 201
    reg_blocked = client.post("/auth/register?bypass=2", json={"email": "u3@example.com", "full_name": "U3", "password": "StrongPassword1!"})
    assert reg_blocked.status_code == 429
    assert int(reg_blocked.headers["retry-after"]) >= 1

    # Login limit (email casing / query param cannot bypass)
    login_ok = client.post("/auth/login", json={"email": "u1@example.com", "password": "StrongPassword1!"})
    assert login_ok.status_code == 200
    headers = {"Authorization": f"Bearer {login_ok.json()['access_token']}"}
    assert client.post("/auth/login?x=1", json={"email": "U1@EXAMPLE.COM", "password": "wrong"}).status_code == 401
    login_blocked = client.post("/auth/login?x=2", json={"email": "u1@example.com", "password": "StrongPassword1!"})
    assert login_blocked.status_code == 429

    hid = _create_household(client, headers)

    # Upload limit
    doc_base = f"/api/v1/households/{hid}/document-imports"
    up1 = client.post(f"{doc_base}/upload", files={"file": ("a.png", _make_png_bytes(), "image/png")}, headers=headers)
    up2 = client.post(f"{doc_base}/upload", files={"file": ("b.png", _make_png_bytes(), "image/png")}, headers=headers)
    up3 = client.post(f"{doc_base}/upload", files={"file": ("c.png", _make_png_bytes(), "image/png")}, headers=headers)
    assert up1.status_code == 201 and up2.status_code == 201 and up3.status_code == 429

    # Process limit
    doc_id = up1.json()["id"]
    monkeypatch.setenv("TESSERACT_CMD", "/missing/tesseract")
    get_settings.cache_clear()
    assert client.post(f"{doc_base}/{doc_id}/process", headers=headers).status_code == 200
    assert client.post(f"{doc_base}/{doc_id}/process", headers=headers).status_code == 200
    assert client.post(f"{doc_base}/{doc_id}/process", headers=headers).status_code == 429

    # Notifications generate limit
    notif_url = f"/api/v1/households/{hid}/notifications/generate"
    assert client.post(notif_url, headers=headers).status_code == 200
    assert client.post(notif_url, headers=headers).status_code == 200
    assert client.post(notif_url, headers=headers).status_code == 429


def test_trusted_proxy_client_ip_resolution(monkeypatch) -> None:
    def _make_request(direct_host: str, xff: str | None = None) -> Request:
        headers = []
        if xff is not None:
            headers.append((b"x-forwarded-for", xff.encode("latin-1")))
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "client": (direct_host, 12345),
        }
        return Request(scope)

    # No trusted proxies -> X-Forwarded-For must be ignored
    monkeypatch.setenv("TRUSTED_PROXIES", "")
    get_settings.cache_clear()
    assert get_client_ip(_make_request("198.51.100.10", "203.0.113.1")) == "198.51.100.10"

    # Untrusted direct peer -> X-Forwarded-For ignored
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.0/8")
    get_settings.cache_clear()
    assert get_client_ip(_make_request("198.51.100.10", "203.0.113.1")) == "198.51.100.10"

    # Trusted proxy -> walk right-to-left, ignoring spoofed leftmost IP
    assert get_client_ip(_make_request("10.0.0.2", "1.2.3.4, 203.0.113.77, 10.0.0.5")) == "203.0.113.77"
    get_settings.cache_clear()


def test_production_secret_and_settings_validation(monkeypatch) -> None:
    for bad_secret in (
        "",
        "dev-only-change-me-in-production",
        "replace-with-a-long-random-secret-key",
        "short-secret",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            validate_secret_key(bad_secret, app_env="production")

    strong_secret = "V8k!mN3pQ9rS2tU5vW7xY1zA4bC6dE8fG0hJ2kL4mN6p"
    assert validate_secret_key(strong_secret, app_env="production") == strong_secret

    # Weak DB password rejected in production
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        validate_runtime_settings(
            Settings(
                app_env="production",
                database_url="postgresql+psycopg://smart_pantry:smart_pantry_dev@db:5432/smart_pantry",
                secret_key=strong_secret,
                cors_origins="https://pantry.example.com",
                redis_url="redis://redis:6379/0",
            )
        )

    # Wildcard CORS rejected in production
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        validate_runtime_settings(
            Settings(
                app_env="production",
                database_url="postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry",
                secret_key=strong_secret,
                cors_origins="*",
                redis_url="redis://redis:6379/0",
            )
        )

    # Insecure cookie flag rejected in production
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        validate_runtime_settings(
            Settings(
                app_env="production",
                database_url="postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry",
                secret_key=strong_secret,
                cors_origins="https://pantry.example.com",
                redis_url="redis://redis:6379/0",
                cookie_secure=False,
            )
        )

    # In-memory rate limiting rejected in production
    with pytest.raises(RuntimeError, match="RATE_LIMIT_BACKEND"):
        validate_runtime_settings(
            Settings(
                app_env="production",
                database_url="postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry",
                secret_key=strong_secret,
                cors_origins="https://pantry.example.com",
                redis_url="redis://redis:6379/0",
                rate_limit_backend="memory",
            )
        )

    # Missing REDIS_URL rejected in production when rate limiting is enabled
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        validate_runtime_settings(
            Settings(
                app_env="production",
                database_url="postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry",
                secret_key=strong_secret,
                cors_origins="https://pantry.example.com",
                redis_url="",
            )
        )

    # create_app() fails fast in production with weak secret
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "dev-only-change-me-in-production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://prod_user:StrongDbPass99!@db:5432/smart_pantry")
    monkeypatch.setenv("CORS_ORIGINS", "https://pantry.example.com")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app()
    finally:
        get_settings.cache_clear()
