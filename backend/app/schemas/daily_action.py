"""Typed request and evidence-first response contracts for Stage C."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.models.daily_action import DailyAction
from app.services.daily_action_evidence import ActionEvidenceState


FeedbackCategory = Literal[
    "not_relevant", "wrong_priority", "already_handled", "other"
]


class ActionGenerateRequest(BaseModel):
    top_n: int = Field(default=5, ge=3, le=5)


class ActionAcceptRequest(BaseModel):
    feedback: str | None = Field(default=None, max_length=2000)


class ActionPostponeRequest(BaseModel):
    until: datetime
    feedback: str | None = Field(default=None, max_length=2000)


class ActionDismissRequest(BaseModel):
    category: FeedbackCategory
    feedback: str | None = Field(default=None, max_length=2000)


class ActionCompleteRequest(BaseModel):
    result: str | None = Field(default=None, max_length=4000)


class ActionEditRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    deadline: datetime | None = None

    @model_validator(mode="after")
    def require_one_field(self):
        if not self.model_fields_set:
            raise ValueError("at least one editable field is required")
        return self


class ActionEvidenceResponse(BaseModel):
    memory_id: UUID
    memory_evidence_id: UUID
    document_id: UUID
    document_title: str
    source_quote: str
    document_version: int
    index_generation: UUID | None
    open_target: str


class DailyActionResponse(BaseModel):
    id: UUID
    action_type: str
    title: str
    description: str | None
    original_title: str | None
    original_description: str | None
    deadline: datetime | None
    original_deadline: datetime | None
    user_edited: bool
    status: str
    final_score: float
    score_explanation: dict | None
    uncertainty_reason: str | None
    feedback_category: str | None
    postponed_until: datetime | None
    action_date: date
    evidence: list[ActionEvidenceResponse]
    can_execute: bool
    invalidation_reason: str | None


class DailyBriefingResponse(BaseModel):
    id: UUID
    briefing_date: date
    summary: str | None
    stats: dict | None


class DailyActionListResponse(BaseModel):
    actions: list[DailyActionResponse]
    briefing: DailyBriefingResponse | None = None


def serialize_daily_action(
    action: DailyAction,
    evidence_state: ActionEvidenceState,
) -> DailyActionResponse:
    user_edited = bool(
        action.edited_at
        or action.user_title is not None
        or action.user_description is not None
        or action.user_deadline is not None
    )
    current = action.source_key is not None and evidence_state.current_complete
    if not current:
        invalidation_reason = (
            evidence_state.reason
            if action.source_key is None
            else "evidence_revoked_or_stale"
        ) or "legacy_unverifiable"
        return DailyActionResponse(
            id=action.id,
            action_type=action.action_type,
            title="证据已失效或无权访问",
            description=None,
            original_title=None,
            original_description=None,
            deadline=None,
            original_deadline=None,
            user_edited=user_edited,
            status=action.status or "pending",
            final_score=action.final_score,
            score_explanation=None,
            uncertainty_reason=None,
            feedback_category=action.feedback_category,
            postponed_until=action.postponed_until,
            action_date=action.action_date,
            evidence=[],
            can_execute=False,
            invalidation_reason=invalidation_reason,
        )

    evidence = [
        ActionEvidenceResponse(
            memory_id=item.memory_id,
            memory_evidence_id=item.memory_evidence_id,
            document_id=item.document_id,
            document_title=item.document_title,
            source_quote=item.source_quote,
            document_version=item.document_version,
            index_generation=item.index_generation,
            open_target=item.open_target,
        )
        for item in evidence_state.items
    ]
    return DailyActionResponse(
        id=action.id,
        action_type=action.action_type,
        title=action.user_title or action.title,
        description=(
            action.user_description
            if action.user_description is not None
            else action.description
        ),
        original_title=action.title,
        original_description=action.description,
        deadline=action.user_deadline or action.deadline,
        original_deadline=action.deadline,
        user_edited=user_edited,
        status=action.status or "pending",
        final_score=action.final_score,
        score_explanation=action.score_explanation,
        uncertainty_reason=action.uncertainty_reason,
        feedback_category=action.feedback_category,
        postponed_until=action.postponed_until,
        action_date=action.action_date,
        evidence=evidence,
        can_execute=(action.status or "pending") in {"pending", "accepted"},
        invalidation_reason=None,
    )
