from datetime import datetime
import uuid

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import HouseholdRole


def _strip_name(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


class HouseholdCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    _strip = field_validator("name", mode="before")(_strip_name)


class HouseholdUpdateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    _strip = field_validator("name", mode="before")(_strip_name)


class HouseholdResponse(BaseModel):
    id: uuid.UUID
    name: str
    role: HouseholdRole
    created_at: datetime
    updated_at: datetime


class AddMemberRequest(BaseModel):
    email: EmailStr

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class UpdateMemberRoleRequest(BaseModel):
    role: HouseholdRole


class TransferOwnershipRequest(BaseModel):
    user_id: uuid.UUID


class HouseholdMemberResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: HouseholdRole
    created_at: datetime
