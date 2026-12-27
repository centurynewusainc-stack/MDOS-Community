"""Closed response contracts for current read-only reminder evidence."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReminderDueDateComponents(ClosedModel):
    calendar_identifier: str | None = None
    time_zone_identifier: str | None = None
    era: int | None = None
    year: int | None = None
    month: int | None = None
    day: int | None = None
    hour: int | None = None
    minute: int | None = None
    second: int | None = None
    nanosecond: int | None = None
    weekday: int | None = None
    weekday_ordinal: int | None = None
    quarter: int | None = None
    week_of_month: int | None = None
    week_of_year: int | None = None
    year_for_week_of_year: int | None = None
    is_leap_month: bool | None = None


class ReminderSummary(ClosedModel):
    id: UUID
    reminder_source_id: UUID
    account_id: UUID
    source_name: str
    provider: str
    title: str | None
    due_at: datetime | None
    completed_at: datetime | None
    priority: int | None
    is_completed: bool
    evidence_status: Literal["available"] = "available"
    document_id: UUID
    generation: int


class ReminderPage(ClosedModel):
    items: tuple[ReminderSummary, ...]
    next_cursor: str | None
    page_size: int = Field(ge=1, le=100)


class ReminderDetail(ReminderSummary):
    notes: str | None
    provider_created_at: datetime | None
    provider_updated_at: datetime | None
    due_date_components: ReminderDueDateComponents | None
    content_hash: str
    document_version: int
    index_generation: UUID | None


class ReminderAnalysisResponse(ClosedModel):
    status: str
    memory_ids: tuple[UUID, ...] = ()
    continuity_thread_id: UUID | None = None
    error_code: str | None = None
