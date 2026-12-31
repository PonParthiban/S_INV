from datetime import datetime, timezone
import logging
import math
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_household_membership
from app.core.config import get_settings
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.db.session import get_db, get_session_factory
from app.models.document_import import DocumentImport, ReceiptPrice
from app.models.enums import DocumentProcessingStatus, DocumentType
from app.models.inventory_item import InventoryItem
from app.models.shopping_list_item import ShoppingListItem
from app.models.user import User
from app.schemas.document_import import (
    DocumentClassificationUpdateRequest,
    DocumentConfirmRequest,
    DocumentConfirmResponse,
    DocumentExtractionResponse,
    DocumentExtractionUpdateRequest,
    DocumentImportListResponse,
    DocumentImportResponse,
    ExtractedDocumentData,
    ImportDestination,
    ReceiptConfirmAction,
)
from app.services.document_extraction import classify_document, extract_structured_data
from app.services.document_storage import (
    DocumentSizeLimitError,
    DocumentValidationError,
    delete_document_file,
    resolve_stored_path,
    sanitize_original_filename,
    stream_upload_to_disk,
)
from app.services.ocr_service import (
    AiProviderUnavailableError,
    OcrEngineUnavailableError,
    OcrProcessingTimeoutError,
    check_optional_ai_provider,
    extract_document_text,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/households/{household_id}/document-imports",
    tags=["document-imports"],
)


def _to_response(doc: DocumentImport) -> DocumentImportResponse:
    return DocumentImportResponse(
        id=doc.id,
        household_id=doc.household_id,
        uploaded_by=doc.uploaded_by,
        original_filename=doc.original_filename,
        content_type=doc.content_type,
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        document_type=DocumentType(doc.document_type),
        processing_status=DocumentProcessingStatus(doc.processing_status),
        extracted_text=doc.extracted_text,
        extracted_data=doc.extracted_data,
        ocr_engine=doc.ocr_engine,
        ocr_confidence=doc.ocr_confidence,
        error_message=doc.error_message,
        is_applied=doc.is_applied,
        applied_at=doc.applied_at,
        applied_summary=doc.applied_summary,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _get_doc_or_404(
    db: Session,
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    for_update: bool = False,
) -> DocumentImport:
    stmt = select(DocumentImport).where(
        DocumentImport.id == document_id,
        DocumentImport.household_id == household_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    doc = db.scalar(stmt)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document import not found",
        )
    return doc


@router.post("/upload", response_model=DocumentImportResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    household_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportResponse:
    require_household_membership(household_id, db, current_user)
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"upload:ip:{client_ip}", settings.rate_limit_upload_per_minute)
    enforce_rate_limit(f"upload:user:{current_user.id}", settings.rate_limit_upload_per_minute)

    safe_original_name = sanitize_original_filename(file.filename)
    stored_filename: str | None = None

    try:
        try:
            _, canonical_mime, file_size, page_count, stored_filename = await stream_upload_to_disk(
                household_id=household_id,
                filename=safe_original_name,
                upload_file=file,
            )
        except DocumentSizeLimitError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            )
        except DocumentValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            )
    finally:
        await file.close()

    doc = DocumentImport(
        household_id=household_id,
        uploaded_by=current_user.id,
        original_filename=safe_original_name,
        stored_filename=stored_filename,
        content_type=canonical_mime,
        file_size_bytes=file_size,
        page_count=page_count,
        document_type=DocumentType.UNKNOWN.value,
        processing_status=DocumentProcessingStatus.PENDING.value,
    )
    db.add(doc)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        if stored_filename:
            delete_document_file(household_id, stored_filename)
        raise

    db.refresh(doc)
    return _to_response(doc)


