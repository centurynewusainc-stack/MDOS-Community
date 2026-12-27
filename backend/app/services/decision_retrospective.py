"""Append-only decision reviews, lesson candidates, and ACL-scoped metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision import (
    RETROSPECTIVE_RESULTS,
    Decision,
    DecisionAssumption,
    DecisionFollowUp,
    DecisionLessonCandidate,
    DecisionRetrospective,
)
from app.services.decision_access import decision_access_condition
from app.services.decision_lifecycle import (
    DecisionConflict,
    DecisionGateError,
    _lock_manageable_decision,
    _role,
    _validate_membership,
    append_decision_event,
)


@dataclass(frozen=True)
class RetrospectiveCommand:
    organization_id: UUID
    decision_id: UUID
    expected_version: int
    actual_outcome: str
    result: str
    assumptions_confirmed: tuple[UUID, ...]
    assumptions_refuted: tuple[UUID, ...]
    what_worked: str | None
    what_failed: str | None
    lessons_learned: str
    applicable_situation: str | None
    anti_pattern: str | None
    next_review_at: datetime | None


async def _apply_assumption_outcomes(
    db: AsyncSession,
    *,
    decision_id: UUID,
    confirmed_ids: tuple[UUID, ...],
    refuted_ids: tuple[UUID, ...],
    actor_id: UUID,
    now: datetime,
) -> None:
    confirmed = set(confirmed_ids)
    refuted = set(refuted_ids)
    if confirmed & refuted:
        raise DecisionGateError(["assumption_outcome_conflict"])
    requested = confirmed | refuted
    if not requested:
        return
    result = await db.execute(
        select(DecisionAssumption)
        .where(
            DecisionAssumption.decision_id == decision_id,
            DecisionAssumption.id.in_(requested),
        )
        .with_for_update()
    )
    rows = list(result.scalars().all())
    if {row.id for row in rows} != requested:
        raise DecisionGateError(["assumption_not_found"])
    for row in rows:
        row.status = "confirmed" if row.id in confirmed else "refuted"
        row.resolved_by = actor_id
        row.resolved_at = now


def _validate_review(command: RetrospectiveCommand) -> None:
    reasons: list[str] = []
    if command.result not in RETROSPECTIVE_RESULTS:
        reasons.append("retrospective_result_invalid")
    if not command.actual_outcome.strip():
        reasons.append("actual_outcome_required")
    if not command.lessons_learned.strip():
        reasons.append("lessons_required")
    if set(command.assumptions_confirmed) & set(command.assumptions_refuted):
        reasons.append("assumption_outcome_conflict")
    if command.next_review_at is not None and command.next_review_at <= datetime.now(
        timezone.utc
    ):
        reasons.append("next_review_must_be_future")
    if reasons:
        raise DecisionGateError(reasons)


async def record_retrospective(
    db: AsyncSession,
    *,
    command: RetrospectiveCommand,
    actor: Any,
    membership: Any,
) -> DecisionRetrospective:
    _validate_membership(
        organization_id=command.organization_id,
        actor=actor,
        membership=membership,
    )
    decision = await _lock_manageable_decision(
        db,
        organization_id=command.organization_id,
        decision_id=command.decision_id,
        user_id=actor.id,
        role=_role(membership),
        expected_version=command.expected_version,
    )
    if decision.status not in {"decided", "retrospected"}:
        raise DecisionConflict("当前决策状态不可复盘")
    _validate_review(command)
    now = datetime.now(timezone.utc)
    await _apply_assumption_outcomes(
        db,
        decision_id=decision.id,
        confirmed_ids=command.assumptions_confirmed,
        refuted_ids=command.assumptions_refuted,
        actor_id=actor.id,
        now=now,
    )

    review = DecisionRetrospective(
        id=uuid4(),
        decision_id=decision.id,
        expected_outcome=decision.expected_outcome,
        actual_outcome=command.actual_outcome.strip(),
        result=command.result,
        assumptions_confirmed=[str(value) for value in command.assumptions_confirmed],
        assumptions_refuted=[str(value) for value in command.assumptions_refuted],
        what_worked=(command.what_worked or "").strip() or None,
        what_failed=(command.what_failed or "").strip() or None,
        lessons_learned=command.lessons_learned.strip(),
        next_review_at=command.next_review_at,
        created_by=actor.id,
        created_at=now,
    )
    candidate = DecisionLessonCandidate(
        id=uuid4(),
        decision_id=decision.id,
        retrospective_id=review.id,
        lesson=command.lessons_learned.strip(),
        applicable_situation=(command.applicable_situation or "").strip() or None,
        anti_pattern=(command.anti_pattern or "").strip() or None,
        created_at=now,
    )
    db.add(review)
    # The models intentionally do not expose a mutable ORM relationship between
    # append-only reviews and lesson candidates. Flush the parent explicitly so
    # PostgreSQL can enforce the child foreign key deterministically.
    try:
        await db.flush()
        db.add(candidate)

        decision.status = "retrospected"
        decision.next_review_at = command.next_review_at
        decision.retrospect_date = now
        decision.retrospect_result = command.result
        decision.actual_outcome = review.actual_outcome
        decision.lessons_learned = review.lessons_learned
        decision.version += 1
        append_decision_event(
            db,
            decision=decision,
            actor_id=actor.id,
            event_type="retrospected",
            payload={
                "retrospective_id": str(review.id),
                "result": command.result,
                "assumptions_confirmed_count": len(command.assumptions_confirmed),
                "assumptions_refuted_count": len(command.assumptions_refuted),
                "next_review_scheduled": command.next_review_at is not None,
            },
        )
        await db.flush()
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return review


def serialize_lesson_candidate(candidate: Any) -> dict[str, Any]:
    return {
        "id": candidate.id,
        "artifact_type": "decision_lesson_candidate",
        "is_memory": False,
        "decision_id": candidate.decision_id,
        "retrospective_id": candidate.retrospective_id,
        "lesson": candidate.lesson,
        "applicable_situation": candidate.applicable_situation,
        "anti_pattern": candidate.anti_pattern,
        "created_at": candidate.created_at,
    }


async def decision_stats(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    days: int,
    now: datetime,
) -> dict[str, Any]:
    if days < 1 or days > 365:
        raise ValueError("统计周期必须在 1 到 365 天之间")
    since = now - timedelta(days=days)
    access = decision_access_condition(organization_id, user_id, role)
    aggregate = (
        await db.execute(
            select(
                func.count(Decision.id),
                func.count(Decision.id).filter(Decision.status == "open"),
                func.count(Decision.id).filter(Decision.status == "decided"),
                func.count(Decision.id).filter(Decision.status == "retrospected"),
                func.count(Decision.id).filter(Decision.status == "archived"),
                func.count(Decision.id).filter(
                    Decision.status.in_(("decided", "retrospected")),
                    Decision.next_review_at.is_not(None),
                    Decision.next_review_at <= now,
                ),
            ).where(access, Decision.created_at >= since)
        )
    ).one()
    review_rows = (
        await db.execute(
            select(DecisionRetrospective.result, func.count(DecisionRetrospective.id))
            .join(Decision, Decision.id == DecisionRetrospective.decision_id)
            .where(
                decision_access_condition(organization_id, user_id, role),
                DecisionRetrospective.created_at >= since,
            )
            .group_by(DecisionRetrospective.result)
        )
    ).all()
    overdue_follow_ups = (
        await db.execute(
            select(func.count(DecisionFollowUp.id))
            .join(Decision, Decision.id == DecisionFollowUp.decision_id)
            .where(
                decision_access_condition(organization_id, user_id, role),
                DecisionFollowUp.status == "pending",
                DecisionFollowUp.due_at.is_not(None),
                DecisionFollowUp.due_at <= now,
            )
        )
    ).scalar_one()
    visible_total, open_count, decided, retrospected, archived, reviews_due = (
        aggregate
    )
    return {
        "period_days": days,
        "visible_total": visible_total or 0,
        "by_status": {
            "open": open_count or 0,
            "decided": decided or 0,
            "retrospected": retrospected or 0,
            "archived": archived or 0,
        },
        "reviews_due": reviews_due or 0,
        "overdue_follow_ups": overdue_follow_ups or 0,
        "review_results": {result: count for result, count in review_rows},
    }
