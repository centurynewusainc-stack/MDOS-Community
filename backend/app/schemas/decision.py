"""Strict request contracts for evidence-driven Stage D decisions."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


EvidenceStance = Literal["support", "against", "neutral"]
AssumptionKind = Literal["assumption", "unknown"]
AssumptionResolution = Literal["confirmed", "refuted", "retired"]


class StrictDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def strip_text_fields(cls, value):
        """Normalize text before length validation so whitespace cannot satisfy gates."""

        return value.strip() if isinstance(value, str) else value


class DecisionEvidenceAttachRequest(StrictDecisionRequest):
    """A client may identify evidence, but never supply provenance content."""

    memory_id: UUID
    memory_evidence_id: UUID
    stance: EvidenceStance
    note: str | None = Field(default=None, max_length=2000)
    expected_version: int = Field(ge=1)


class DecisionAssumptionCreateRequest(StrictDecisionRequest):
    kind: AssumptionKind
    content: str = Field(min_length=1, max_length=5000)
    review_due_at: datetime | None = None
    expected_version: int = Field(ge=1)


class DecisionAssumptionResolveRequest(StrictDecisionRequest):
    status: AssumptionResolution
    resolution_evidence_id: UUID | None = None
    expected_version: int = Field(ge=1)


class DecisionOptionTradeoff(BaseModel):
    model_config = ConfigDict(extra="forbid")

    option_id: UUID
    benefits: list[str] = Field(default_factory=list, max_length=20)
    costs: list[str] = Field(default_factory=list, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)
    reversibility_analysis: str = Field(max_length=2000)


class DecisionAnalysisPayload(BaseModel):
    """AI may analyze evidence and options, but cannot make the decision."""

    model_config = ConfigDict(extra="forbid")

    evidence_summary: str = Field(max_length=4000)
    option_tradeoffs: list[DecisionOptionTradeoff] = Field(max_length=20)
    counterargument: str = Field(max_length=2000)
    missing_information: list[str] = Field(max_length=20)
    citation_ids: list[UUID] = Field(min_length=1, max_length=50)


DecisionVisibility = Literal["private", "organization"]
RiskLevel = Literal["low", "medium", "high"]
Reversibility = Literal["reversible", "irreversible"]
RetrospectiveResult = Literal["better", "as_expected", "worse", "inconclusive"]


class DecisionCreateRequest(StrictDecisionRequest):
    title: str = Field(min_length=1, max_length=500)
    question: str = Field(min_length=1, max_length=2000)
    context: str | None = Field(default=None, max_length=5000)
    project_id: UUID | None = None
    related_persons: list[str] = Field(default_factory=list, max_length=50)
    related_goals: list[str] = Field(default_factory=list, max_length=50)
    deadline: datetime | None = None
    visibility: DecisionVisibility = "private"
    allowed_user_ids: list[UUID] = Field(default_factory=list, max_length=100)


class DecisionUpdateRequest(StrictDecisionRequest):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    context: str | None = Field(default=None, max_length=5000)
    deadline: datetime | None = None
    visibility: DecisionVisibility | None = None
    allowed_user_ids: list[UUID] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def require_change(self):
        if self.model_fields_set == {"expected_version"}:
            raise ValueError("at least one decision field is required")
        for field in ("title", "question", "visibility"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class DecisionOptionRequest(StrictDecisionRequest):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    pros: list[str] = Field(default_factory=list, max_length=20)
    cons: list[str] = Field(default_factory=list, max_length=20)
    cost_estimate: str | None = Field(default=None, max_length=1000)
    risk_level: RiskLevel | None = None
    reversibility: Reversibility | None = None
    expected_outcome: str | None = Field(default=None, max_length=2000)
    tradeoffs: list[str] = Field(default_factory=list, max_length=20)
    expected_version: int = Field(ge=1)


class DecisionFollowUpRequest(StrictDecisionRequest):
    title: str = Field(min_length=1, max_length=500)
    owner_id: UUID
    due_at: datetime | None = None


class DecisionDecideRequest(StrictDecisionRequest):
    expected_version: int = Field(ge=1)
    option_id: UUID
    decision: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(min_length=1, max_length=5000)
    expected_outcome: str = Field(min_length=1, max_length=3000)
    next_review_at: datetime
    acknowledge_no_opposition: bool = False
    follow_ups: list[DecisionFollowUpRequest] = Field(default_factory=list, max_length=20)
    no_action_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_one_follow_up_mode(self):
        has_reason = bool((self.no_action_reason or "").strip())
        if bool(self.follow_ups) == has_reason:
            raise ValueError("provide follow_ups or no_action_reason, but not both")
        return self


class DecisionAnalysisRequest(StrictDecisionRequest):
    expected_version: int = Field(ge=1)


class DecisionRetrospectiveRequest(StrictDecisionRequest):
    expected_version: int = Field(ge=1)
    actual_outcome: str = Field(min_length=1, max_length=5000)
    result: RetrospectiveResult
    assumptions_confirmed: list[UUID] = Field(default_factory=list, max_length=100)
    assumptions_refuted: list[UUID] = Field(default_factory=list, max_length=100)
    what_worked: str | None = Field(default=None, max_length=5000)
    what_failed: str | None = Field(default=None, max_length=5000)
    lessons_learned: str = Field(min_length=1, max_length=5000)
    applicable_situation: str | None = Field(default=None, max_length=3000)
    anti_pattern: str | None = Field(default=None, max_length=3000)
    next_review_at: datetime | None = None

    @model_validator(mode="after")
    def assumption_sets_do_not_overlap(self):
        if set(self.assumptions_confirmed) & set(self.assumptions_refuted):
            raise ValueError("an assumption cannot be confirmed and refuted")
        return self


class ExpectedVersionRequest(StrictDecisionRequest):
    expected_version: int = Field(ge=1)
