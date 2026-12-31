"""Idempotent, batched cleanup for expired auth sessions and household invitations.

Usage (cron / Kubernetes CronJob / maintenance command):
    python -m app.services.maintenance

Safety invariants:
- Never deletes active refresh sessions (`revoked_at IS NULL AND expires_at > now`).
- Keeps revoked/rotated refresh sessions until BOTH `expires_at <= now` AND the
  configured retention window (`REFRESH_REVOKED_RETENTION_DAYS`) has elapsed, so
  refresh-token reuse detection stays active for the full token lifetime.
- Never deletes pending, unexpired household invitations.
- Marks overdue `PENDING` invitations as `EXPIRED`, and removes terminal records
  only after `INVITATION_RETENTION_DAYS`.
- On PostgreSQL, uses a non-blocking advisory lock plus `FOR UPDATE SKIP LOCKED`
  so concurrent cleanup runs never collide or block application traffic.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import sys

from sqlalchemy import and_, delete, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.auth_session import RefreshTokenSession
from app.models.enums import InvitationStatus
from app.models.household_invitation import HouseholdInvitation

logger = logging.getLogger(__name__)

# Stable application-specific advisory lock ID for PostgreSQL cleanup runs.
_CLEANUP_ADVISORY_LOCK_ID = 4_815_162_342


@dataclass(frozen=True)
class CleanupSummary:
    sessions_deleted: int
    invitations_expired: int
    invitations_deleted: int
    skipped_locked: bool = False


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind.dialect.name == "postgresql"


def cleanup_expired_auth_sessions(
    db: Session,
    *,
    now: datetime | None = None,
    revoked_retention_days: int | None = None,
    batch_size: int = 500,
) -> int:
    """Delete expired/stale refresh sessions in batches while preserving active ones."""
    current = now or datetime.now(timezone.utc)
    retention = (
        get_settings().refresh_revoked_retention_days
        if revoked_retention_days is None
        else max(0, revoked_retention_days)
    )
    revoked_cutoff = current - timedelta(days=retention)
    use_skip_locked = _is_postgresql(db)
    total_deleted = 0

    eligible_filter = or_(
        and_(
            RefreshTokenSession.revoked_at.is_(None),
            RefreshTokenSession.expires_at <= current,
        ),
        and_(
            RefreshTokenSession.revoked_at.is_not(None),
            RefreshTokenSession.revoked_at <= revoked_cutoff,
            RefreshTokenSession.expires_at <= current,
        ),
    )

    while True:
        id_stmt = (
            select(RefreshTokenSession.id)
            .where(eligible_filter)
            .order_by(RefreshTokenSession.expires_at.asc(), RefreshTokenSession.id.asc())
            .limit(batch_size)
        )
        if use_skip_locked:
            id_stmt = id_stmt.with_for_update(skip_locked=True)

        ids = list(db.scalars(id_stmt).all())
        if not ids:
            break

        result = db.execute(
            delete(RefreshTokenSession).where(RefreshTokenSession.id.in_(ids))
        )
        db.commit()
        deleted = int(result.rowcount or 0)
        total_deleted += deleted
        if deleted < batch_size:
            break

    return total_deleted


def cleanup_expired_invitations(
    db: Session,
    *,
    now: datetime | None = None,
    retention_days: int | None = None,
    batch_size: int = 500,
) -> tuple[int, int]:
    """Expire overdue pending invitations and prune old terminal rows in batches."""
    current = now or datetime.now(timezone.utc)
    retention = (
        get_settings().invitation_retention_days
        if retention_days is None
        else max(0, retention_days)
    )
    delete_cutoff = current - timedelta(days=retention)
    use_skip_locked = _is_postgresql(db)

    # Step 1: Mark overdue PENDING invitations as EXPIRED (preserving audit history).
    total_expired = 0
    while True:
        id_stmt = (
            select(HouseholdInvitation.id)
            .where(
                HouseholdInvitation.status == InvitationStatus.PENDING.value,
                HouseholdInvitation.expires_at <= current,
            )
            .order_by(HouseholdInvitation.expires_at.asc(), HouseholdInvitation.id.asc())
            .limit(batch_size)
        )
        if use_skip_locked:
            id_stmt = id_stmt.with_for_update(skip_locked=True)

        ids = list(db.scalars(id_stmt).all())
        if not ids:
            break

        result = db.execute(
            update(HouseholdInvitation)
            .where(HouseholdInvitation.id.in_(ids))
            .values(status=InvitationStatus.EXPIRED.value, updated_at=current)
        )
        db.commit()
        expired = int(result.rowcount or 0)
        total_expired += expired
        if expired < batch_size:
            break

    # Step 2: Delete old terminal invitations (never touches valid PENDING rows).
    terminal_statuses = (
        InvitationStatus.EXPIRED.value,
        InvitationStatus.REVOKED.value,
        InvitationStatus.ACCEPTED.value,
    )
    total_deleted = 0
    while True:
        id_stmt = (
            select(HouseholdInvitation.id)
            .where(
                HouseholdInvitation.status.in_(terminal_statuses),
                HouseholdInvitation.updated_at <= delete_cutoff,
            )
            .order_by(HouseholdInvitation.updated_at.asc(), HouseholdInvitation.id.asc())
            .limit(batch_size)
        )
        if use_skip_locked:
            id_stmt = id_stmt.with_for_update(skip_locked=True)

        ids = list(db.scalars(id_stmt).all())
        if not ids:
            break

        result = db.execute(
            delete(HouseholdInvitation).where(HouseholdInvitation.id.in_(ids))
        )
        db.commit()
        deleted = int(result.rowcount or 0)
        total_deleted += deleted
        if deleted < batch_size:
            break

    return total_expired, total_deleted


def run_security_cleanup_once(
    db: Session,
    *,
    now: datetime | None = None,
    revoked_retention_days: int | None = None,
    invitation_retention_days: int | None = None,
    batch_size: int = 500,
) -> CleanupSummary:
    """Run session and invitation cleanup, guarded by a PG advisory lock when available."""
    use_advisory = _is_postgresql(db)
    locked = False
    if use_advisory:
        locked = bool(
            db.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": _CLEANUP_ADVISORY_LOCK_ID},
            ).scalar()
        )
        if not locked:
            logger.info("Skipping security cleanup; another instance holds the advisory lock")
            return CleanupSummary(
                sessions_deleted=0,
                invitations_expired=0,
                invitations_deleted=0,
                skipped_locked=True,
            )

    try:
        sessions_deleted = cleanup_expired_auth_sessions(
            db,
            now=now,
            revoked_retention_days=revoked_retention_days,
            batch_size=batch_size,
        )
        invitations_expired, invitations_deleted = cleanup_expired_invitations(
            db,
            now=now,
            retention_days=invitation_retention_days,
            batch_size=batch_size,
        )
        return CleanupSummary(
            sessions_deleted=sessions_deleted,
            invitations_expired=invitations_expired,
            invitations_deleted=invitations_deleted,
            skipped_locked=False,
        )
    finally:
        if use_advisory and locked:
            db.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": _CLEANUP_ADVISORY_LOCK_ID},
            )
            db.commit()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with get_session_factory()() as db:
        summary = run_security_cleanup_once(db)
    logger.info(
        "Security cleanup finished: sessions_deleted=%d invitations_expired=%d invitations_deleted=%d skipped_locked=%s",
        summary.sessions_deleted,
        summary.invitations_expired,
        summary.invitations_deleted,
        summary.skipped_locked,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
