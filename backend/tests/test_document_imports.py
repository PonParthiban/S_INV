from decimal import Decimal
from io import BytesIO
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db.session import get_db, get_session_factory, reset_db_state
from app.main import create_app
from app.models import DocumentType, ReceiptPrice
from app.services.document_extraction import (
    classify_document,
    extract_handwritten_list_data,
    extract_receipt_data,
)
from app.services.document_storage import resolve_stored_path, sanitize_original_filename
from app.services.ocr_service import (
    OcrEngineUnavailableError,
    OcrResult,
    is_tesseract_available,
    preprocess_image,
    render_pdf_pages,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient,
    email: str,
    full_name: str,
    password: str = "Str0ngPass!",
) -> dict[str, str]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Kitchen") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _make_png_bytes(width: int = 400, height: int = 200, text: str | None = None) -> bytes:
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    if text:
        draw = ImageDraw.Draw(img)
        draw.text((20, 20), text, fill=(0, 0, 0))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 300, height: int = 180) -> bytes:
    img = Image.new("RGB", (width, height), color=(245, 245, 245))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _make_text_pdf_bytes(lines: list[str], extra_pages: int = 0) -> bytes:
    """Build a minimal valid multi-line text-based PDF (pure Python, real PDF syntax)."""
    def _escape_pdf_str(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    content_parts = ["BT /F1 12 Tf 40 740 Td 16 TL"]
    for line in lines:
        content_parts.append(f"({_escape_pdf_str(line)}) Tj T*")
    content_parts.append("ET")
    stream = "\n".join(content_parts).encode("latin-1")

    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font
    page_ids = []
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    total_pages = 1 + extra_pages
    kids_placeholder = b"2 0 obj\n<< /Type /Pages /Kids [KIDS] /Count " + str(total_pages).encode() + b" >>\nendobj\n"
    objects.append(kids_placeholder)
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")

    next_id = 4
    # Page 1 content stream + page object
    content_id = next_id
    next_id += 1
    objects.append(
        f"{content_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode()
        + stream
        + b"\nendstream\nendobj\n"
    )
    page_id = next_id
    next_id += 1
    page_ids.append(page_id)
    objects.append(
        f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode()
    )

    for _ in range(extra_pages):
        pid = next_id
        next_id += 1
        page_ids.append(pid)
        objects.append(
            f"{pid} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n".encode()
        )

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids).encode()
    objects[1] = objects[1].replace(b"KIDS", kids_str)

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


@pytest.fixture
def storage_dir(tmp_path: Path, monkeypatch) -> Path:
    upload_dir = tmp_path / "uploads"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(upload_dir))
    get_settings.cache_clear()
    return upload_dir


def test_filename_sanitization_and_preprocessing_real_pipeline() -> None:
    assert sanitize_original_filename("../../etc/passwd") == "passwd"
    assert sanitize_original_filename("C:\\temp\\receipt\x00.png") == "receipt.png"

    # Real Pillow preprocessing: upscales small RGB image to grayscale >= 1200px wide
    raw_img = Image.new("RGB", (400, 200), color=(220, 220, 220))
    processed = preprocess_image(raw_img)
    assert processed.mode == "L"
    assert processed.size[0] >= 1200


def test_pdf_page_rendering_real_pipeline(tmp_path: Path) -> None:
    pdf_bytes = _make_text_pdf_bytes(["Example Supermarket", "Milk 2 L 120.00"])
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(pdf_bytes)
    rendered = render_pdf_pages(pdf_path, [0], scale=1.0)
    assert len(rendered) == 1
    assert isinstance(rendered[0], Image.Image)
    assert rendered[0].size[0] > 0


