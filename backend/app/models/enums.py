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


ALLOWED_ROLES: tuple[str, ...] = tuple(role.value for role in HouseholdRole)
ALLOWED_CATEGORIES: tuple[str, ...] = tuple(category.value for category in ItemCategory)
ALLOWED_UNITS: tuple[str, ...] = tuple(unit.value for unit in ItemUnit)
