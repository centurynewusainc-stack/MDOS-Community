"""Closed response contracts for Stage E read-only calendar evidence."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


EvidenceStatus = Literal["available", "evidence_unavailable"]
CancellationState = Literal["scheduled", "cancelled", "deleted"]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CalendarParticipant(ClosedModel):
    email: str | None
    name: str | None
    response_status: str | None


class CalendarRecurrence(ClosedModel):
    master_external_id: str | None
    original_start_time: datetime | None
    original_start_time_zone: str | None
    is_instance: bool


class CalendarEventSource(ClosedModel):
    account_id: UUID
    calendar_id: UUID
    calendar_name: str
    provider: str
    provider_collection_id: str | None
    provider_external_id: str
    provider_etag: str | None
    provider_updated_at: datetime | None
    web_url: str | None


class CalendarRelatedMemory(ClosedModel):
    id: UUID
    title: str
    memory_type: str
    status: str


class CalendarContinuityItem(ClosedModel):
    id: UUID
    thread_id: UUID
    thread_title: str
    thread_status: str


class CalendarPreMeetingCandidate(ClosedModel):
    document_id: UUID
    title: str | None = None
    evidence_status: EvidenceStatus = "evidence_unavailable"


class CalendarEventSummary(ClosedModel):
    id: UUID
    calendar_source_id: UUID | None
    account_id: UUID | None
    external_id: str | None
    title: str | None
    start_time: datetime | None
    end_time: datetime | None
    start_time_zone: str | None
    end_time_zone: str | None
    all_day: bool | None
    location: str | None
    status: str | None
    cancellation_state: CancellationState
    related_project: str | None
    evidence_status: EvidenceStatus
    web_url: str | None
    document_id: UUID | None


class CalendarEventPage(ClosedModel):
    items: tuple[CalendarEventSummary, ...]
    next_cursor: str | None
    page_size: int = Field(ge=1, le=100)


class CalendarEventDetail(CalendarEventSummary):
    description: str | None
    organizer: CalendarParticipant | None
    attendees: tuple[CalendarParticipant, ...]
    recurrence: CalendarRecurrence | None
    source: CalendarEventSource | None
    content_hash: str | None
    document_version: int | None
    index_generation: UUID | None
    related_memories: tuple[CalendarRelatedMemory, ...] = ()
    continuity_items: tuple[CalendarContinuityItem, ...] = ()
    pre_meeting_candidates: tuple[CalendarPreMeetingCandidate, ...] = ()
