from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import build_engine_kwargs, check_database_health, get_db, reset_db_state
from app.models import (
    ALLOWED_CATEGORIES,
    ALLOWED_ROLES,
    ALLOWED_UNITS,
    Household,
    HouseholdMember,
    HouseholdRole,
    InventoryItem,
    ItemCategory,
    ItemUnit,
    User,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _alembic_config() -> Config:
    return Config(str(BACKEND_ROOT / "alembic.ini"))


def _make_disposable_session(tmp_path: Path, monkeypatch) -> tuple[Path, sessionmaker[Session]]:
    db_path = tmp_path / "test_smart_pantry.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()

    command.upgrade(_alembic_config(), "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    return db_path, factory


def test_build_engine_kwargs_for_postgresql_pooling() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://user:pass@localhost:5432/pantry",
        db_pool_size=8,
        db_max_overflow=16,
        db_pool_timeout=45,
        db_pool_recycle=900,
    )
    kwargs = build_engine_kwargs(settings)
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["future"] is True
    assert kwargs["pool_size"] == 8
    assert kwargs["max_overflow"] == 16
    assert kwargs["pool_timeout"] == 45
    assert kwargs["pool_recycle"] == 900
    assert "connect_args" not in kwargs


def test_database_health_and_get_db_with_disposable_db(tmp_path: Path, monkeypatch) -> None:
    _make_disposable_session(tmp_path, monkeypatch)
    try:
        assert check_database_health() is True

        gen = get_db()
        session = next(gen)
        assert isinstance(session, Session)
        with pytest.raises(StopIteration):
            next(gen)
    finally:
        reset_db_state()
        get_settings.cache_clear()


def test_database_health_handles_connection_failure(monkeypatch) -> None:
    class FailingEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr("app.db.session.get_engine", lambda: FailingEngine())
    assert check_database_health() is False


def test_alembic_upgrade_downgrade_upgrade_cycle(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "migration_cycle.db"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    cfg = _alembic_config()
    expected_tables = {"users", "households", "household_members", "inventory_items"}

    try:
        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert expected_tables.issubset(set(inspector.get_table_names()))

        item_indexes = {idx["name"] for idx in inspector.get_indexes("inventory_items")}
        assert "ix_inventory_items_household_id" in item_indexes
        assert "ix_inventory_items_household_category" in item_indexes
        assert "ix_inventory_items_household_updated_at" in item_indexes
        assert "ix_inventory_items_household_name" in item_indexes

        member_indexes = {idx["name"] for idx in inspector.get_indexes("household_members")}
        assert "ix_household_members_household_id" in member_indexes
        assert "ix_household_members_user_id" in member_indexes

        user_indexes = {idx["name"] for idx in inspector.get_indexes("users")}
        assert "ix_users_email" in user_indexes
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert expected_tables.isdisjoint(set(inspector.get_table_names()))
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert expected_tables.issubset(set(inspector.get_table_names()))
        engine.dispose()
    finally:
        reset_db_state()
        get_settings.cache_clear()


def test_fixed_enum_constants() -> None:
    assert ALLOWED_ROLES == ("OWNER", "MEMBER")
    assert ALLOWED_CATEGORIES == (
        "Grains",
        "Dairy",
        "Produce",
        "Spices",
        "Oils",
        "Snacks",
        "Beverages",
        "Other",
    )
    assert ALLOWED_UNITS == ("pcs", "packets", "g", "kg", "ml", "L")


def test_model_relationships_and_cascade_delete(tmp_path: Path, monkeypatch) -> None:
    _, session_factory = _make_disposable_session(tmp_path, monkeypatch)
    try:
        with session_factory() as db:
            user = User(email="alice@example.com", full_name="Alice", password_hash="hashed")
            household = Household(name="Main Kitchen")
            membership = HouseholdMember(
                household=household,
                user=user,
                role=HouseholdRole.OWNER.value,
            )
            item = InventoryItem(
                household=household,
                name="Basmati Rice",
                category=ItemCategory.GRAINS.value,
                quantity=Decimal("2.500"),
                unit=ItemUnit.KG.value,
                minimum_stock=Decimal("1.000"),
            )
            db.add_all([user, household, membership, item])
            db.commit()

            loaded_household = db.get(Household, household.id)
            assert loaded_household is not None
            assert len(loaded_household.members) == 1
            assert loaded_household.members[0].user.email == "alice@example.com"
            assert loaded_household.members[0].role == "OWNER"
            assert len(loaded_household.inventory_items) == 1
            assert loaded_household.inventory_items[0].quantity == Decimal("2.500")
            assert loaded_household.created_at is not None
            assert loaded_household.updated_at is not None

            db.delete(loaded_household)
            db.commit()

            assert db.query(HouseholdMember).count() == 0
            assert db.query(InventoryItem).count() == 0
            assert db.query(User).count() == 1
    finally:
        reset_db_state()
        get_settings.cache_clear()


def test_model_constraints(tmp_path: Path, monkeypatch) -> None:
    _, session_factory = _make_disposable_session(tmp_path, monkeypatch)
    try:
        with session_factory() as db:
            user = User(email="bob@example.com", full_name="Bob", password_hash="hashed")
            household = Household(name="Home")
            db.add_all([user, household])
            db.commit()

            # Duplicate email
            with pytest.raises(IntegrityError):
                db.add(User(email="bob@example.com", full_name="Bob 2", password_hash="hashed"))
                db.commit()
            db.rollback()

            # Blank household name
            with pytest.raises(IntegrityError):
                db.add(Household(name="   "))
                db.commit()
            db.rollback()

            # Invalid membership role
            with pytest.raises(IntegrityError):
                db.add(HouseholdMember(household_id=household.id, user_id=user.id, role="ADMIN"))
                db.commit()
            db.rollback()

            # Duplicate household membership
            db.add(HouseholdMember(household_id=household.id, user_id=user.id, role="OWNER"))
            db.commit()
            with pytest.raises(IntegrityError):
                db.add(HouseholdMember(household_id=household.id, user_id=user.id, role="MEMBER"))
                db.commit()
            db.rollback()

            # Negative quantity
            with pytest.raises(IntegrityError):
                db.add(
                    InventoryItem(
                        household_id=household.id,
                        name="Milk",
                        category="Dairy",
                        quantity=Decimal("-1"),
                        unit="L",
                        minimum_stock=Decimal("1"),
                    )
                )
                db.commit()
            db.rollback()

            # Negative minimum_stock
            with pytest.raises(IntegrityError):
                db.add(
                    InventoryItem(
                        household_id=household.id,
                        name="Milk",
                        category="Dairy",
                        quantity=Decimal("1"),
                        unit="L",
                        minimum_stock=Decimal("-0.5"),
                    )
                )
                db.commit()
            db.rollback()

            # Invalid category
            with pytest.raises(IntegrityError):
                db.add(
                    InventoryItem(
                        household_id=household.id,
                        name="Soap",
                        category="Cleaning",
                        quantity=Decimal("1"),
                        unit="pcs",
                        minimum_stock=Decimal("0"),
                    )
                )
                db.commit()
            db.rollback()

            # Invalid unit
            with pytest.raises(IntegrityError):
                db.add(
                    InventoryItem(
                        household_id=household.id,
                        name="Flour",
                        category="Grains",
                        quantity=Decimal("1"),
                        unit="lbs",
                        minimum_stock=Decimal("0"),
                    )
                )
                db.commit()
            db.rollback()

            # Blank inventory item name
            with pytest.raises(IntegrityError):
                db.add(
                    InventoryItem(
                        household_id=household.id,
                        name="  ",
                        category="Other",
                        quantity=Decimal("1"),
                        unit="pcs",
                        minimum_stock=Decimal("0"),
                    )
                )
                db.commit()
            db.rollback()
    finally:
        reset_db_state()
        get_settings.cache_clear()
