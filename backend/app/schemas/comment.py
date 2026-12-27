from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class CommentCreate(BaseModel):
    content: str
    parent_id: UUID | None = None
    mentions: list[str] = []


class CommentResponse(BaseModel):
    id: UUID
    document_id: UUID
    user_id: UUID | None = None
    parent_id: UUID | None = None
    content: str
    mentions: list[str] = []
    created_at: datetime
    updated_at: datetime
    user_name: str | None = None
    user_email: str | None = None
    replies: list["CommentResponse"] = []

    model_config = {"from_attributes": True}


CommentResponse.model_rebuild()