@router.get("", response_model=DocumentImportListResponse)
def list_document_imports(
    household_id: uuid.UUID,
    document_type: DocumentType | None = Query(default=None),
    processing_status: DocumentProcessingStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportListResponse:
    require_household_membership(household_id, db, current_user)

    filters = [DocumentImport.household_id == household_id]
    if document_type is not None:
        filters.append(DocumentImport.document_type == document_type.value)
    if processing_status is not None:
        filters.append(DocumentImport.processing_status == processing_status.value)

    total = db.scalar(select(func.count()).select_from(DocumentImport).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    offset = (page - 1) * page_size

    rows = db.scalars(
        select(DocumentImport)
        .where(*filters)
        .order_by(DocumentImport.created_at.desc(), DocumentImport.id.asc())
        .offset(offset)
        .limit(page_size)
    ).all()

    return DocumentImportListResponse(
        items=[_to_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{document_id}", response_model=DocumentImportResponse)
def get_document_import(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportResponse:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id)
    return _to_response(doc)


@router.post("/{document_id}/process", response_model=DocumentImportResponse)
def process_document_import(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportResponse:
    require_household_membership(household_id, db, current_user)
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"process:ip:{client_ip}", settings.rate_limit_process_per_minute)
    enforce_rate_limit(f"process:user:{current_user.id}", settings.rate_limit_process_per_minute)

    # Phase 1: Atomically claim the document with a conditional status transition.
    claim_stmt = (
        update(DocumentImport)
        .where(
            DocumentImport.id == document_id,
            DocumentImport.household_id == household_id,
            DocumentImport.is_applied.is_(False),
            DocumentImport.processing_status != DocumentProcessingStatus.PROCESSING.value,
        )
        .values(
            processing_status=DocumentProcessingStatus.PROCESSING.value,
            error_message=None,
            updated_at=func.now(),
        )
    )
    try:
        claim_result = db.execute(claim_stmt)
        if claim_result.rowcount == 0:
            db.rollback()
            existing = _get_doc_or_404(db, household_id, document_id)
            if existing.is_applied:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This document import has already been confirmed and applied.",
                )
            if existing.processing_status == DocumentProcessingStatus.PROCESSING.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This document import is already being processed.",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This document import cannot be processed in its current state.",
            )

        claimed_row = db.execute(
            select(DocumentImport.stored_filename, DocumentImport.content_type).where(
                DocumentImport.id == document_id,
                DocumentImport.household_id == household_id,
            )
        ).one()
        stored_filename: str = claimed_row.stored_filename
        content_type: str = claimed_row.content_type
        db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError:
        db.rollback()
        raise
    finally:
        # Release the DB connection/session before running potentially slow OCR work.
        db.close()

    # Phase 2: Perform OCR and extraction with NO database session or transaction held open.
    succeeded = False
    ocr_result = None
    doc_type = None
    extracted = None
    error_message: str | None = None

    try:
        check_optional_ai_provider()
        stored_path = resolve_stored_path(household_id, stored_filename)
        if not stored_path.exists():
            raise FileNotFoundError("Stored document file is missing on server.")

        ocr_result = extract_document_text(stored_path, content_type)
        doc_type, _ = classify_document(ocr_result.text)
        extracted = extract_structured_data(doc_type, ocr_result.text, ocr_result.confidence)
        succeeded = True
    except OcrProcessingTimeoutError:
        logger.warning("OCR timed out for document_id=%s household_id=%s", document_id, household_id)
        error_message = "Document OCR timed out. Please try a smaller or clearer image."
    except OcrEngineUnavailableError:
        logger.warning("OCR engine unavailable for document_id=%s", document_id)
        error_message = "OCR service is currently unavailable on the server."
    except AiProviderUnavailableError:
        logger.warning("Optional AI provider unavailable for document_id=%s", document_id)
        error_message = "Optional AI extraction provider is not configured or unavailable."
    except DocumentValidationError as exc:
        logger.warning("Document validation failed during processing document_id=%s", document_id)
        error_message = str(exc)
    except FileNotFoundError:
        logger.warning("Stored file missing for document_id=%s household_id=%s", document_id, household_id)
        error_message = "Stored document file could not be found."
    except ValueError:
        logger.warning("Invalid document content during processing document_id=%s", document_id)
        error_message = "Document could not be processed due to invalid content or dimensions."
    except Exception:
        logger.exception("Unexpected error while processing document_id=%s", document_id)
        error_message = "Unexpected error while processing document."

    # Phase 3: Persist final processing result in a short fresh database transaction.
    with get_session_factory()() as save_db:
        doc = _get_doc_or_404(save_db, household_id, document_id, for_update=True)
        if doc.is_applied:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This document import has already been confirmed and applied.",
            )

        if succeeded and ocr_result is not None and doc_type is not None and extracted is not None:
            doc.extracted_text = ocr_result.text
            doc.ocr_engine = ocr_result.engine
            doc.ocr_confidence = ocr_result.confidence
            doc.page_count = ocr_result.page_count
            doc.document_type = doc_type.value
            doc.extracted_data = extracted.model_dump(mode="json")
            doc.processing_status = DocumentProcessingStatus.COMPLETED.value
            doc.error_message = None
        else:
            doc.processing_status = DocumentProcessingStatus.FAILED.value
            doc.error_message = error_message or "Unexpected error while processing document."

        try:
            save_db.commit()
        except SQLAlchemyError:
            save_db.rollback()
            raise

        save_db.refresh(doc)
        return _to_response(doc)


@router.patch("/{document_id}/classification", response_model=DocumentImportResponse)
def update_document_classification(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: DocumentClassificationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportResponse:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id)

    if doc.is_applied:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot change classification after the import has been confirmed.",
        )

    doc.document_type = payload.document_type.value
    if payload.reextract and doc.extracted_text is not None:
        extracted = extract_structured_data(
            payload.document_type,
            doc.extracted_text,
            doc.ocr_confidence,
        )
        doc.extracted_data = extracted.model_dump(mode="json")

    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(doc)
    return _to_response(doc)