def test_classification_and_extraction_rules() -> None:
    receipt_text = """
    Example Supermarket
    Date: 2026-12-29
    Milk 2 L @ 60.00 120.00
    Basmati Rice 5 kg 450.00
    Mystery Item 75.00
    TOTAL 645.00
    Thank you for shopping!
    """
    doc_type, conf = classify_document(receipt_text)
    assert doc_type == DocumentType.RECEIPT
    assert conf > 0.5

    receipt = extract_receipt_data(receipt_text, ocr_confidence=88.5)
    assert receipt.store_name == "Example Supermarket"
    assert receipt.purchase_date is not None and receipt.purchase_date.isoformat() == "2026-12-29"
    assert receipt.total_amount == Decimal("645.00")
    assert len(receipt.items) == 3

    milk = receipt.items[0]
    assert milk.name == "Milk"
    assert milk.quantity == Decimal("2")
    assert milk.unit is not None and milk.unit.value == "L"
    assert milk.unit_price == Decimal("60.00")
    assert milk.line_total == Decimal("120.00")
    assert milk.needs_review is False

    # Missing quantity & unit must NOT be invented; must flag needs_review=True
    mystery = receipt.items[2]
    assert mystery.quantity is None
    assert mystery.unit is None
    assert mystery.needs_review is True
    assert "Quantity not found" in mystery.review_reasons

    # Regression: SALES TAX skipped, MM-DD-YYYY parsed when unambiguous,
    # leading-qty + trailing-unit detected, trailing 'x' in real words preserved
    us_receipt_text = """
    GREEN VALLEY GROCERS
    12-27-2026
    2 x Brown Bread packets 90.00
    Trail Mix 1 packets 5.50
    SUBTOTAL 95.50
    SALES TAX 7.64
    TOTAL 103.14
    """
    us_receipt = extract_receipt_data(us_receipt_text)
    assert us_receipt.purchase_date is not None and us_receipt.purchase_date.isoformat() == "2026-12-27"
    assert us_receipt.total_amount == Decimal("103.14")
    assert [i.name for i in us_receipt.items] == ["Brown Bread", "Trail Mix"]
    assert us_receipt.items[0].quantity == Decimal("2")
    assert us_receipt.items[0].unit is not None and us_receipt.items[0].unit.value == "packets"
    assert us_receipt.items[1].name == "Trail Mix"


