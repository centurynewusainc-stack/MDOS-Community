"""ACL-scoped, read-only decision queries for the Stage D API."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision import (
    Decision,
    DecisionAnalysis,
    DecisionAssumption,
    DecisionEvent,
    DecisionEvidence,
    DecisionFollowUp,
    DecisionLessonCandidate,
    DecisionOption,
    DecisionRetrospective,
)
from app.services.decision_access import can_manage_decision, decision_access_condition
from app.services.decision_evidence import load_decision_evidence_states
from app.services.decision_reassessment import decision_reassessment


DETAIL_CHILD_LIMIT = 200
DETAIL_ANALYSIS_LIMIT = 20
DETAIL_REVIEW_LIMIT = 100
LIST_REASSESSMENT_BATCH_SIZE = 100


@dataclass(frozen=True)
class DecisionListEntry:
    decision: Decision
    reassessment_reasons: tuple[str, ...]


async def load_accessible_decision(
    db: AsyncSession,
    *,
    organization_id: UUID,
    decision_id: UUID,
    user_id: UUID,
    role: Any,
) -> Decision | None:
    result = await db.execute(
        select(Decision).where(
            decision_access_condition(
                organization_id, user_id, role, decision_id=decision_id
            )
        )
    )
    return result.scalar_one_or_none()


async def list_decisions(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    status: str | None = None,
    project_id: UUID | None = None,
    needs_reassessment: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[DecisionListEntry]:
    conditions = [decision_access_condition(organization_id, user_id, role)]
    if status is not None:
        conditions.append(Decision.status == status)
    if project_id is not None:
        conditions.append(Decision.project_id == project_id)
    statement = select(Decision).where(*conditions).order_by(
        Decision.updated_at.desc(), Decision.created_at.desc(), Decision.id.desc()
    )
    if needs_reassessment is None:
        result = await db.execute(statement.limit(limit).offset(offset))
        decisions = list(result.scalars().all())
        return await _decision_list_entries(
            db,
            decisions=decisions,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )

    matches: list[DecisionListEntry] = []
    required = offset + limit
    stream = await db.stream_scalars(
        statement.execution_options(yield_per=LIST_REASSESSMENT_BATCH_SIZE)
    )
    try:
        async for partition in stream.partitions(LIST_REASSESSMENT_BATCH_SIZE):
            decisions = list(partition)
            entries = await _decision_list_entries(
                db,
                decisions=decisions,
                organization_id=organization_id,
                user_id=user_id,
                role=role,
            )
            matches.extend(
                item
                for item in entries
                if bool(item.reassessment_reasons) is needs_reassessment
            )
            if len(matches) >= required:
                break
    finally:
        await stream.close()
    return matches[offset:required]


async def _decision_list_entries(
    db: AsyncSession,
    *,
    decisions: list[Decision],
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> list[DecisionListEntry]:
    if not decisions:
        return []

    decision_ids = [item.id for item in decisions]
    evidence_result = await db.execute(
        select(DecisionEvidence).where(DecisionEvidence.decision_id.in_(decision_ids))
    )
    evidence_rows = list(evidence_result.scalars().all())
    evidence_states = await load_decision_evidence_states(
        db,
        rows=evidence_rows,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    assumption_result = await db.execute(
        select(DecisionAssumption).where(DecisionAssumption.decision_id.in_(decision_ids))
    )
    follow_up_result = await db.execute(
        select(DecisionFollowUp).where(DecisionFollowUp.decision_id.in_(decision_ids))
    )
    evidence_by_decision: dict[UUID, list] = defaultdict(list)
    assumptions_by_decision: dict[UUID, list] = defaultdict(list)
    follow_ups_by_decision: dict[UUID, list] = defaultdict(list)
    for state in evidence_states:
        evidence_by_decision[state.row.decision_id].append(state)
    for item in assumption_result.scalars().all():
        assumptions_by_decision[item.decision_id].append(item)
    for item in follow_up_result.scalars().all():
        follow_ups_by_decision[item.decision_id].append(item)

    now = datetime.now(timezone.utc)
    entries = [
        DecisionListEntry(
            decision=item,
            reassessment_reasons=tuple(
                decision_reassessment(
                    evidence_states=evidence_by_decision[item.id],
                    assumptions=assumptions_by_decision[item.id],
                    follow_ups=follow_ups_by_decision[item.id],
                    next_review_at=item.next_review_at,
                    now=now,
                )
            ),
        )
        for item in decisions
    ]
    return entries


async def get_decision_detail(
    db: AsyncSession,
    *,
    organization_id: UUID,
    decision_id: UUID,
    user_id: UUID,
    role: Any,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    decision = await load_accessible_decision(
        db,
        organization_id=organization_id,
        decision_id=decision_id,
        user_id=user_id,
        role=role,
    )
    if decision is None:
        return None

    async def rows(model, *order_by, limit: int | None = None):
        statement = select(model).where(model.decision_id == decision.id)
        if order_by:
            statement = statement.order_by(*order_by)
        if limit is not None:
            statement = statement.limit(limit)
        result = await db.execute(statement)
        return list(result.scalars().all())

    evidence_rows = await rows(
        DecisionEvidence, DecisionEvidence.created_at, DecisionEvidence.id
    )
    evidence_states = await load_decision_evidence_states(
        db,
        rows=evidence_rows,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    options = await rows(DecisionOption, DecisionOption.created_at, DecisionOption.id)
    assumptions = await rows(
        DecisionAssumption, DecisionAssumption.created_at, DecisionAssumption.id
    )
    follow_ups = await rows(
        DecisionFollowUp, DecisionFollowUp.created_at, DecisionFollowUp.id
    )
    retrospectives = await rows(
        DecisionRetrospective,
        DecisionRetrospective.created_at.desc(),
        DecisionRetrospective.id.desc(),
        limit=DETAIL_REVIEW_LIMIT,
    )
    retrospectives.reverse()
    retrospective_ids = [item.id for item in retrospectives]
    lesson_statement = (
        select(DecisionLessonCandidate)
        .where(
            DecisionLessonCandidate.decision_id == decision.id,
            DecisionLessonCandidate.retrospective_id.in_(retrospective_ids),
        )
        .order_by(
            DecisionLessonCandidate.created_at,
            DecisionLessonCandidate.id,
        )
    )
    lesson_result = await db.execute(lesson_statement)
    lesson_candidates = list(lesson_result.scalars().all())
    count_result = await db.execute(
        select(
            select(func.count(DecisionRetrospective.id))
            .where(DecisionRetrospective.decision_id == decision.id)
            .scalar_subquery(),
            select(func.count(DecisionLessonCandidate.id))
            .where(DecisionLessonCandidate.decision_id == decision.id)
            .scalar_subquery(),
        )
    )
    retrospective_total, lesson_candidate_total = count_result.one()
    analyses = await rows(
        DecisionAnalysis,
        DecisionAnalysis.created_at.desc(),
        DecisionAnalysis.id.desc(),
        limit=DETAIL_ANALYSIS_LIMIT,
    )
    events = await rows(
        DecisionEvent,
        DecisionEvent.created_at.desc(),
        DecisionEvent.id.desc(),
        limit=DETAIL_CHILD_LIMIT,
    )
    events.reverse()
    reasons = decision_reassessment(
        evidence_states=evidence_states,
        assumptions=assumptions,
        follow_ups=follow_ups,
        next_review_at=decision.next_review_at,
        now=now or datetime.now(timezone.utc),
    )
    return {
        "decision": decision,
        "can_manage": can_manage_decision(decision, user_id, role),
        "evidence_states": evidence_states,
        "options": options,
        "assumptions": assumptions,
        "follow_ups": follow_ups,
        "retrospectives": retrospectives,
        "lesson_candidates": lesson_candidates,
        "analyses": analyses,
        "events": events,
        "reassessment_reasons": reasons,
        "history_counts": {
            "retrospectives": retrospective_total,
            "lesson_candidates": lesson_candidate_total,
            "retrospectives_truncated": retrospective_total > len(retrospectives),
            "lesson_candidates_truncated": lesson_candidate_total
            > len(lesson_candidates),
        },
        "history_limits": {
            "timeline": DETAIL_CHILD_LIMIT,
            "analyses": DETAIL_ANALYSIS_LIMIT,
            "retrospectives": DETAIL_REVIEW_LIMIT,
        },
    }