@router.get("/{document_id}/extraction", response_model=DocumentExtractionResponse)
def get_document_extraction(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentExtractionResponse:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id)

    parsed_data = (
        ExtractedDocumentData.model_validate(doc.extracted_data)
        if doc.extracted_data is not None
        else None
    )
    return DocumentExtractionResponse(
        document_id=doc.id,
        document_type=DocumentType(doc.document_type),
        processing_status=DocumentProcessingStatus(doc.processing_status),
        ocr_engine=doc.ocr_engine,
        ocr_confidence=doc.ocr_confidence,
        extracted_text=doc.extracted_text,
        extracted_data=parsed_data,
    )


@router.patch("/{document_id}/extraction", response_model=DocumentImportResponse)
def update_document_extraction(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: DocumentExtractionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentImportResponse:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id)

    if doc.is_applied:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot edit extracted data after the import has been confirmed.",
        )

    doc.document_type = payload.extracted_data.document_type.value
    doc.extracted_data = payload.extracted_data.model_dump(mode="json")

    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(doc)
    return _to_response(doc)


@router.post("/{document_id}/confirm", response_model=DocumentConfirmResponse)
def confirm_document_import(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: DocumentConfirmRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentConfirmResponse:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id, for_update=True)

    if doc.is_applied:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This document import has already been applied.",
        )
    if doc.processing_status != DocumentProcessingStatus.COMPLETED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only successfully processed documents can be confirmed.",
        )

    # Always dispatch on the user's explicit destination choice, never on classification.
    now = datetime.now(timezone.utc)
    try:
        if payload.destination == ImportDestination.INVENTORY:
            summary = _apply_receipt_items(db, household_id, doc, payload)
        else:
            summary = _apply_handwritten_list_items(db, household_id, payload)

        summary["destination"] = payload.destination.value
        summary["document_type"] = doc.document_type

        doc.is_applied = True
        doc.applied_at = now
        doc.applied_summary = summary
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError:
        db.rollback()
        raise

    db.refresh(doc)
    return DocumentConfirmResponse(document=_to_response(doc), summary=summary)