def test_receipt_quantity_and_unit_formats_and_ambiguity() -> None:
    # Exact raw OCR text captured from real grocery-receipt.png upload
    real_ocr_text = """FRESH MARKET
Everyday groceries
12 Oak Street
Springfield, USA 12345
(555) 010-0199
DATE: @3/18/2027 TIME: 14:05
Milk 1 gal 2 $6.98
Bread 1 $2.99
Bananas 3 $2.07
SUBTOTAL $12.04
TAX (8%) $0.96
TOTAL $13.00
Cash Tendered $20.00
REG 4 CASHIER Sam
TRANS #10442"""
    real_parsed = extract_receipt_data(real_ocr_text, ocr_confidence=90.0)
    assert real_parsed.store_name == "FRESH MARKET"
    assert real_parsed.purchase_date is not None and real_parsed.purchase_date.isoformat() == "2027-03-18"
    assert real_parsed.total_amount == Decimal("13.00")
    assert len(real_parsed.items) == 3

    milk_real, bread_real, bananas_real = real_parsed.items
    # Trailing qty=2 extracted; unsupported unit 'gal' NOT invented/converted, flagged for review
    assert milk_real.name == "Milk 1 gal"
    assert milk_real.quantity == Decimal("2")
    assert milk_real.unit is None
    assert milk_real.line_total == Decimal("6.98")
    assert milk_real.needs_review is True
    assert any("gal" in r.lower() for r in milk_real.review_reasons)

    # Trailing bare quantities extracted; units NOT invented, flagged for review
    assert bread_real.name == "Bread"
    assert bread_real.quantity == Decimal("1")
    assert bread_real.unit is None
    assert bread_real.line_total == Decimal("2.99")
    assert bread_real.needs_review is True
    assert "Unit not detected" in bread_real.review_reasons

    assert bananas_real.name == "Bananas"
    assert bananas_real.quantity == Decimal("3")
    assert bananas_real.unit is None
    assert bananas_real.line_total == Decimal("2.07")
    assert bananas_real.needs_review is True
    assert "Unit not detected" in bananas_real.review_reasons

    # Comprehensive common supermarket formats + OCR spacing + numbers in names
    varied_text = """SUPER MART
2026-12-29
Milk 2 L 120.00
2 x Milk 1 L 120.00
Milk 1L 120.00
Juice 500ml 45.00
Bread 2 packets 5.98
Bananas 3 pcs 2.07
Rice 5 kg 450.00
Eggs 12 pcs 90.00
Milk 1 gal 6.98
2 x Oil 500 ml 200.00
7 Up 1 L 2.50
Oats 1.5 kg 180.00
TOTAL 1342.55"""
    parsed = extract_receipt_data(varied_text)
    by_index = parsed.items
    assert len(by_index) == 12

    assert (by_index[0].name, by_index[0].quantity, by_index[0].unit.value) == ("Milk", Decimal("2"), "L")
    assert (by_index[1].name, by_index[1].quantity, by_index[1].unit.value) == ("Milk", Decimal("2"), "L")
    assert (by_index[2].name, by_index[2].quantity, by_index[2].unit.value) == ("Milk", Decimal("1"), "L")
    assert (by_index[3].name, by_index[3].quantity, by_index[3].unit.value) == ("Juice", Decimal("500"), "ml")
    assert (by_index[4].name, by_index[4].quantity, by_index[4].unit.value) == ("Bread", Decimal("2"), "packets")
    assert (by_index[5].name, by_index[5].quantity, by_index[5].unit.value) == ("Bananas", Decimal("3"), "pcs")
    assert (by_index[6].name, by_index[6].quantity, by_index[6].unit.value) == ("Rice", Decimal("5"), "kg")
    assert (by_index[7].name, by_index[7].quantity, by_index[7].unit.value) == ("Eggs", Decimal("12"), "pcs")
    # Unsupported unit 'gal' flagged, not silently converted
    assert (by_index[8].name, by_index[8].quantity, by_index[8].unit) == ("Milk", Decimal("1"), None)
    assert by_index[8].needs_review is True
    # Multi-pack size not silently multiplied
    assert (by_index[9].quantity, by_index[9].unit) == (Decimal("2"), None)
    assert by_index[9].needs_review is True
    # Product name with leading number preserved
    assert (by_index[10].name, by_index[10].quantity, by_index[10].unit.value) == ("7 Up", Decimal("1"), "L")
    # Decimal quantity preserved
    assert (by_index[11].name, by_index[11].quantity, by_index[11].unit.value) == ("Oats", Decimal("1.5"), "kg")

    # Handwritten list classification & extraction
    list_text = """
    Grocery List
    - Rice 5 kg
    - Milk 2 L (low fat)
    - Eggs
    """
    list_type, _ = classify_document(list_text)
    assert list_type == DocumentType.HANDWRITTEN_LIST
    parsed_list = extract_handwritten_list_data(list_text, ocr_confidence=72.0)
    assert len(parsed_list.items) == 3
    assert parsed_list.items[0].name == "Rice"
    assert parsed_list.items[0].quantity == Decimal("5")
    assert parsed_list.items[0].unit is not None and parsed_list.items[0].unit.value == "kg"
    assert parsed_list.items[1].notes == "low fat"
    assert parsed_list.items[2].quantity is None
    assert parsed_list.items[2].needs_review is True

    # Malformed / empty OCR output
    unknown_type, _ = classify_document("   ### ---  ")
    assert unknown_type == DocumentType.UNKNOWN
    empty_receipt = extract_receipt_data("gibberish without numbers")
    assert empty_receipt.items == []
    assert empty_receipt.total_amount is None
    assert empty_receipt.purchase_date is None


