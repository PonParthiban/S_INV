from enum import Enum


class HouseholdRole(str, Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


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


class DocumentType(str, Enum):
    RECEIPT = "RECEIPT"
    HANDWRITTEN_LIST = "HANDWRITTEN_LIST"
    UNKNOWN = "UNKNOWN"


class DocumentProcessingStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


ALLOWED_ROLES: tuple[str, ...] = tuple(role.value for role in HouseholdRole)
ALLOWED_CATEGORIES: tuple[str, ...] = tuple(category.value for category in ItemCategory)
ALLOWED_UNITS: tuple[str, ...] = tuple(unit.value for unit in ItemUnit)
ALLOWED_NOTIFICATION_TYPES: tuple[str, ...] = tuple(t.value for t in NotificationType)
ALLOWED_DOCUMENT_TYPES: tuple[str, ...] = tuple(t.value for t in DocumentType)
ALLOWED_PROCESSING_STATUSES: tuple[str, ...] = tuple(s.value for s in DocumentProcessingStatus)
