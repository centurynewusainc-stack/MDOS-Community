from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class OrganizationCreate(BaseModel):
    name: str
    slug: str
    description: str | None = None


class OrganizationUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    description: str | None = None
    logo_url: str | None = None
    plan: str
    max_users: int
    max_storage_mb: int
    ai_credits_monthly: int
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class MemberResponse(BaseModel):
    id: UUID
    user_id: UUID
    full_name: str | None = None
    email: str | None = None
    role: str
    department: str | None = None
    joined_at: datetime | None = None

    model_config = {"from_attributes": True}


class MemberCreate(BaseModel):
    email: str
    role: str = "member"
    department: str | None = None


class MemberUpdate(BaseModel):
    role: str | None = None
    department: str | None = None


class MemberInviteResponse(BaseModel):
    id: UUID
    user_id: UUID | None = None
    full_name: str | None = None
    email: str | None = None
    role: str
    department: str | None = None
    joined_at: datetime
    message: str
    invitation_token: str | None = None
    expires_at: datetime | None = None


class MemberMeResponse(BaseModel):
    organization_id: UUID
    user_id: UUID
    role: str
    department: str | None = None
    permissions: dict