def test_upload_validation_limits_and_file_cleanup(client: TestClient, storage_dir: Path, monkeypatch) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"

    # Valid PNG and JPEG uploads
    png_resp = client.post(
        f"{base}/upload",
        files={"file": ("../../receipt.png", _make_png_bytes(), "image/png")},
        headers=headers,
    )
    assert png_resp.status_code == 201, png_resp.text
    png_doc = png_resp.json()
    assert png_doc["original_filename"] == "receipt.png"
    assert png_doc["processing_status"] == "PENDING"
    assert png_doc["is_applied"] is False

    jpg_resp = client.post(
        f"{base}/upload",
        files={"file": ("list.jpg", _make_jpeg_bytes(), "image/jpeg")},
        headers=headers,
    )
    assert jpg_resp.status_code == 201

    # Invalid extension rejected
    bad_ext = client.post(
        f"{base}/upload",
        files={"file": ("script.sh", b"#!/bin/sh\necho hi", "text/plain")},
        headers=headers,
    )
    assert bad_ext.status_code == 422

    # Spoofed extension with wrong magic bytes rejected
    spoofed = client.post(
        f"{base}/upload",
        files={"file": ("fake.png", b"not actually a png", "image/png")},
        headers=headers,
    )
    assert spoofed.status_code == 422

    # MIME mismatch rejected
    mismatch = client.post(
        f"{base}/upload",
        files={"file": ("photo.png", _make_png_bytes(), "application/pdf")},
        headers=headers,
    )
    assert mismatch.status_code == 422

    # PDF page limit enforcement (default max 5 pages)
    too_many_pages = _make_text_pdf_bytes(["Example Supermarket Receipt"], extra_pages=5)
    page_err = client.post(
        f"{base}/upload",
        files={"file": ("big.pdf", too_many_pages, "application/pdf")},
        headers=headers,
    )
    assert page_err.status_code == 422
    assert "pages" in page_err.json()["detail"].lower()

    # File-size limit enforcement
    monkeypatch.setenv("DOCUMENT_MAX_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    oversized = client.post(
        f"{base}/upload",
        files={"file": ("huge.png", b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024 + 10), "image/png")},
        headers=headers,
    )
    assert oversized.status_code == 413

    # Confirm stored file exists on disk and is removed upon DELETE
    with get_session_factory()() as db:
        from app.models import DocumentImport

        db_doc = db.get(DocumentImport, uuid.UUID(png_doc["id"]))
        assert db_doc is not None
        disk_path = resolve_stored_path(uuid.UUID(hid), db_doc.stored_filename)
        assert disk_path.exists()

    del_resp = client.delete(f"{base}/{png_doc['id']}", headers=headers)
    assert del_resp.status_code == 204
    assert not disk_path.exists()


