from pydantic import BaseModel, Field
from uuid import UUID
from datetime import datetime, date
from typing import Any


class ProjectTaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    status: str = "todo"
    priority: str = "P2"
    assignee_user_id: UUID | None = None
    reviewers: list[str] | None = None
    due_label: str | None = None
    start_date: date | None = None
    due_date: date | None = None
    tags: list[str] | None = None
    progress: int = 0
    linked_docs: list[str] | None = None


class ProjectTaskUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    status: str | None = None
    priority: str | None = None
    assignee_user_id: UUID | None = None
    reviewers: list[str] | None = None
    due_label: str | None = None
    start_date: date | None = None
    due_date: date | None = None
    tags: list[str] | None = None
    progress: int | None = None
    linked_docs: list[str] | None = None


class ProjectTaskReorder(BaseModel):
    task_ids: list[str]


class ProjectTaskResponse(BaseModel):
    id: UUID
    project_id: UUID
    title: str
    description: str | None = None
    status: str
    priority: str
    assignee_user_id: UUID | None = None
    assignee_name: str | None = None
    assignee_email: str | None = None
    reviewers: list[str] | None = None
    reviewer_names: list[str] = []
    due_label: str | None = None
    start_date: date | None = None
    due_date: date | None = None
    tags: list[str] | None = None
    progress: int
    order_index: int = 0
    comments: int
    unread_comments: int = 0
    attachments: int
    subtasks: dict | None = None
    linked_docs: list[str] | None = None
    provenance: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}
class ProjectCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=255)
    quarter: str | None = None
    health: str = "on_track"
    budget: str | None = None


class ProjectUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    quarter: str | None = None
    health: str | None = None
    budget: str | None = None
    progress: int | None = None
    members: list[str] | None = None


class ProjectResponse(BaseModel):
    id: UUID
    organization_id: UUID
    owner_user_id: UUID | None = None
    owner_name: str | None = None
    code: str
    name: str
    quarter: str | None = None
    progress: int
    health: str
    budget: str | None = None
    members: list[str] | None = None
    member_names: dict[str, str] = {}
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class TaskCommentResponse(BaseModel):
    id: UUID
    task_id: UUID
    user_id: UUID | None = None
    author_name: str | None = None
    content: str
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


class TaskCommentCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000)
