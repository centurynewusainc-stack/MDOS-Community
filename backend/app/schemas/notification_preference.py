from pydantic import BaseModel
from uuid import UUID
from datetime import datetime


class NotificationPreferenceResponse(BaseModel):
    user_id: UUID
    notifications_email: bool = True
    notifications_ai: bool = True
    notifications_comments: bool = True
    notifications_tasks: bool = True
    notifications_updates: bool = False

    model_config = {"from_attributes": True}


class NotificationPreferenceUpdate(BaseModel):
    notifications_email: bool | None = None
    notifications_ai: bool | None = None
    notifications_comments: bool | None = None
    notifications_tasks: bool | None = None
    notifications_updates: bool | None = None
