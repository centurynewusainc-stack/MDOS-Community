"""Strict, evidence-gated lifecycle for Stage C daily actions."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.daily_action import DailyAction, FEEDBACK_CATEGORIES
from app.services.daily_action_evidence import (
    ActionEvidenceState,
    load_action_evidence_states,
)
from app.services.daily_action_identity import (
    action_family_expression, action_family_key, lock_action_generation,
)


class DailyActionNotFound(LookupError):
    pass


class DailyActionEvidenceInvalid(RuntimeError):
    pass


class DailyActionTransitionInvalid(ValueError):
    pass


async def load_action_for_user(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    require_current_evidence: bool = True,
    for_update: bool = False,
) -> tuple[DailyAction, ActionEvidenceState]:
    if for_update:
        await lock_action_generation(db, organization_id, user_id)
    statement = select(DailyAction).where(
        DailyAction.id == action_id,
        DailyAction.organization_id == organization_id,
        DailyAction.user_id == user_id,
    )
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(statement)
    action = result.scalar_one_or_none()
    if action is None:
        raise DailyActionNotFound("daily action not found")

    if require_current_evidence and action_family_key(action):
        latest = (await db.execute(select(DailyAction).where(
            DailyAction.organization_id == organization_id,
            DailyAction.user_id == user_id,
            action_family_expression() == action_family_key(action),
        ).order_by(DailyAction.action_date.desc(), DailyAction.created_at.desc().nullslast(), DailyAction.id.desc())
            .limit(1))).scalar_one_or_none()
        if latest is not None and latest.id != action.id:
            raise DailyActionEvidenceInvalid("action_superseded: review the latest suggestion")

    states = await load_action_evidence_states(
        db,
        action_ids=[action.id],
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    state = states[action.id]
    if require_current_evidence and (
        action.source_key is None or not state.current_complete
    ):
        raise DailyActionEvidenceInvalid(state.reason or "evidence_invalid")
    return action, state


async def edit_action(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    title: str | None,
    description: str | None,
    deadline: datetime | None,
    update_fields: set[str] | None = None,
) -> DailyAction:
    action, _state = await load_action_for_user(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        for_update=True,
    )
    if action.status in {"dismissed", "completed"}:
        raise DailyActionTransitionInvalid("terminal action cannot be edited")
    fields = update_fields or {"title", "description", "deadline"}
    if "title" in fields:
        action.user_title = title
    if "description" in fields:
        action.user_description = description
    if "deadline" in fields:
        action.user_deadline = deadline
    action.edited_by = user_id
    action.edited_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(action)
    return action


async def accept_action(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    feedback: str | None,
) -> DailyAction:
    action = await _load_for_transition(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        allowed={"pending"},
        operation="accept",
    )
    action.status = "accepted"
    action.accepted_at = datetime.now(timezone.utc)
    action.user_feedback = feedback
    return await _commit(db, action)


async def postpone_action(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    until: datetime,
    feedback: str | None,
) -> DailyAction:
    now = datetime.now(timezone.utc)
    normalized = until if until.tzinfo else until.replace(tzinfo=timezone.utc)
    if normalized <= now:
        raise DailyActionTransitionInvalid("postpone time must be in the future")
    action = await _load_for_transition(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        allowed={"pending", "accepted"},
        operation="postpone",
    )
    action.status = "postponed"
    action.postponed_until = normalized
    action.user_feedback = feedback
    return await _commit(db, action)


async def dismiss_action(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    category: str,
    feedback: str | None,
) -> DailyAction:
    if category not in FEEDBACK_CATEGORIES:
        raise DailyActionTransitionInvalid("invalid dismissal category")
    action = await _load_for_transition(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        allowed={"pending", "accepted"},
        operation="dismiss",
    )
    action.status = "dismissed"
    action.feedback_category = category
    action.user_feedback = feedback
    return await _commit(db, action)


async def complete_action(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    result_text: str | None,
) -> DailyAction:
    action = await _load_for_transition(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        allowed={"pending", "accepted"},
        operation="complete",
    )
    action.status = "completed"
    action.completed_at = datetime.now(timezone.utc)
    action.user_feedback = result_text
    return await _commit(db, action)


async def _load_for_transition(
    db: AsyncSession,
    *,
    action_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    allowed: set[str],
    operation: str,
) -> DailyAction:
    action, _state = await load_action_for_user(
        db,
        action_id=action_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        for_update=True,
    )
    if action.status not in allowed:
        raise DailyActionTransitionInvalid(
            f"cannot {operation} action in {action.status} state"
        )
    return action


async def _commit(db: AsyncSession, action: DailyAction) -> DailyAction:
    await db.commit()
    await db.refresh(action)
    return action
