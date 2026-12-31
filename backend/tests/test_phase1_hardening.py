from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import threading
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image
import pytesseract
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.main import create_app
from app.models import (
    ConsumptionPrediction,
    ConsumptionRecord,
    DocumentImport,
    Household,
    InventoryItem,
    ShoppingListItem,
)
from app.models.enums import DocumentProcessingStatus
from app.services.document_storage import (
    cleanup_orphaned_household_upload_dirs,
    delete_household_upload_dir,
)
from app.services.ocr_service import (
    OcrEngineUnavailableError,
    OcrResult,
    _configure_tesseract,
    configure_tesseract_once,
    reset_tesseract_configuration,
    resolve_tesseract_executable,
    run_tesseract_ocr,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _register_and_login(
    client: TestClient,
    email: str,
    full_name: str = "User",
    password: str = "Str0ngPass!",
) -> tuple[str, dict[str, str]]:
    reg = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return reg.json()["id"], {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_household(client: TestClient, headers: dict[str, str], name: str = "Home") -> str:
    resp = client.post("/api/v1/households", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _make_png_bytes(width: int = 200, height: int = 200) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _seed_consumption(
    household_id: uuid.UUID,
    item_id: uuid.UUID,
    name: str,
    category: str,
    unit: str,
    days: int = 10,
) -> None:
    today = datetime.now(timezone.utc).date()
    with get_session_factory()() as db:
        for i in range(1, days + 1):
            db.add(
                ConsumptionRecord(
                    household_id=household_id,
                    inventory_item_id=item_id,
                    item_name=name,
                    category=category,
                    quantity_consumed=Decimal("250"),
                    unit=unit,
                    consumed_at=datetime.combine(today - timedelta(days=i), time(9, 0), tzinfo=timezone.utc),
                )
            )
        db.commit()


# ---------------------------------------------------------------------------
# 1. Household deletion file cleanup
# ---------------------------------------------------------------------------

def test_household_delete_cleans_own_uploads_only(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "uploads"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    _, h1_headers = _register_and_login(client, "hh1@example.com")
    _, h2_headers = _register_and_login(client, "hh2@example.com")
    hid1 = _create_household(client, h1_headers, "Home 1")
    hid2 = _create_household(client, h2_headers, "Home 2")

    up1 = client.post(
        f"/api/v1/households/{hid1}/document-imports/upload",
        files={"file": ("r1.png", _make_png_bytes(), "image/png")},
        headers=h1_headers,
    )
    up2 = client.post(
        f"/api/v1/households/{hid2}/document-imports/upload",
        files={"file": ("r2.png", _make_png_bytes(), "image/png")},
        headers=h2_headers,
    )
    assert up1.status_code == 201 and up2.status_code == 201

    dir1 = storage_dir / hid1
    dir2 = storage_dir / hid2
    assert dir1.is_dir() and any(dir1.iterdir())
    assert dir2.is_dir() and any(dir2.iterdir())
    h2_files_before = sorted(p.name for p in dir2.iterdir())

    # Deleting h1 removes only h1's directory
    resp = client.delete(f"/api/v1/households/{hid1}", headers=h1_headers)
    assert resp.status_code == 204
    assert not dir1.exists()
    assert dir2.is_dir()
    assert sorted(p.name for p in dir2.iterdir()) == h2_files_before


def test_household_delete_handles_missing_dir_and_preserves_files_on_db_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    storage_dir = tmp_path / "uploads"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    # Use a fresh app with raise_server_exceptions=False for DB error simulation
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'hh_fail.db'}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-smart-pantry-pytest-32bytes")
    get_settings.cache_clear()
    reset_db_state()
    command.upgrade(Config(str(BACKEND_ROOT / "alembic.ini")), "head")

    try:
        with TestClient(create_app(), raise_server_exceptions=False) as client:
            _, headers = _register_and_login(client, "owner@example.com")
            hid_empty = _create_household(client, headers, "No Uploads")
            hid_with_file = _create_household(client, headers, "With Uploads")

            # Missing upload dir must not crash deletion
            assert not (storage_dir / hid_empty).exists()
            assert client.delete(f"/api/v1/households/{hid_empty}", headers=headers).status_code == 204

            # Upload a file for hid_with_file
            up = client.post(
                f"/api/v1/households/{hid_with_file}/document-imports/upload",
                files={"file": ("keep.png", _make_png_bytes(), "image/png")},
                headers=headers,
            )
            assert up.status_code == 201
            target_dir = storage_dir / hid_with_file
            assert target_dir.is_dir() and any(target_dir.iterdir())

            # Simulate DB commit failure during delete -> files MUST remain untouched
            real_commit = Session.commit
            fail_once = {"flag": True}

            def _fail_commit(self):
                if fail_once["flag"]:
                    fail_once["flag"] = False
                    raise OperationalError("DELETE", {}, Exception("simulated db error"))
                return real_commit(self)

            with monkeypatch.context() as mp:
                mp.setattr(Session, "commit", _fail_commit)
                resp = client.delete(f"/api/v1/households/{hid_with_file}", headers=headers)
                assert resp.status_code == 500

            assert target_dir.is_dir() and any(target_dir.iterdir())
    finally:
        reset_db_state()
        get_settings.cache_clear()


def test_upload_cleanup_symlink_and_orphan_sweep(tmp_path: Path, monkeypatch) -> None:
    storage_dir = tmp_path / "uploads"
    outside_dir = tmp_path / "outside"
    storage_dir.mkdir()
    outside_dir.mkdir()
    sentinel = outside_dir / "keep.txt"
    sentinel.write_text("do not delete")

    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    symlink_hh_id = uuid.uuid4()
    (storage_dir / str(symlink_hh_id)).symlink_to(outside_dir)
    assert delete_household_upload_dir(symlink_hh_id) is False
    assert sentinel.exists()

    active_id = uuid.uuid4()
    orphan_id = uuid.uuid4()
    (storage_dir / str(active_id)).mkdir()
    (storage_dir / str(active_id) / "a.png").write_bytes(b"1")
    (storage_dir / str(orphan_id)).mkdir()
    (storage_dir / str(orphan_id) / "b.png").write_bytes(b"2")
    (storage_dir / "not-a-uuid").mkdir()

    removed = cleanup_orphaned_household_upload_dirs({active_id})
    assert removed == [str(orphan_id)]
    assert not (storage_dir / str(orphan_id)).exists()
    assert (storage_dir / str(active_id) / "a.png").exists()
    assert (storage_dir / "not-a-uuid").is_dir()


# ---------------------------------------------------------------------------
# 2. Read-only GET predictions & explicit POST refresh
# ---------------------------------------------------------------------------

def test_predictions_get_is_read_only_and_post_refresh_persists_once(client: TestClient) -> None:
    _, h1_headers = _register_and_login(client, "pred1@example.com")
    _, h2_headers = _register_and_login(client, "pred2@example.com")
    hid = _create_household(client, h1_headers, "Forecast Home")

    item = client.post(
        f"/api/v1/households/{hid}/inventory",
        json={"name": "Milk", "category": "Dairy", "quantity": "2000", "unit": "ml", "minimum_stock": "0"},
        headers=h1_headers,
    ).json()
    _seed_consumption(uuid.UUID(hid), uuid.UUID(item["id"]), "Milk", "Dairy", "ml", days=10)

    base = f"/api/v1/households/{hid}/consumption"

    # Auth checks
    assert client.get(f"{base}/predictions").status_code == 401
    assert client.post(f"{base}/predictions/refresh").status_code == 401
    assert client.get(f"{base}/predictions", headers=h2_headers).status_code == 403
    assert client.post(f"{base}/predictions/refresh", headers=h2_headers).status_code == 403

    # GET before any refresh must NOT insert DB rows (even with ?refresh=true query param)
    get_empty = client.get(f"{base}/predictions?refresh=true", headers=h1_headers)
    assert get_empty.status_code == 200
    assert get_empty.json()["items"] == []
    with get_session_factory()() as db:
        assert db.query(ConsumptionPrediction).filter_by(household_id=uuid.UUID(hid)).count() == 0

    # Explicit POST refresh generates and persists predictions
    ref1 = client.post(f"{base}/predictions/refresh", headers=h1_headers)
    assert ref1.status_code == 200, ref1.text
    assert len(ref1.json()["items"]) == 1
    assert ref1.json()["items"][0]["item_name"] == "Milk"
    with get_session_factory()() as db:
        assert db.query(ConsumptionPrediction).filter_by(household_id=uuid.UUID(hid)).count() == 1

    # Subsequent GET returns persisted snapshot without creating/modifying rows
    with get_session_factory()() as db:
        before_created = db.scalar(
            select(ConsumptionPrediction.created_at).where(
                ConsumptionPrediction.household_id == uuid.UUID(hid)
            )
        )
    get_persisted = client.get(f"{base}/predictions", headers=h1_headers)
    assert get_persisted.status_code == 200
    assert len(get_persisted.json()["items"]) == 1
    assert get_persisted.json()["items"][0]["item_name"] == "Milk"
    with get_session_factory()() as db:
        rows = db.query(ConsumptionPrediction).filter_by(household_id=uuid.UUID(hid)).all()
        assert len(rows) == 1
        assert rows[0].created_at == before_created

    # Repeated POST refresh on same day must NOT duplicate rows
    ref2 = client.post(f"{base}/predictions/refresh", headers=h1_headers)
    assert ref2.status_code == 200
    with get_session_factory()() as db:
        assert db.query(ConsumptionPrediction).filter_by(household_id=uuid.UUID(hid)).count() == 1

    # Logging consumption evaluates the prediction; subsequent POST refresh preserves it immutably
    consume = client.post(
        base,
        json={"inventory_item_id": item["id"], "quantity_consumed": "300"},
        headers=h1_headers,
    )
    assert consume.status_code == 201
    ref3 = client.post(f"{base}/predictions/refresh", headers=h1_headers)
    assert ref3.status_code == 200
    with get_session_factory()() as db:
        rows = db.query(ConsumptionPrediction).filter_by(household_id=uuid.UUID(hid)).all()
        assert len(rows) == 1
        assert rows[0].evaluated_at is not None
        assert rows[0].actual_quantity == Decimal("300.000")

    # History & accuracy continue working
    history = client.get(f"{base}/predictions/history", headers=h1_headers)
    assert history.status_code == 200
    assert history.json()["accuracy"]["evaluated_count"] == 1


# ---------------------------------------------------------------------------
# 3. Shopping-list partial unique index & migration 0008
# ---------------------------------------------------------------------------

def test_shopping_list_db_uniqueness_and_integrity_error_recovery(
    client: TestClient,
    monkeypatch,
) -> None:
    _, headers = _register_and_login(client, "shop@example.com")
    hid = _create_household(client, headers, "Shop Home")
    base = f"/api/v1/households/{hid}/shopping-list"

    first = client.post(
        base,
        json={"name": "Whole Milk", "category": "Dairy", "quantity": "1", "unit": "L"},
        headers=headers,
    )
    assert first.status_code == 201

    # Direct DB insert bypassing Python pre-check MUST hit the partial unique index
    with get_session_factory()() as db:
        with pytest.raises(IntegrityError):
            db.add(
                ShoppingListItem(
                    household_id=uuid.UUID(hid),
                    name="whole milk",
                    category="Dairy",
                    quantity=Decimal("2"),
                    unit="L",
                    is_purchased=False,
                    purchased_at=None,
                )
            )
            db.commit()
        db.rollback()

    # Bypass Python pre-check in route to simulate race condition -> must return 409, NOT 500
    with monkeypatch.context() as mp:
        mp.setattr(
            "app.api.routes.shopping_list._ensure_no_duplicate_pending",
            lambda *_args, **_kwargs: None,
        )
        race = client.post(
            base,
            json={"name": "WHOLE MILK", "category": "Dairy", "quantity": "1", "unit": "L"},
            headers=headers,
        )
        assert race.status_code == 409
        assert "already on the pending shopping list" in race.json()["detail"].lower()

    # Session remains healthy for subsequent writes & purchased items can be added again
    mark_done = client.patch(
        f"{base}/{first.json()['id']}",
        json={"is_purchased": True},
        headers=headers,
    )
    assert mark_done.status_code == 200

    readded = client.post(
        base,
        json={"name": "whole milk", "category": "Dairy", "quantity": "2", "unit": "L"},
        headers=headers,
    )
    assert readded.status_code == 201


def test_migration_0008_deduplicates_safely_and_downgrades(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "m0008_test.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))

    try:
        command.upgrade(cfg, "0007_add_consumption_intel")
        engine = create_engine(db_url)
        hh_id = "11111111111111111111111111111111"
        item_id = "22222222222222222222222222222222"
        with engine.begin() as conn:
            conn.exec_driver_sql(f"INSERT INTO households (id, name) VALUES ('{hh_id}', 'Dedup Home')")
            conn.exec_driver_sql(
                f"INSERT INTO inventory_items (id, household_id, name, category, quantity, unit, minimum_stock) "
                f"VALUES ('{item_id}', '{hh_id}', 'Milk', 'Dairy', 2, 'L', 1)"
            )
            # Pending duplicates: same unit (1 L + 2 L = 3 L) + different unit (500 ml preserved in notes)
            conn.exec_driver_sql(
                "INSERT INTO shopping_list_items (id, household_id, name, category, quantity, unit, is_purchased, notes, created_at) "
                f"VALUES ('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '{hh_id}', 'Milk', 'Dairy', 1.000, 'L', 0, 'Organic', '2026-12-01 10:00:00')"
            )
            conn.exec_driver_sql(
                "INSERT INTO shopping_list_items (id, household_id, name, category, quantity, unit, is_purchased, notes, created_at) "
                f"VALUES ('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '{hh_id}', 'MILK', 'Dairy', 2.000, 'L', 0, 'Skim', '2026-12-02 10:00:00')"
            )
            conn.exec_driver_sql(
                "INSERT INTO shopping_list_items (id, household_id, name, category, quantity, unit, is_purchased, notes, created_at) "
                f"VALUES ('cccccccccccccccccccccccccccccccc', '{hh_id}', 'milk', 'Dairy', 500.000, 'ml', 0, NULL, '2026-12-03 10:00:00')"
            )
            # Purchased Milk must NOT be merged/deleted
            conn.exec_driver_sql(
                "INSERT INTO shopping_list_items (id, household_id, name, category, quantity, unit, is_purchased, purchased_at, created_at) "
                f"VALUES ('dddddddddddddddddddddddddddddddd', '{hh_id}', 'milk', 'Dairy', 1.000, 'L', 1, '2026-12-01 12:00:00', '2026-12-01 09:00:00')"
            )
            # Duplicate predictions on same date: one unevaluated, one evaluated
            conn.exec_driver_sql(
                "INSERT INTO consumption_predictions "
                "(id, household_id, inventory_item_id, item_name, category, unit, prediction_date, window_days, records_used, confidence, confidence_reason, trend_direction, behavior_shift_detected, user_corrected, evaluated_at, created_at) "
                f"VALUES ('eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee', '{hh_id}', '{item_id}', 'Milk', 'Dairy', 'L', '2026-12-20', 90, 5, 'MEDIUM', 'old', 'STABLE', 0, 0, NULL, '2026-12-20 08:00:00')"
            )
            conn.exec_driver_sql(
                "INSERT INTO consumption_predictions "
                "(id, household_id, inventory_item_id, item_name, category, unit, prediction_date, window_days, records_used, confidence, confidence_reason, trend_direction, behavior_shift_detected, user_corrected, evaluated_at, created_at) "
                f"VALUES ('ffffffffffffffffffffffffffffffff', '{hh_id}', '{item_id}', 'Milk', 'Dairy', 'L', '2026-12-20', 90, 6, 'HIGH', 'eval', 'STABLE', 0, 0, '2026-12-20 18:00:00', '2026-12-20 09:00:00')"
            )
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            # Query sqlite_master directly because SQLAlchemy's SQLite inspector skips expression indexes.
            sl_indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'shopping_list_items'")
                ).all()
            }
            cp_indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'consumption_predictions'")
                ).all()
            }
            assert "uq_shopping_list_items_pending_hh_lower_name" in sl_indexes
            assert "uq_consumption_predictions_hh_item_date" in cp_indexes

            pending_rows = conn.execute(
                text("SELECT name, quantity, unit, notes FROM shopping_list_items WHERE is_purchased = 0")
            ).mappings().all()
            assert len(pending_rows) == 1
            assert Decimal(str(pending_rows[0]["quantity"])) == Decimal("3.000")
            assert pending_rows[0]["unit"] == "L"
            assert "Organic" in pending_rows[0]["notes"]
            assert "Skim" in pending_rows[0]["notes"]
            assert "500 ml" in pending_rows[0]["notes"]

            purchased_count = conn.execute(
                text("SELECT count(*) FROM shopping_list_items WHERE is_purchased = 1")
            ).scalar()
            assert purchased_count == 1

            pred_rows = conn.execute(
                text("SELECT id, confidence_reason FROM consumption_predictions")
            ).mappings().all()
            assert len(pred_rows) == 1
            assert pred_rows[0]["confidence_reason"] == "eval"
        engine.dispose()

        command.downgrade(cfg, "0007_add_consumption_intel")
        engine = create_engine(db_url)
        with engine.connect() as conn:
            sl_indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'shopping_list_items'")
                ).all()
            }
            cp_indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'consumption_predictions'")
                ).all()
            }
        assert "uq_shopping_list_items_pending_hh_lower_name" not in sl_indexes
        assert "uq_consumption_predictions_hh_item_date" not in cp_indexes
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 4. OCR concurrent processing guard
# ---------------------------------------------------------------------------

