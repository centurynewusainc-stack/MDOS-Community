from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class UserUpdate(BaseModel):
    full_name: str | None = None
    position: str | None = None
    phone: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class UserResponse(BaseModel):
    id: UUID
    email: str
    full_name: str
    position: str | None = None
    phone: str | None = None
    avatar_url: str | None = None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}
