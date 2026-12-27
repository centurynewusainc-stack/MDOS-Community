from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class PlanResponse(BaseModel):
    id: UUID
    code: str
    name: str
    user_limit: int
    document_limit: int
    ai_call_limit_monthly: int
    storage_limit_mb: int
    price_monthly: int
    is_active: bool

    model_config = {"from_attributes": True}


class SubscriptionResponse(BaseModel):
    id: UUID
    organization_id: UUID
    plan_id: UUID
    status: str
    started_at: datetime | None = None
    ends_at: datetime | None = None

    model_config = {"from_attributes": True}
