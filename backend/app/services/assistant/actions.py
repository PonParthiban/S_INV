"""Controlled, user-confirmed AI action proposal & execution service.

Security invariants:
- LLM output NEVER executes a write directly; it creates a PENDING proposal row.
- Each proposal binds its exact canonical payload via SHA-256 `payload_hash`.
- Execution requires explicit user confirmation, active household membership,
  unexpired PENDING status, and matching payload hash.
- Duplicate confirm calls are idempotent via `status == CONFIRMED` + unique
  `idempotency_key`.
- All writes reuse existing domain rules and commit atomically in one transaction.
- Automatic consumption deduction is NEVER performed.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.assistant import ALLOWED_ACTION_TYPES, AssistantActionProposal, AssistantMessage
from app.models.consumption_record import ConsumptionRecord
from app.models.enums import ConsumptionSource, ItemCategory, ItemUnit
from app.models.inventory_item import InventoryItem
from app.models.shopping_list_item import ShoppingListItem
from app.services.assistant.types import ActionProposalDraft
from app.services.consumption_intelligence import evaluate_predictions_for_consumption

logger = logging.getLogger(__name__)


def canonical_payload_hash(action_type: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"action_type": action_type, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_positive_decimal(raw: Any, *, field: str) -> Decimal:
    try:
        val = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"'{field}' must be a valid number.")
    if val <= 0 or not val.is_finite():
        raise ValueError(f"'{field}' must be greater than 0.")
    return val


def _parse_nonzero_decimal(raw: Any, *, field: str) -> Decimal:
    try:
        val = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"'{field}' must be a valid number.")
    if val == 0 or not val.is_finite():
        raise ValueError(f"'{field}' cannot be 0.")
    return val


def _parse_unit(raw: Any) -> ItemUnit:
    text = str(raw or "").strip()
    for u in ItemUnit:
        if u.value.lower() == text.lower():
            return u
    raise ValueError(f"Invalid unit '{text}'. Allowed: {', '.join(u.value for u in ItemUnit)}.")


def _parse_category(raw: Any) -> ItemCategory:
    text = str(raw or "Other").strip()
    for c in ItemCategory:
        if c.value.lower() == text.lower():
            return c
    return ItemCategory.OTHER


def create_action_proposals(
    db: Session,
    *,
    household_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user_id: uuid.UUID,
    drafts: list[ActionProposalDraft],
) -> list[AssistantActionProposal]:
    if not drafts:
        return []

    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.ai_assistant_action_expire_minutes)
    created: list[AssistantActionProposal] = []

    for idx, draft in enumerate(drafts[:5]):
        if draft.action_type not in ALLOWED_ACTION_TYPES:
            continue
        payload_hash = canonical_payload_hash(draft.action_type, draft.payload)
        idem_key = f"{message_id}:{idx}:{payload_hash[:16]}"
        proposal = AssistantActionProposal(
            conversation_id=conversation_id,
            message_id=message_id,
            household_id=household_id,
            created_by=user_id,
            action_type=draft.action_type,
            payload_json=draft.payload,
            payload_hash=payload_hash,
            summary_text=draft.summary_text[:300],
            status="PENDING",
            idempotency_key=idem_key,
            expires_at=expires_at,
        )
        db.add(proposal)
        created.append(proposal)

    return created


def confirm_action_proposal(
    db: Session,
    *,
    household_id: uuid.UUID,
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AssistantActionProposal:
    proposal = db.scalar(
        select(AssistantActionProposal)
        .where(
            AssistantActionProposal.id == proposal_id,
            AssistantActionProposal.conversation_id == conversation_id,
            AssistantActionProposal.household_id == household_id,
        )
        .with_for_update()
    )
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Action proposal not found.",
        )

    # Idempotent replay protection
    if proposal.status == "CONFIRMED":
        return proposal
    if proposal.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Action proposal is already {proposal.status.lower()}.",
        )

    now = datetime.now(timezone.utc)
    expires_at = proposal.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        proposal.status = "EXPIRED"
        proposal.resolved_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Action proposal has expired. Ask the assistant to propose it again.",
        )

    expected_hash = canonical_payload_hash(proposal.action_type, proposal.payload_json)
    if proposal.payload_hash != expected_hash:
        proposal.status = "FAILED"
        proposal.error_message = "Proposal integrity verification failed."
        proposal.resolved_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Action proposal integrity check failed.",
        )

    try:
        result = _execute_confirmed_action(
            db,
            household_id=household_id,
            user_id=user_id,
            action_type=proposal.action_type,
            payload=proposal.payload_json,
        )
        proposal.status = "CONFIRMED"
        proposal.confirmed_by = user_id
        proposal.result_json = result
        proposal.error_message = None
        proposal.resolved_at = now

        db.add(
            AssistantMessage(
                conversation_id=conversation_id,
                household_id=household_id,
                role="assistant",
                content=result["message"],
                structured_data_json={"type": "action_result", "action_type": proposal.action_type, "result": result},
                provider="system",
                model="confirmed-action",
            )
        )
        db.commit()
    except HTTPException as exc:
        db.rollback()
        # Persist terminal failure message if conflict/validation error came from stale state
        if exc.status_code in (404, 409, 422):
            fresh = db.get(AssistantActionProposal, proposal_id)
            if fresh is not None and fresh.status == "PENDING":
                fresh.status = "FAILED"
                fresh.confirmed_by = user_id
                fresh.error_message = str(exc.detail)
                fresh.resolved_at = now
                db.commit()
        raise
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Database conflict while applying action."
        fresh = db.get(AssistantActionProposal, proposal_id)
        if fresh is not None and fresh.status == "PENDING":
            fresh.status = "FAILED"
            fresh.confirmed_by = user_id
            fresh.error_message = detail
            fresh.resolved_at = now
            db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(proposal)
    return proposal


def reject_action_proposal(
    db: Session,
    *,
    household_id: uuid.UUID,
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AssistantActionProposal:
    proposal = db.scalar(
        select(AssistantActionProposal)
        .where(
            AssistantActionProposal.id == proposal_id,
            AssistantActionProposal.conversation_id == conversation_id,
            AssistantActionProposal.household_id == household_id,
        )
        .with_for_update()
    )
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Action proposal not found.",
        )
    if proposal.status == "REJECTED":
        return proposal
    if proposal.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Action proposal is already {proposal.status.lower()}.",
        )

    now = datetime.now(timezone.utc)
    proposal.status = "REJECTED"
    proposal.confirmed_by = user_id
    proposal.resolved_at = now
    db.commit()
    db.refresh(proposal)
    return proposal


def _execute_confirmed_action(
    db: Session,
    *,
    household_id: uuid.UUID,
    user_id: uuid.UUID,
    action_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if action_type == "ADD_SHOPPING_ITEM":
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 150:
            raise ValueError("Item name must be between 1 and 150 characters.")
        quantity = _parse_positive_decimal(payload.get("quantity", "1"), field="quantity")
        unit = _parse_unit(payload.get("unit", "pcs"))
        category = _parse_category(payload.get("category", "Other"))
        notes = str(payload.get("notes")).strip()[:500] if payload.get("notes") else None

        existing = db.scalar(
            select(ShoppingListItem.id).where(
                ShoppingListItem.household_id == household_id,
                ShoppingListItem.is_purchased.is_(False),
                func.lower(ShoppingListItem.name) == name.lower(),
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'"{name}" is already on the pending shopping list.',
            )
        item = ShoppingListItem(
            household_id=household_id,
            name=name,
            category=category.value,
            quantity=quantity,
            unit=unit.value,
            is_purchased=False,
            notes=notes,
        )
        db.add(item)
        db.flush()
        return {
            "shopping_list_item_id": str(item.id),
            "name": item.name,
            "quantity": str(item.quantity),
            "unit": item.unit,
            "message": f"Added {item.quantity:g} {item.unit} of {item.name} to your shopping list.",
        }

    if action_type == "REMOVE_SHOPPING_ITEM":
        raw_id = payload.get("shopping_list_item_id")
        target: ShoppingListItem | None = None
        if raw_id:
            target = db.scalar(
                select(ShoppingListItem).where(
                    ShoppingListItem.id == uuid.UUID(str(raw_id)),
                    ShoppingListItem.household_id == household_id,
                )
            )
        else:
            name = str(payload.get("name", "")).strip()
            if name:
                target = db.scalar(
                    select(ShoppingListItem).where(
                        ShoppingListItem.household_id == household_id,
                        ShoppingListItem.is_purchased.is_(False),
                        func.lower(ShoppingListItem.name) == name.lower(),
                    )
                )
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Shopping list item not found.",
            )
        removed_name = target.name
        db.delete(target)
        db.flush()
        return {
            "removed_name": removed_name,
            "message": f"Removed {removed_name} from your shopping list.",
        }

    if action_type == "UPDATE_INVENTORY_QUANTITY":
        raw_id = payload.get("inventory_item_id")
        delta = _parse_nonzero_decimal(payload.get("delta"), field="delta")
        item: InventoryItem | None = None
        if raw_id:
            item = db.scalar(
                select(InventoryItem)
                .where(
                    InventoryItem.id == uuid.UUID(str(raw_id)),
                    InventoryItem.household_id == household_id,
                )
                .with_for_update()
            )
        else:
            name = str(payload.get("name", "")).strip()
            if name:
                item = db.scalar(
                    select(InventoryItem)
                    .where(
                        InventoryItem.household_id == household_id,
                        func.lower(InventoryItem.name) == name.lower(),
                    )
                    .with_for_update()
                )
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inventory item not found.",
            )

        res = db.execute(
            update(InventoryItem)
            .where(
                InventoryItem.id == item.id,
                InventoryItem.household_id == household_id,
                InventoryItem.quantity + delta >= 0,
            )
            .values(quantity=InventoryItem.quantity + delta, updated_at=func.now())
        )
        if res.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Quantity cannot go below 0.",
            )
        db.refresh(item)
        return {
            "inventory_item_id": str(item.id),
            "name": item.name,
            "new_quantity": str(item.quantity),
            "unit": item.unit,
            "message": f"Updated {item.name} quantity to {item.quantity:g} {item.unit}.",
        }

    if action_type == "CREATE_CONSUMPTION_RECORD":
        raw_id = payload.get("inventory_item_id")
        qty = _parse_positive_decimal(payload.get("quantity_consumed"), field="quantity_consumed")
        notes = str(payload.get("notes")).strip()[:500] if payload.get("notes") else "Confirmed via AI Assistant"

        item: InventoryItem | None = None
        if raw_id:
            item = db.scalar(
                select(InventoryItem)
                .where(
                    InventoryItem.id == uuid.UUID(str(raw_id)),
                    InventoryItem.household_id == household_id,
                )
                .with_for_update()
            )
        else:
            name = str(payload.get("name", "")).strip()
            if name:
                item = db.scalar(
                    select(InventoryItem)
                    .where(
                        InventoryItem.household_id == household_id,
                        func.lower(InventoryItem.name) == name.lower(),
                    )
                    .with_for_update()
                )
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inventory item not found.",
            )

        res = db.execute(
            update(InventoryItem)
            .where(
                InventoryItem.id == item.id,
                InventoryItem.household_id == household_id,
                InventoryItem.quantity >= qty,
            )
            .values(quantity=InventoryItem.quantity - qty, updated_at=func.now())
        )
        if res.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock of {item.name} to record {qty:g} {item.unit}.",
            )

        now = datetime.now(timezone.utc)
        rec = ConsumptionRecord(
            household_id=household_id,
            inventory_item_id=item.id,
            recorded_by=user_id,
            item_name=item.name,
            category=item.category,
            quantity_consumed=qty,
            unit=item.unit,
            consumed_at=now,
            source=ConsumptionSource.MANUAL.value,
            notes=notes,
        )
        db.add(rec)
        db.flush()
        evaluate_predictions_for_consumption(
            db,
            household_id=household_id,
            inventory_item_id=item.id,
            actual_quantity=qty,
            actual_unit=item.unit,
            consumed_at=now,
            user_corrected=False,
        )
        db.refresh(item)
        return {
            "consumption_record_id": str(rec.id),
            "inventory_item_id": str(item.id),
            "name": item.name,
            "quantity_consumed": str(qty),
            "unit": item.unit,
            "remaining_quantity": str(item.quantity),
            "message": f"Recorded {qty:g} {item.unit} of {item.name} consumed ({item.quantity:g} {item.unit} remaining).",
        }

    raise ValueError(f"Unsupported action type: {action_type}")
