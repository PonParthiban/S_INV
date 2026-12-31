from datetime import datetime, timedelta, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.api.deps import (
    get_current_user,
    require_household_membership,
    require_household_owner,
)
from app.core.config import get_settings
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.core.security import (
    constant_time_equals,
    generate_opaque_token,
    hash_opaque_token,
)
from app.db.session import get_db
from app.models.enums import HouseholdRole, InvitationStatus
from app.models.household import Household, HouseholdMember
from app.models.household_invitation import HouseholdInvitation
from app.models.user import User
from app.schemas.household import (
    AddMemberRequest,
    CreateInvitationRequest,
    HouseholdCreateRequest,
    HouseholdMemberResponse,
    HouseholdResponse,
    HouseholdUpdateRequest,
    InvitationResponse,
    TransferOwnershipRequest,
    UpdateMemberRoleRequest,
    UserInvitationResponse,
)
from app.services.document_storage import delete_household_upload_dir
from app.services.invitation_email import (
    InvitationEmailMessage,
    build_invitation_accept_url,
    get_invitation_email_provider,
)

router = APIRouter(tags=["households"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _effective_invitation_status(inv: HouseholdInvitation, now: datetime) -> InvitationStatus:
    if inv.status == InvitationStatus.PENDING.value and _as_utc(inv.expires_at) <= now:
        return InvitationStatus.EXPIRED
    return InvitationStatus(inv.status)


def _to_household_response(membership: HouseholdMember) -> HouseholdResponse:
    household = membership.household
    return HouseholdResponse(
        id=household.id,
        name=household.name,
        role=HouseholdRole(membership.role),
        created_at=household.created_at,
        updated_at=household.updated_at,
    )


def _to_member_response(membership: HouseholdMember) -> HouseholdMemberResponse:
    user = membership.user
    return HouseholdMemberResponse(
        id=membership.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=HouseholdRole(membership.role),
        created_at=membership.created_at,
    )


def _to_invitation_response(
    inv: HouseholdInvitation,
    now: datetime,
    *,
    household_name: str | None = None,
    delivery_status: str = "not_configured",
    dev_token: str | None = None,
) -> InvitationResponse:
    return InvitationResponse(
        id=inv.id,
        household_id=inv.household_id,
        household_name=household_name,
        email=inv.email,
        role=HouseholdRole(inv.role),
        status=_effective_invitation_status(inv, now),
        expires_at=inv.expires_at,
        accepted_at=inv.accepted_at,
        revoked_at=inv.revoked_at,
        created_at=inv.created_at,
        delivery_status=delivery_status,
        dev_invitation_token=dev_token,
    )


def _accept_invitation_locked(
    db: Session,
    invitation: HouseholdInvitation,
    current_user: User,
) -> HouseholdResponse:
    now = datetime.now(timezone.utc)

    if invitation.status != InvitationStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invitation is no longer valid (status: {invitation.status}).",
        )

    if _as_utc(invitation.expires_at) <= now:
        invitation.status = InvitationStatus.EXPIRED.value
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invitation has expired.",
        )

    if not constant_time_equals(invitation.email.strip().lower(), current_user.email.strip().lower()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued for a different email address.",
        )

    existing_member = db.scalar(
        select(HouseholdMember).where(
            HouseholdMember.household_id == invitation.household_id,
            HouseholdMember.user_id == current_user.id,
        )
    )
    if existing_member is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a member of this household.",
        )

    household = db.get(Household, invitation.household_id)
    if household is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Household not found.",
        )

    membership = HouseholdMember(
        household_id=invitation.household_id,
        user_id=current_user.id,
        role=HouseholdRole.MEMBER.value,
    )
    invitation.status = InvitationStatus.ACCEPTED.value
    invitation.accepted_by = current_user.id
    invitation.accepted_at = now
    db.add(membership)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a member of this household.",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(membership)
    membership.household = household
    return _to_household_response(membership)


