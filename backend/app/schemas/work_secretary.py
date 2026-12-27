"""Read and command contracts for the evidence-based work secretary."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.continuity import MemoryPipelineStatus
from app.schemas.daily_action import DailyActionResponse, DailyBriefingResponse


class SecretarySignal(BaseModel):
    id: str
    kind: Literal["reply_needed", "waiting_other", "review_thread", "meeting", "conflict", "reminder", "completion_review", "evidence_review"]
    title: str
    detail: str
    occurred_at: datetime | None = None
    document_ids: list[UUID] = Field(default_factory=list)
    action_id: UUID | None = None
    can_complete: bool = False


class SecretaryWeeklyReview(BaseModel):
    since: date
    through: date
    completed: int = 0
    open: int = 0
    overdue: int = 0
    dismissed: int = 0
    completion_rate: float | None = None
    summary: str


class SecretaryOverview(BaseModel):
    generated_at: datetime
    timezone: str
    automation_status: Literal["running", "disabled", "local_model_required", "not_running"]
    refresh_seconds: int
    signals: list[SecretarySignal]
    weekly_review: SecretaryWeeklyReview
    scope_notes: list[str] = Field(default_factory=list)


ActionGroup = Literal[
    "top_priorities",
    "decisions",
    "commitments",
    "waiting_replies",
    "stalled_projects",
    "risks",
    "opportunities",
    "meeting_preparation",
    "information_changes",
]
PreparationStage = Literal[
    "indexing",
    "analysis",
    "review_required",
    "ready",
    "blocked",
    "failed",
]


class WorkSecretaryPreparationFailure(BaseModel):
    document_id: UUID
    document_title: str
    stage: Literal["indexing", "analysis"]
    error_code: str
    retryable: bool


class WorkSecretaryPreparationResponse(BaseModel):
    preparation_id: str
    stage: PreparationStage
    document_count: int
    index_scheduled_count: int = 0
    index_active_count: int = 0
    index_failed_count: int = 0
    analysis_scheduled_count: int = 0
    analysis_active_count: int = 0
    analysis_failed_count: int = 0
    analysis_ready_count: int = 0
    review_required_count: int = 0
    confirmed_memory_count: int = 0
    blockers: list[str] = Field(default_factory=list)
    failures: list[WorkSecretaryPreparationFailure] = Field(default_factory=list)


class WorkSecretaryActionResponse(DailyActionResponse):
    primary_group: ActionGroup
    secondary_tags: list[str] = []


class WorkSecretaryDashboard(BaseModel):
    dashboard_date: date
    source_health: MemoryPipelineStatus
    briefing: DailyBriefingResponse | None = None
    actions: list[WorkSecretaryActionResponse]
    groups: dict[str, list[WorkSecretaryActionResponse]]
    blocking_reason: str | None = None
    recovery_action: str | None = None
    generation_id: UUID | None = None
    generation_fingerprint: str | None = None
    generated_at: datetime | None = None
    is_fresh: bool = False


class WorkSecretaryGenerationResponse(BaseModel):
    generation_id: UUID
    fingerprint: str
    reused: bool
    dashboard: WorkSecretaryDashboard


class TaskDraftRequest(BaseModel):
    project_id: UUID
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    assignee_user_id: UUID | None = None
    due_date: date | None = None
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    selected_evidence_ids: list[UUID] = Field(min_length=1)


class TaskDraftResponse(BaseModel):
    id: UUID
    action_id: UUID
    project_id: UUID
    title: str
    description: str | None = None
    assignee_user_id: UUID | None = None
    due_date: date | None = None
    status: str
    priority: str
    linked_docs: list[str]
    selected_evidence_ids: list[UUID]
