import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.api.deps import (
    get_current_user,
    require_household_membership,
    require_household_owner,
)
from app.db.session import get_db
from app.models.enums import HouseholdRole
from app.models.household import Household, HouseholdMember
from app.models.user import User
from app.schemas.household import (
    AddMemberRequest,
    HouseholdCreateRequest,
    HouseholdMemberResponse,
    HouseholdResponse,
    HouseholdUpdateRequest,
    TransferOwnershipRequest,
    UpdateMemberRoleRequest,
)

router = APIRouter(tags=["households"])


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
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{household_id}/members",
    response_model=HouseholdMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_household_member(
    household_id: uuid.UUID,
    payload: AddMemberRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HouseholdMemberResponse:
    require_household_owner(household_id, db, current_user)

    target_user = db.scalar(select(User).where(User.email == payload.email))
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Registered user not found",
        )

    existing = db.scalar(
        select(HouseholdMember).where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.user_id == target_user.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this household",
        )

    membership = HouseholdMember(
        household_id=household_id,
        user_id=target_user.id,
        role=HouseholdRole.MEMBER.value,
    )
    db.add(membership)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this household",
        )
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(membership)
    membership.user = target_user
    return _to_member_response(membership)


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
