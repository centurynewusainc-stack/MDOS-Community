from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class AgentResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    description: str | None = None
    icon: str | None = None
    category: str
    capabilities: dict | None = None
    model: str
    is_active: bool
    is_builtin: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentCreate(BaseModel):
    name: str
    slug: str
    description: str | None = None
    system_prompt: str
    icon: str | None = None
    category: str = "general"
    model: str = "gpt-4o"
    temperature: float = 0.7