@router.post("", response_model=HouseholdResponse, status_code=status.HTTP_201_CREATED)
def create_household(
    payload: HouseholdCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdResponse:
    household = Household(name=payload.name)
    membership = HouseholdMember(
        household=household,
        user_id=current_user.id,
        role=HouseholdRole.OWNER.value,
    )
    db.add_all([household, membership])
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(household)
    db.refresh(membership)
    return _to_household_response(membership)


@router.get("", response_model=list[HouseholdResponse])
def list_my_households(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[HouseholdResponse]:
    stmt = (
        select(HouseholdMember)
        .options(joinedload(HouseholdMember.household))
        .where(HouseholdMember.user_id == current_user.id)
        .order_by(HouseholdMember.created_at.desc())
    )
    memberships = db.scalars(stmt).all()
    return [_to_household_response(membership) for membership in memberships]


# Static /invitations routes MUST be registered before /{household_id} so "invitations"
# is never parsed as a UUID path parameter.
@router.get("/invitations", response_model=list[UserInvitationResponse])
def list_my_invitations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UserInvitationResponse]:
    """List pending, unexpired household invitations addressed to the current user."""
    now = datetime.now(timezone.utc)
    rows = db.execute(
        select(HouseholdInvitation, Household.name)
        .join(Household, Household.id == HouseholdInvitation.household_id)
        .where(
            func.lower(HouseholdInvitation.email) == current_user.email.strip().lower(),
            HouseholdInvitation.status == InvitationStatus.PENDING.value,
            HouseholdInvitation.expires_at > now,
        )
        .order_by(HouseholdInvitation.created_at.desc())
    ).all()
    return [
        UserInvitationResponse(
            id=inv.id,
            household_id=inv.household_id,
            household_name=hh_name,
            email=inv.email,
            role=HouseholdRole(inv.role),
            status=InvitationStatus(inv.status),
            expires_at=inv.expires_at,
            created_at=inv.created_at,
        )
        for inv, hh_name in rows
    ]


@router.post("/invitations/{token}/accept", response_model=HouseholdResponse)
def accept_invitation_by_token(
    token: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"invitations:accept:ip:{client_ip}", settings.rate_limit_invitations_per_minute)
    enforce_rate_limit(f"invitations:accept:user:{current_user.id}", settings.rate_limit_invitations_per_minute)

    token_hash = hash_opaque_token(token.strip())
    invitation = db.scalar(
        select(HouseholdInvitation)
        .where(HouseholdInvitation.token_hash == token_hash)
        .with_for_update()
    )
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found.",
        )
    return _accept_invitation_locked(db, invitation, current_user)


@router.post("/invitations/id/{invitation_id}/accept", response_model=HouseholdResponse)
def accept_invitation_by_id(
    invitation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdResponse:
    """In-app acceptance endpoint matching the authenticated user's verified email."""
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"invitations:accept:ip:{client_ip}", settings.rate_limit_invitations_per_minute)
    enforce_rate_limit(f"invitations:accept:user:{current_user.id}", settings.rate_limit_invitations_per_minute)

    invitation = db.scalar(
        select(HouseholdInvitation)
        .where(HouseholdInvitation.id == invitation_id)
        .with_for_update()
    )
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found.",
        )
    return _accept_invitation_locked(db, invitation, current_user)


@router.post("/invitations/{invitation_id}/revoke", response_model=InvitationResponse)
def revoke_invitation(
    invitation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvitationResponse:
    invitation = db.scalar(
        select(HouseholdInvitation)
        .where(HouseholdInvitation.id == invitation_id)
        .with_for_update()
    )
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found.",
        )

    require_household_owner(invitation.household_id, db, current_user)

    now = datetime.now(timezone.utc)
    if invitation.status != InvitationStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot revoke invitation with status {invitation.status}.",
        )

    invitation.status = InvitationStatus.REVOKED.value
    invitation.revoked_at = now
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(invitation)
    return _to_invitation_response(invitation, now)