def test_real_pdf_processing_and_receipt_confirmation(client: TestClient, storage_dir: Path) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"

    # Existing inventory item: Milk in L (qty 1)
    milk_inv = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={"name": "Milk", "category": "Dairy", "quantity": "1", "unit": "L", "minimum_stock": "1"},
        headers=headers,
    ).json()

    # Upload REAL text-based PDF (NO OCR mock!)
    pdf_bytes = _make_text_pdf_bytes(
        [
            "Example Supermarket",
            "Date: 2026-12-29",
            "Milk 2 L @ 60.00 120.00",
            "Rice 5 kg 450.00",
            "TOTAL 570.00",
            "Thank you",
        ]
    )
    uploaded = client.post(
        f"{base}/upload",
        files={"file": ("receipt.pdf", pdf_bytes, "application/pdf")},
        headers=headers,
    )
    assert uploaded.status_code == 201, uploaded.text
    doc_id = uploaded.json()["id"]

    # Process through the REAL pypdf -> classify -> extract pipeline
    processed = client.post(f"{base}/{doc_id}/process", headers=headers)
    assert processed.status_code == 200, processed.text
    pbody = processed.json()
    assert pbody["processing_status"] == "COMPLETED"
    assert pbody["ocr_engine"] == "pypdf"
    assert pbody["document_type"] == "RECEIPT"
    assert pbody["extracted_data"]["store_name"] == "Example Supermarket"
    assert len(pbody["extracted_data"]["items"]) == 2

    # Inventory must NOT be modified before confirmation
    milk_before = client.get(f"/api/v1/households/{hid}/inventory/{milk_inv['id']}", headers=headers).json()
    assert Decimal(milk_before["quantity"]) == Decimal("1")

    # Unit mismatch rejected cleanly (Milk is L, attempting kg)
    bad_unit = client.post(
        f"{base}/{doc_id}/confirm",
        json={
            "destination": "INVENTORY",
            "receipt_items": [
                {
                    "action": "increase",
                    "existing_inventory_item_id": milk_inv["id"],
                    "name": "Milk",
                    "category": "Dairy",
                    "quantity": "2",
                    "unit": "kg",
                }
            ],
        },
        headers=headers,
    )
    assert bad_unit.status_code == 409

    # Valid confirmation increases Milk, creates Rice, stores ReceiptPrice rows separately
    confirmed = client.post(
        f"{base}/{doc_id}/confirm",
        json={
            "destination": "INVENTORY",
            "store_name": "Example Supermarket",
            "purchase_date": "2026-12-29",
            "receipt_items": [
                {
                    "action": "increase",
                    "existing_inventory_item_id": milk_inv["id"],
                    "name": "Milk",
                    "category": "Dairy",
                    "quantity": "2",
                    "unit": "L",
                    "unit_price": "60.00",
                    "line_total": "120.00",
                },
                {
                    "action": "create",
                    "name": "Basmati Rice",
                    "category": "Grains",
                    "quantity": "5",
                    "unit": "kg",
                    "line_total": "450.00",
                },
            ],
        },
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    summary = confirmed.json()["summary"]
    assert summary["destination"] == "INVENTORY"
    assert summary["updated"] == ["Milk"]
    assert summary["created"] == ["Basmati Rice"]
    assert summary["prices_recorded"] == 2

    # Inventory updated accurately; NO consumption records created
    milk_after = client.get(f"/api/v1/households/{hid}/inventory/{milk_inv['id']}", headers=headers).json()
    assert Decimal(milk_after["quantity"]) == Decimal("3")
    assert client.get(f"/api/v1/households/{hid}/consumption", headers=headers).json()["total"] == 0

    with get_session_factory()() as db:
        prices = db.scalars(select(ReceiptPrice).where(ReceiptPrice.document_import_id == uuid.UUID(doc_id))).all()
        assert len(prices) == 2

    # Duplicate confirmation rejected (409)
    dup_confirm = client.post(
        f"{base}/{doc_id}/confirm",
        json={"destination": "INVENTORY", "receipt_items": []},
        headers=headers,
    )
    assert dup_confirm.status_code == 409


def test_handwritten_list_confirmation_and_duplicate_skipping(
    client: TestClient,
    storage_dir: Path,
    monkeypatch,
) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"

    # Pre-existing pending shopping list item
    client.post(
        f"/api/v1/households/{hid}/shopping-list",
        json={"name": "Milk", "category": "Dairy", "quantity": "1", "unit": "L"},
        headers=headers,
    )

    uploaded = client.post(
        f"{base}/upload",
        files={"file": ("list.png", _make_png_bytes(), "image/png")},
        headers=headers,
    ).json()
    doc_id = uploaded["id"]

    # Confirming unprocessed document rejected
    assert (
        client.post(f"{base}/{doc_id}/confirm", json={"destination": "SHOPPING_LIST"}, headers=headers).status_code
        == 409
    )

    # Mock OCR text output (image Tesseract binary may not be installed on dev host)
    monkeypatch.setattr(
        "app.api.routes.document_imports.extract_document_text",
        lambda _path, _ct: OcrResult(
            text="Grocery List\n- Rice 5 kg\n- Milk 2 L\n- Apples 6 pcs",
            engine="tesseract-mock",
            confidence=81.0,
            page_count=1,
        ),
    )
    processed = client.post(f"{base}/{doc_id}/process", headers=headers).json()
    assert processed["processing_status"] == "COMPLETED"
    assert processed["document_type"] == "HANDWRITTEN_LIST"

    # Confirm handwritten list -> adds Rice & Apples, skips duplicate Milk, touches NO inventory
    confirmed = client.post(
        f"{base}/{doc_id}/confirm",
        json={
            "destination": "SHOPPING_LIST",
            "shopping_items": [
                {"name": "Rice", "category": "Grains", "quantity": "5", "unit": "kg"},
                {"name": "Milk", "category": "Dairy", "quantity": "2", "unit": "L"},
                {"name": "Apples", "category": "Produce", "quantity": "6", "unit": "pcs"},
            ],
        },
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["summary"]["destination"] == "SHOPPING_LIST"
    assert confirmed.json()["summary"]["added"] == ["Rice", "Apples"]
    assert confirmed.json()["summary"]["skipped"] == ["Milk"]
    assert client.get(f"/api/v1/households/{hid}/inventory", headers=headers).json()["total"] == 0
    assert client.get(f"/api/v1/households/{hid}/shopping-list", headers=headers).json()["total"] == 3


def test_cross_destination_confirmation_and_invalid_destination(
    client: TestClient,
    storage_dir: Path,
    monkeypatch,
) -> None:
    headers = _register_and_login(client, "owner@example.com", "Owner")
    hid = _create_household(client, headers)
    base = f"/api/v1/households/{hid}/document-imports"

    # 1. Receipt -> Shopping List (leaves inventory untouched, creates ZERO ReceiptPrice rows)
    client.post(
        f"/api/v1/households/{hid}/shopping-list",
        json={"name": "Milk", "category": "Dairy", "quantity": "1", "unit": "L"},
        headers=headers,
    )
    receipt_pdf = _make_text_pdf_bytes(
        ["Fresh Mart", "Date: 2026-12-29", "Milk 2 L 120.00", "Oats 1 kg 95.00", "TOTAL 215.00"]
    )
    receipt_doc_id = client.post(
        f"{base}/upload",
        files={"file": ("r_to_shop.pdf", receipt_pdf, "application/pdf")},
        headers=headers,
    ).json()["id"]
    assert client.post(f"{base}/{receipt_doc_id}/process", headers=headers).json()["document_type"] == "RECEIPT"

    # Missing or invalid destination -> 422
    assert client.post(f"{base}/{receipt_doc_id}/confirm", json={}, headers=headers).status_code == 422
    assert (
        client.post(f"{base}/{receipt_doc_id}/confirm", json={"destination": "INVALID"}, headers=headers).status_code
        == 422
    )

    r_to_shop = client.post(
        f"{base}/{receipt_doc_id}/confirm",
        json={
            "destination": "SHOPPING_LIST",
            "shopping_items": [
                {"name": "Milk", "category": "Dairy", "quantity": "2", "unit": "L"},
                {"name": "Oats", "category": "Grains", "quantity": "1", "unit": "kg", "notes": "Rolled oats"},
            ],
        },
        headers=headers,
    )
    assert r_to_shop.status_code == 200, r_to_shop.text
    assert r_to_shop.json()["summary"]["destination"] == "SHOPPING_LIST"
    assert r_to_shop.json()["summary"]["added"] == ["Oats"]
    assert r_to_shop.json()["summary"]["skipped"] == ["Milk"]
    assert client.get(f"/api/v1/households/{hid}/inventory", headers=headers).json()["total"] == 0
    with get_session_factory()() as db:
        assert (
            db.scalars(
                select(ReceiptPrice).where(ReceiptPrice.document_import_id == uuid.UUID(receipt_doc_id))
            ).all()
            == []
        )

    # Repeated confirmation rejected
    assert (
        client.post(
            f"{base}/{receipt_doc_id}/confirm",
            json={"destination": "SHOPPING_LIST", "shopping_items": []},
            headers=headers,
        ).status_code
        == 409
    )

    # 2. Handwritten list -> Inventory (creates/increments inventory, touches NO shopping list)
    sugar_inv = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={"name": "Sugar", "category": "Spices", "quantity": "1", "unit": "kg", "minimum_stock": "0"},
        headers=headers,
    ).json()
    list_doc_id = client.post(
        f"{base}/upload",
        files={"file": ("list_to_inv.png", _make_png_bytes(), "image/png")},
        headers=headers,
    ).json()["id"]
    monkeypatch.setattr(
        "app.api.routes.document_imports.extract_document_text",
        lambda _path, _ct: OcrResult(
            text="Grocery List\n- Sugar 2 kg\n- Tea 1 packets",
            engine="tesseract-mock",
            confidence=84.0,
            page_count=1,
        ),
    )
    assert client.post(f"{base}/{list_doc_id}/process", headers=headers).json()["document_type"] == "HANDWRITTEN_LIST"

    l_to_inv = client.post(
        f"{base}/{list_doc_id}/confirm",
        json={
            "destination": "INVENTORY",
            "receipt_items": [
                {
                    "action": "increase",
                    "existing_inventory_item_id": sugar_inv["id"],
                    "name": "Sugar",
                    "category": "Spices",
                    "quantity": "2",
                    "unit": "kg",
                },
                {
                    "action": "create",
                    "name": "Tea",
                    "category": "Beverages",
                    "quantity": "1",
                    "unit": "packets",
                },
            ],
        },
        headers=headers,
    )
    assert l_to_inv.status_code == 200, l_to_inv.text
    assert l_to_inv.json()["summary"]["destination"] == "INVENTORY"
    assert l_to_inv.json()["summary"]["updated"] == ["Sugar"]
    assert l_to_inv.json()["summary"]["created"] == ["Tea"]
    assert l_to_inv.json()["summary"]["prices_recorded"] == 0
    assert Decimal(client.get(f"/api/v1/households/{hid}/inventory/{sugar_inv['id']}", headers=headers).json()["quantity"]) == Decimal("3")
    # Shopping list unchanged (still Milk + Oats = 2)
    assert client.get(f"/api/v1/households/{hid}/shopping-list", headers=headers).json()["total"] == 2


def test_failed_processing_optional_ai_and_household_isolation(
    client: TestClient,
    storage_dir: Path,
    monkeypatch,
) -> None:
    h1_headers = _register_and_login(client, "u1@example.com", "User 1")
    h2_headers = _register_and_login(client, "u2@example.com", "User 2")
    hid1 = _create_household(client, h1_headers, "H1")
    hid2 = _create_household(client, h2_headers, "H2")
    base1 = f"/api/v1/households/{hid1}/document-imports"
    base2 = f"/api/v1/households/{hid2}/document-imports"

    uploaded = client.post(
        f"{base1}/upload",
        files={"file": ("scan.png", _make_png_bytes(), "image/png")},
        headers=h1_headers,
    ).json()
    doc_id = uploaded["id"]

    # Auth & isolation
    assert client.get(base1).status_code == 401
    assert client.get(base1, headers=h2_headers).status_code == 403
    assert client.get(f"{base2}/{doc_id}", headers=h2_headers).status_code == 404
    assert client.delete(f"{base2}/{doc_id}", headers=h2_headers).status_code == 404

    # Optional AI provider configured without API key -> graceful FAILED status
    monkeypatch.setenv("AI_EXTRACTION_PROVIDER", "openai")
    monkeypatch.setenv("AI_EXTRACTION_API_KEY", "")
    get_settings.cache_clear()
    ai_fail = client.post(f"{base1}/{doc_id}/process", headers=h1_headers).json()
    assert ai_fail["processing_status"] == "FAILED"
    assert "ai extraction provider" in (ai_fail["error_message"] or "").lower()
    monkeypatch.setenv("AI_EXTRACTION_PROVIDER", "")
    get_settings.cache_clear()

    # Missing Tesseract error handled gracefully (FAILED status, not 500)
    def _raise_missing(_path, _ct):
        raise OcrEngineUnavailableError("Tesseract OCR is not installed.")

    monkeypatch.setattr("app.api.routes.document_imports.extract_document_text", _raise_missing)
    ocr_fail = client.post(f"{base1}/{doc_id}/process", headers=h1_headers).json()
    assert ocr_fail["processing_status"] == "FAILED"
    assert "ocr service is currently unavailable" in (ocr_fail["error_message"] or "").lower()

    # Failed document cannot be confirmed
    assert (
        client.post(f"{base1}/{doc_id}/confirm", json={"destination": "INVENTORY"}, headers=h1_headers).status_code
        == 409
    )


def test_receipt_confirm_rollback_on_db_error(client: TestClient, storage_dir: Path, monkeypatch) -> None:
    app = create_app()
    with TestClient(app, raise_server_exceptions=False) as test_client:
        headers = _register_and_login(test_client, "owner@example.com", "Owner")
        hid = _create_household(test_client, headers)
        base = f"/api/v1/households/{hid}/document-imports"

        pdf_bytes = _make_text_pdf_bytes(["Example Market", "Date: 2026-12-29", "Rice 2 kg 200.00", "TOTAL 200.00"])
        doc_id = test_client.post(
            f"{base}/upload",
            files={"file": ("r.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        ).json()["id"]
        test_client.post(f"{base}/{doc_id}/process", headers=headers)

        with get_session_factory()() as db:
            rolled_back = False
            original_commit = db.commit
            original_rollback = db.rollback

            def failing_commit() -> None:
                raise OperationalError("COMMIT", {}, Exception("write failed"))

            def tracking_rollback() -> None:
                nonlocal rolled_back
                rolled_back = True
                original_rollback()

            db.commit = failing_commit  # type: ignore[method-assign]
            db.rollback = tracking_rollback  # type: ignore[method-assign]

            def override_get_db():
                yield db

            app.dependency_overrides[get_db] = override_get_db
            try:
                resp = test_client.post(
                    f"{base}/{doc_id}/confirm",
                    json={
                        "destination": "INVENTORY",
                        "receipt_items": [
                            {"action": "create", "name": "Rice", "category": "Grains", "quantity": "2", "unit": "kg"}
                        ],
                    },
                    headers=headers,
                )
            finally:
                app.dependency_overrides.clear()
                db.commit = original_commit  # type: ignore[method-assign]
                db.rollback = original_rollback  # type: ignore[method-assign]

        assert resp.status_code == 500
        assert rolled_back is True
        assert test_client.get(f"/api/v1/households/{hid}/inventory", headers=headers).json()["total"] == 0
        assert test_client.get(f"{base}/{doc_id}", headers=headers).json()["is_applied"] is False


def test_document_imports_migration_upgrade_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "doc_migration.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0005_add_notifications")
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "document_imports" in tables
        assert "receipt_prices" in tables
        engine.dispose()

        command.downgrade(cfg, "0005_add_notifications")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "document_imports" not in tables
        assert "receipt_prices" not in tables
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()


@pytest.mark.skipif(not is_tesseract_available(), reason="tesseract binary not installed on host")
def test_live_tesseract_ocr_on_generated_image(tmp_path: Path) -> None:
    img_bytes = _make_png_bytes(width=800, height=200, text="Milk 2 L 120.00")
    path = tmp_path / "ocr.png"
    path.write_bytes(img_bytes)
    from app.services.ocr_service import extract_text_from_image

    result = extract_text_from_image(path)
    assert result.engine == "tesseract"
    assert len(result.text) > 0