def test_ocr_rejects_already_processing_and_concurrent_requests(
    client: TestClient,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "uploads"))
    get_settings.cache_clear()

    _, headers = _register_and_login(client, "ocr@example.com")
    hid = _create_household(client, headers, "OCR Home")
    base = f"/api/v1/households/{hid}/document-imports"

    up = client.post(
        f"{base}/upload",
        files={"file": ("list.png", _make_png_bytes(), "image/png")},
        headers=headers,
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    # Pre-marked PROCESSING document must return 409 immediately without invoking OCR
    with get_session_factory()() as db:
        doc = db.get(DocumentImport, uuid.UUID(doc_id))
        assert doc is not None
        doc.processing_status = DocumentProcessingStatus.PROCESSING.value
        db.commit()

    called = {"count": 0}

    def _should_not_run(_path, _ct):
        called["count"] += 1
        return OcrResult(text="Milk 1 L", engine="tesseract", confidence=90.0, page_count=1)

    with monkeypatch.context() as mp:
        mp.setattr("app.api.routes.document_imports.extract_document_text", _should_not_run)
        blocked = client.post(f"{base}/{doc_id}/process", headers=headers)
        assert blocked.status_code == 409
        assert called["count"] == 0

    # Reset to PENDING and run two overlapping requests concurrently
    with get_session_factory()() as db:
        doc = db.get(DocumentImport, uuid.UUID(doc_id))
        assert doc is not None
        doc.processing_status = DocumentProcessingStatus.PENDING.value
        db.commit()

    entered_ocr = threading.Event()
    release_ocr = threading.Event()
    ocr_calls = {"count": 0}
    ocr_lock = threading.Lock()
    observed_status_during_ocr: list[str] = []

    def _slow_ocr(_path, _ct):
        with ocr_lock:
            ocr_calls["count"] += 1
        # Verify the PROCESSING claim was committed and visible from a fresh DB session
        with get_session_factory()() as check_db:
            snap = check_db.get(DocumentImport, uuid.UUID(doc_id))
            assert snap is not None
            observed_status_during_ocr.append(snap.processing_status)
        entered_ocr.set()
        release_ocr.wait(timeout=5.0)
        return OcrResult(text="- Milk 1 L\n- Eggs 12 pcs", engine="tesseract", confidence=92.0, page_count=1)

    with monkeypatch.context() as mp:
        mp.setattr("app.api.routes.document_imports.extract_document_text", _slow_ocr)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut1 = pool.submit(client.post, f"{base}/{doc_id}/process", headers=headers)
            assert entered_ocr.wait(timeout=5.0)
            fut2 = pool.submit(client.post, f"{base}/{doc_id}/process", headers=headers)
            resp2 = fut2.result(timeout=5.0)
            release_ocr.set()
            resp1 = fut1.result(timeout=5.0)

    statuses = sorted([resp1.status_code, resp2.status_code])
    assert statuses == [200, 409]
    assert ocr_calls["count"] == 1
    assert observed_status_during_ocr == [DocumentProcessingStatus.PROCESSING.value]

    final_doc = client.get(f"{base}/{doc_id}", headers=headers).json()
    assert final_doc["processing_status"] == DocumentProcessingStatus.COMPLETED.value
    assert final_doc["document_type"] == "HANDWRITTEN_LIST"


# ---------------------------------------------------------------------------
# 5. Tesseract startup-only centralized configuration
# ---------------------------------------------------------------------------

def test_tesseract_config_not_mutated_per_request(monkeypatch) -> None:
    reset_tesseract_configuration()
    monkeypatch.setenv("TESSERACT_CMD", "")
    get_settings.cache_clear()

    configured = configure_tesseract_once("")
    assert configured is not None
    assert pytesseract.pytesseract.tesseract_cmd == configured

    # Set a sentinel directly on the pytesseract module attribute; per-request OCR
    # calls must NOT overwrite/mutate pytesseract.pytesseract.tesseract_cmd.
    sentinel = "/sentinel/must-not-be-overwritten"
    with monkeypatch.context() as mp:
        mp.setattr(pytesseract.pytesseract, "tesseract_cmd", sentinel)
        mp.setattr(
            "app.services.ocr_service.pytesseract.image_to_data",
            lambda *_args, **_kwargs: {
                "text": ["Milk"],
                "block_num": [1],
                "par_num": [1],
                "line_num": [1],
                "conf": [95],
            },
        )
        for _ in range(5):
            assert _configure_tesseract() == configured
            text_out, conf = run_tesseract_ocr(Image.new("RGB", (100, 100), color=(255, 255, 255)))
            assert text_out == "Milk"
            assert conf == 95.0
        # Calling configure_tesseract_once again with the same setting is also a no-op
        assert configure_tesseract_once("") == configured
        assert pytesseract.pytesseract.tesseract_cmd == sentinel

    # Restored after context manager
    assert pytesseract.pytesseract.tesseract_cmd == configured

    # Missing executable raises clear OcrEngineUnavailableError
    with pytest.raises(OcrEngineUnavailableError, match="could not be found"):
        resolve_tesseract_executable("/definitely/missing/tesseract-binary")