@router.get("/{household_id}", response_model=HouseholdResponse)
def get_household(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdResponse:
    membership = require_household_membership(household_id, db, current_user)
    return _to_household_response(membership)


@router.patch("/{household_id}", response_model=HouseholdResponse)
def update_household(
    household_id: uuid.UUID,
    payload: HouseholdUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdResponse:
    membership = require_household_owner(household_id, db, current_user)
    household = membership.household
    household.name = payload.name
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(household)
    return _to_household_response(membership)


@router.delete("/{household_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_household(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    membership = require_household_owner(household_id, db, current_user)
    household = membership.household
    db.delete(household)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    # Clean up uploaded documents strictly after the DB deletion has committed.
    # Failures are logged inside the helper and never fail the already-committed delete.
    delete_household_upload_dir(household_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{household_id}/invitations",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_household_invitation(
    household_id: uuid.UUID,
    payload: CreateInvitationRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvitationResponse:
    """Create a consent-based invitation without revealing whether the email is registered."""
    owner_membership = require_household_owner(household_id, db, current_user)
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"invitations:create:ip:{client_ip}", settings.rate_limit_invitations_per_minute)
    enforce_rate_limit(
        f"invitations:create:user:{current_user.id}",
        settings.rate_limit_invitations_per_minute,
    )

    normalized_email = payload.email.strip().lower()
    now = datetime.now(timezone.utc)

    # Check only membership in THIS household (never probe global users table).
    already_member = db.scalar(
        select(HouseholdMember.id)
        .join(User, User.id == HouseholdMember.user_id)
        .where(
            HouseholdMember.household_id == household_id,
            func.lower(User.email) == normalized_email,
        )
        .limit(1)
    )
    if already_member is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email is already a member of this household.",
        )

    # Expire any stale pending invitation for the same household & email before checking duplicates.
    existing_pending = db.scalar(
        select(HouseholdInvitation)
        .where(
            HouseholdInvitation.household_id == household_id,
            func.lower(HouseholdInvitation.email) == normalized_email,
            HouseholdInvitation.status == InvitationStatus.PENDING.value,
        )
        .with_for_update()
    )
    if existing_pending is not None:
        if _as_utc(existing_pending.expires_at) <= now:
            existing_pending.status = InvitationStatus.EXPIRED.value
            db.flush()
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A pending invitation already exists for this email.",
            )

    raw_token = generate_opaque_token(32)
    invitation = HouseholdInvitation(
        household_id=household_id,
        invited_by=current_user.id,
        email=normalized_email,
        token_hash=hash_opaque_token(raw_token),
        role=HouseholdRole.MEMBER.value,
        status=InvitationStatus.PENDING.value,
        expires_at=now + timedelta(hours=max(1, settings.invitation_expire_hours)),
    )
    db.add(invitation)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A pending invitation already exists for this email.",
        )
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(invitation)

    # Route delivery through the vendor-neutral email provider boundary.
    # Never log raw_token or claim delivery occurred when unconfigured/misconfigured.
    email_provider = get_invitation_email_provider()
    delivery = email_provider.send_invitation(
        InvitationEmailMessage(
            recipient_email=normalized_email,
            household_name=owner_membership.household.name,
            inviter_name=current_user.full_name,
            expires_at=invitation.expires_at,
            accept_url=build_invitation_accept_url(raw_token),
            raw_token=raw_token,
        )
    )

    # Only return raw invitation token in non-production dev/test mode since email delivery
    # is not configured; never expose or log it in production.
    dev_token = None if settings.is_production else raw_token
    return _to_invitation_response(
        invitation,
        now,
        household_name=owner_membership.household.name,
        delivery_status=delivery.status,
        dev_token=dev_token,
    )


@router.get("/{household_id}/invitations", response_model=list[InvitationResponse])
def list_household_invitations(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[InvitationResponse]:
    owner_membership = require_household_owner(household_id, db, current_user)
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(HouseholdInvitation)
        .where(HouseholdInvitation.household_id == household_id)
        .order_by(HouseholdInvitation.created_at.desc())
    ).all()
    return [
        _to_invitation_response(inv, now, household_name=owner_membership.household.name)
        for inv in rows
    ]


