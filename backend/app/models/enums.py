from enum import Enum


class HouseholdRole(str, Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class InvitationStatus(str, Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class ItemCategory(str, Enum):
    GRAINS = "Grains"
    DAIRY = "Dairy"
    PRODUCE = "Produce"
    SPICES = "Spices"
    OILS = "Oils"
    SNACKS = "Snacks"
    BEVERAGES = "Beverages"
    OTHER = "Other"


class ItemUnit(str, Enum):
    PCS = "pcs"
    PACKETS = "packets"
    G = "g"
    KG = "kg"
    ML = "ml"
    L = "L"


class NotificationType(str, Enum):
    EXPIRY = "EXPIRY"
    LOW_STOCK = "LOW_STOCK"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    PREDICTED_DEPLETION = "PREDICTED_DEPLETION"


class DocumentType(str, Enum):
    RECEIPT = "RECEIPT"
    HANDWRITTEN_LIST = "HANDWRITTEN_LIST"
    UNKNOWN = "UNKNOWN"


class DocumentProcessingStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class PredictionConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class ConsumptionTrend(str, Enum):
    INCREASING = "INCREASING"
    DECREASING = "DECREASING"
    STABLE = "STABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class SuggestionStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    EDITED = "EDITED"
    REJECTED = "REJECTED"
    IGNORED = "IGNORED"


class SuggestionRejectReason(str, Enum):
    TOO_HIGH = "TOO_HIGH"
    TOO_LOW = "TOO_LOW"
    NOT_CONSUMED = "NOT_CONSUMED"
    SPOILED_DISCARDED = "SPOILED_DISCARDED"
    TRANSFERRED = "TRANSFERRED"
    OTHER = "OTHER"


class StockAuditReason(str, Enum):
    CONSUMED = "CONSUMED"
    SPOILED_EXPIRED = "SPOILED_EXPIRED"
    TRANSFERRED = "TRANSFERRED"
    MEASUREMENT_CORRECTION = "MEASUREMENT_CORRECTION"
    UNKNOWN_OTHER = "UNKNOWN_OTHER"


class ConsumptionSource(str, Enum):
    MANUAL = "MANUAL"
    SUGGESTION = "SUGGESTION"
    QUICK_ADJUST = "QUICK_ADJUST"
    STOCK_AUDIT = "STOCK_AUDIT"


ALLOWED_ROLES: tuple[str, ...] = tuple(role.value for role in HouseholdRole)
ALLOWED_INVITATION_STATUSES: tuple[str, ...] = tuple(s.value for s in InvitationStatus)
ALLOWED_CATEGORIES: tuple[str, ...] = tuple(category.value for category in ItemCategory)
ALLOWED_UNITS: tuple[str, ...] = tuple(unit.value for unit in ItemUnit)
ALLOWED_NOTIFICATION_TYPES: tuple[str, ...] = tuple(t.value for t in NotificationType)
ALLOWED_DOCUMENT_TYPES: tuple[str, ...] = tuple(t.value for t in DocumentType)
ALLOWED_PROCESSING_STATUSES: tuple[str, ...] = tuple(s.value for s in DocumentProcessingStatus)
ALLOWED_PREDICTION_CONFIDENCES: tuple[str, ...] = tuple(c.value for c in PredictionConfidence)
ALLOWED_CONSUMPTION_TRENDS: tuple[str, ...] = tuple(t.value for t in ConsumptionTrend)
ALLOWED_SUGGESTION_STATUSES: tuple[str, ...] = tuple(s.value for s in SuggestionStatus)
ALLOWED_REJECT_REASONS: tuple[str, ...] = tuple(r.value for r in SuggestionRejectReason)
ALLOWED_AUDIT_REASONS: tuple[str, ...] = tuple(r.value for r in StockAuditReason)
ALLOWED_CONSUMPTION_SOURCES: tuple[str, ...] = tuple(s.value for s in ConsumptionSource)
