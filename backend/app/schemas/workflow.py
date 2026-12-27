from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import Literal


class WorkflowTaskDraft(BaseModel):
    title: str
    description: str | None = None
    priority: str = "P1"
    tags: list[str] = []


class WorkflowMeetingRequest(BaseModel):
    document_id: UUID
    project_id: UUID


class WorkflowTextToTasksRequest(BaseModel):
    """Turn a server-verified assistant message into executable project tasks."""
    project_id: UUID
    conversation_id: UUID
    message_id: UUID
    purpose: Literal["general", "daily_secretary"] = "general"

    model_config = {"extra": "forbid"}


class WorkflowConfirmRequest(BaseModel):
    candidate_ids: list[UUID]

    model_config = {"extra": "forbid"}


class WorkflowRunResponse(BaseModel):
    id: UUID
    organization_id: UUID
    document_id: UUID | None = None
    project_id: UUID | None = None
    triggered_by: UUID | None = None
    workflow_type: str
    status: str
    input_payload: dict | None = None
    result_summary: str | None = None
    result_tasks: list[dict] | None = None
    task_candidates: list[dict] | None = None
    publication_blocker: str | None = None
    stale_message: str | None = None
    created_at: datetime | None = None

    model_config = {"from_attributes": True}