@router.post(
    "/{household_id}/members",
    status_code=status.HTTP_410_GONE,
)
def add_household_member_deprecated(
    household_id: uuid.UUID,
    _payload: AddMemberRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Direct member addition is removed to prevent enumeration and unconsented joins."""
    require_household_owner(household_id, db, current_user)
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=(
            "Direct member addition has been replaced by consent-based invitations. "
            "Use POST /api/v1/households/{household_id}/invitations."
        ),
    )


@router.get("/{household_id}/members", response_model=list[HouseholdMemberResponse])
def list_household_members(
    household_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[HouseholdMemberResponse]:
    require_household_membership(household_id, db, current_user)

    role_order = case(
        (HouseholdMember.role == HouseholdRole.OWNER.value, 0),
        else_=1,
    )
    stmt = (
        select(HouseholdMember)
        .options(joinedload(HouseholdMember.user))
        .where(HouseholdMember.household_id == household_id)
        .order_by(role_order, HouseholdMember.created_at.asc())
    )
    memberships = db.scalars(stmt).all()
    return [_to_member_response(membership) for membership in memberships]


@router.delete(
    "/{household_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_household_member(
    household_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_household_owner(household_id, db, current_user)

    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Owner cannot remove themselves from the household",
        )

    target_membership = db.scalar(
        select(HouseholdMember)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.user_id == user_id,
        )
        .with_for_update()
    )
    if target_membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Household member not found",
        )

    if target_membership.role == HouseholdRole.OWNER.value:
        owner_count = db.scalar(
            select(func.count())
            .select_from(HouseholdMember)
            .where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role == HouseholdRole.OWNER.value,
            )
        )
        if (owner_count or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Household must have at least one owner",
            )

    db.delete(target_membership)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{household_id}/members/{user_id}/role",
    response_model=HouseholdMemberResponse,
)
def update_member_role(
    household_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: UpdateMemberRoleRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdMemberResponse:
    require_household_owner(household_id, db, current_user)

    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot change your own role; use ownership transfer instead",
        )

    target_membership = db.scalar(
        select(HouseholdMember)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.user_id == user_id,
        )
        .with_for_update()
    )
    if target_membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Household member not found",
        )

    if payload.role == HouseholdRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot assign OWNER role through role update; use ownership transfer",
        )

    if target_membership.role == HouseholdRole.OWNER.value and payload.role == HouseholdRole.MEMBER:
        owner_count = db.scalar(
            select(func.count())
            .select_from(HouseholdMember)
            .where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role == HouseholdRole.OWNER.value,
            )
        )
        if (owner_count or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Household must have at least one owner",
            )

    target_membership.role = payload.role.value
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(target_membership)
    return _to_member_response(target_membership)


@router.post(
    "/{household_id}/transfer-ownership",
    response_model=HouseholdMemberResponse,
)
def transfer_ownership(
    household_id: uuid.UUID,
    payload: TransferOwnershipRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdMemberResponse:
    require_household_owner(household_id, db, current_user)

    if payload.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already the owner of this household",
        )

    # Lock household membership rows to serialize concurrent ownership changes.
    memberships = db.scalars(
        select(HouseholdMember)
        .where(HouseholdMember.household_id == household_id)
        .with_for_update()
    ).all()

    caller_membership = next((m for m in memberships if m.user_id == current_user.id), None)
    target_membership = next((m for m in memberships if m.user_id == payload.user_id), None)

    if target_membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user is not a member of this household",
        )
    if caller_membership is None or caller_membership.role != HouseholdRole.OWNER.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only household owners can perform this action",
        )

    caller_membership.role = HouseholdRole.MEMBER.value
    target_membership.role = HouseholdRole.OWNER.value
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(target_membership)
    return _to_member_response(target_membership)