def _apply_receipt_items(
    db: Session,
    household_id: uuid.UUID,
    doc: DocumentImport,
    payload: DocumentConfirmRequest,
) -> dict:
    created_items: list[str] = []
    updated_items: list[str] = []
    skipped_items: list[str] = []
    prices_recorded = 0

    for entry in payload.receipt_items:
        if entry.action == ReceiptConfirmAction.SKIP:
            skipped_items.append(entry.name)
            continue

        target_item_id: uuid.UUID | None = None

        if entry.action == ReceiptConfirmAction.INCREASE:
            if entry.existing_inventory_item_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"existing_inventory_item_id is required to increase '{entry.name}'.",
                )
            existing = db.scalar(
                select(InventoryItem)
                .where(
                    InventoryItem.id == entry.existing_inventory_item_id,
                    InventoryItem.household_id == household_id,
                )
                .with_for_update()
            )
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Inventory item for '{entry.name}' not found in this household.",
                )
            if existing.unit != entry.unit.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Unit mismatch for '{existing.name}': inventory uses '{existing.unit}' "
                        f"but receipt specifies '{entry.unit.value}'. Automatic conversion is disabled."
                    ),
                )
            db.execute(
                update(InventoryItem)
                .where(InventoryItem.id == existing.id, InventoryItem.household_id == household_id)
                .values(quantity=InventoryItem.quantity + entry.quantity, updated_at=func.now())
            )
            target_item_id = existing.id
            updated_items.append(existing.name)
        else:
            new_item = InventoryItem(
                household_id=household_id,
                name=entry.name,
                category=entry.category.value,
                quantity=entry.quantity,
                unit=entry.unit.value,
                minimum_stock=entry.minimum_stock,
            )
            db.add(new_item)
            db.flush()
            target_item_id = new_item.id
            created_items.append(new_item.name)

        if entry.unit_price is not None or entry.line_total is not None:
            if doc.document_type == DocumentType.RECEIPT.value:
                db.add(
                    ReceiptPrice(
                        household_id=household_id,
                        document_import_id=doc.id,
                        inventory_item_id=target_item_id,
                        item_name=entry.name,
                        store_name=payload.store_name,
                        purchase_date=payload.purchase_date,
                        quantity=entry.quantity,
                        unit=entry.unit.value,
                        unit_price=entry.unit_price,
                        line_total=entry.line_total,
                    )
                )
                prices_recorded += 1

    return {
        "workflow": "RECEIPT",
        "created": created_items,
        "updated": updated_items,
        "skipped": skipped_items,
        "prices_recorded": prices_recorded,
    }


def _apply_handwritten_list_items(
    db: Session,
    household_id: uuid.UUID,
    payload: DocumentConfirmRequest,
) -> dict:
    existing_pending_names = {
        name.lower()
        for name in db.scalars(
            select(ShoppingListItem.name).where(
                ShoppingListItem.household_id == household_id,
                ShoppingListItem.is_purchased.is_(False),
            )
        ).all()
    }

    added: list[str] = []
    skipped_duplicates: list[str] = []

    for entry in payload.shopping_items:
        key = entry.name.lower()
        if key in existing_pending_names:
            skipped_duplicates.append(entry.name)
            continue

        try:
            with db.begin_nested():
                db.add(
                    ShoppingListItem(
                        household_id=household_id,
                        name=entry.name,
                        category=entry.category.value,
                        quantity=entry.quantity,
                        unit=entry.unit.value,
                        is_purchased=False,
                        purchased_at=None,
                        notes=entry.notes,
                    )
                )
                db.flush()
            existing_pending_names.add(key)
            added.append(entry.name)
        except IntegrityError:
            skipped_duplicates.append(entry.name)

    return {
        "workflow": "HANDWRITTEN_LIST",
        "added": added,
        "skipped": skipped_duplicates,
    }


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document_import(
    household_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_household_membership(household_id, db, current_user)
    doc = _get_doc_or_404(db, household_id, document_id)
    stored_filename = doc.stored_filename

    db.delete(doc)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

    delete_document_file(household_id, stored_filename)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
