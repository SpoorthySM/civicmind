"""Request and response models."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.config import get_settings
from app.models import Role


def _check_password(value: str) -> str:
    min_len = get_settings().min_password_length
    if len(value) < min_len:
        raise ValueError(f"Password must be at least {min_len} characters")
    if value.isalpha() or value.isdigit():
        raise ValueError("Password must mix letters with digits or symbols")
    return value


class CitizenRegister(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(max_length=128)

    _pw = field_validator("password")(_check_password)


class UserCreate(BaseModel):
    """Used by a system admin to create officials and other admins."""

    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(max_length=128)
    role: Role
    department_code: str | None = None

    _pw = field_validator("password")(_check_password)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    full_name: str
    role: Role
    department_id: int | None
    is_active: bool
    created_at: datetime


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str


class AuditEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    occurred_at: datetime
    actor_user_id: int | None
    actor_role: str | None
    action: str
    entity_type: str | None
    entity_id: str | None
    outcome: str
    details: dict


class RoadStats(BaseModel):
    segments: int
    total_km: float
    under_moratorium: int
    moratorium_months: int
    as_of: date
