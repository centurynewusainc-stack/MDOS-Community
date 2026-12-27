"""Atomic, authenticated lifecycle commands for Stage D decisions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision import (
    REVERSIBILITY,
    RISK_LEVELS,
    Decision,
    DecisionAssumption,
    DecisionEvent,
    DecisionEvidence,
    DecisionFollowUp,
    DecisionOption,
)
from app.models.organization import OrganizationMember
from app.models.project import Project
from app.services.decision_access import (
    can_manage_decision,
    decision_access_condition,
)
from app.services.decision_evidence import (
    DecisionEvidenceState,
    load_decision_evidence_states,
)


class DecisionNotFound(LookupError):
    pass


class DecisionConflict(RuntimeError):
    pass


class DecisionMutationDenied(PermissionError):
    pass


class DecisionGateError(ValueError):
    def __init__(self, reasons: list[str]):
        super().__init__(";".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class FollowUpCommand:
    title: str
    owner_id: UUID
    due_at: datetime | None


@dataclass(frozen=True)
class DecisionDecideCommand:
    organization_id: UUID
    decision_id: UUID
    expected_version: int
    option_id: UUID
    decision_text: str
    rationale: str
    expected_outcome: str
    next_review_at: datetime | None
    acknowledge_no_opposition: bool
    follow_ups: tuple[FollowUpCommand, ...]
    no_action_reason: str | None


@dataclass(frozen=True)
class DecisionCreateCommand:
    organization_id: UUID
    title: str
    question: str
    context: str | None = None
    project_id: UUID | None = None
    related_persons: tuple[str, ...] = ()
    related_goals: tuple[str, ...] = ()
    deadline: datetime | None = None
    visibility: str = "private"
    allowed_user_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class DecisionOptionCommand:
    title: str
    description: str | None = None
    pros: tuple[str, ...] = ()
    cons: tuple[str, ...] = ()
    cost_estimate: str | None = None
    risk_level: str | None = None
    reversibility: str | None = None
    expected_outcome: str | None = None
    tradeoffs: tuple[str, ...] = ()


@dataclass(frozen=True)
class DecisionArchiveCommand:
    organization_id: UUID
    decision_id: UUID
    expected_version: int


@dataclass(frozen=True)
class FollowUpCompleteCommand:
    organization_id: UUID
    decision_id: UUID
    follow_up_id: UUID
    expected_version: int


def _role(membership: Any) -> Any:
    return getattr(membership, "role", membership)


def _validate_membership(
    *, organization_id: UUID, actor: Any, membership: Any
) -> None:
    if str(getattr(membership, "organization_id", "")) != str(organization_id):
        raise DecisionMutationDenied("组织成员身份不匹配")
    if str(getattr(membership, "user_id", "")) != str(getattr(actor, "id", "")):
        raise DecisionMutationDenied("当前用户与组织成员身份不匹配")


async def _lock_manageable_decision(
    db: AsyncSession,
    *,
    organization_id: UUID,
    decision_id: UUID,
    user_id: UUID,
    role: Any,
    expected_version: int,
) -> Decision:
    result = await db.execute(
        select(Decision)
        .where(
            decision_access_condition(
                organization_id,
                user_id,
                role,
                decision_id=decision_id,
            )
        )
        .with_for_update()
    )
    decision = result.scalar_one_or_none()
    if decision is None:
        raise DecisionNotFound("决策不存在")
    if not can_manage_decision(decision, user_id, role):
        raise DecisionNotFound("决策不存在")
    if decision.version != expected_version:
        raise DecisionConflict("决策已被更新，请刷新后重试")
    return decision

async def _load_options_for_update(
    db: AsyncSession, decision_id: UUID
) -> list[DecisionOption]:
    result = await db.execute(
        select(DecisionOption)
        .where(DecisionOption.decision_id == decision_id)
        .order_by(DecisionOption.created_at, DecisionOption.id)
        .with_for_update()
    )
    return list(result.scalars().all())


async def _load_assumptions_for_update(
    db: AsyncSession, decision_id: UUID
) -> list[DecisionAssumption]:
    result = await db.execute(
        select(DecisionAssumption)
        .where(DecisionAssumption.decision_id == decision_id)
        .order_by(DecisionAssumption.created_at, DecisionAssumption.id)
        .with_for_update()
    )
    return list(result.scalars().all())


async def _load_all_current_decision_evidence(
    db: AsyncSession,
    *,
    decision: Decision,
    actor: Any,
    membership: Any,
) -> tuple[DecisionEvidenceState, ...]:
    result = await db.execute(
        select(DecisionEvidence)
        .where(
            DecisionEvidence.decision_id == decision.id,
            DecisionEvidence.detached_at.is_(None),
        )
        .order_by(DecisionEvidence.created_at, DecisionEvidence.id)
        .with_for_update()
    )
    rows = tuple(result.scalars().all())
    return await load_decision_evidence_states(
        db,
        rows=rows,
        organization_id=decision.organization_id,
        user_id=actor.id,
        role=_role(membership),
    )


async def _validate_follow_up_owners(
    db: AsyncSession,
    *,
    organization_id: UUID,
    follow_ups: tuple[FollowUpCommand, ...],
) -> None:
    owner_ids = {item.owner_id for item in follow_ups}
    if not owner_ids:
        return
    result = await db.execute(
        select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id.in_(owner_ids),
        )
    )
    actual = set(result.scalars().all())
    if actual != owner_ids:
        raise DecisionGateError(["follow_up_owner_invalid"])


def _validate_decide_gate(
    command: DecisionDecideCommand,
    options: list[DecisionOption],
    evidence: list[DecisionEvidenceState] | tuple[DecisionEvidenceState, ...],
    assumptions: list[DecisionAssumption],
) -> None:
    del assumptions  # retained in the locked contract for future policy gates
    reasons: list[str] = []
    now = datetime.now(timezone.utc)
    if len(options) < 2:
        reasons.append("two_options_required")
    current = [state for state in evidence if state.current]
    if not current:
        reasons.append("verified_evidence_required")
    elif not any(state.row.evidence_type == "against" for state in current):
        if not command.acknowledge_no_opposition:
            reasons.append("opposition_ack_required")
    if not command.rationale.strip():
        reasons.append("rationale_required")
    if not command.decision_text.strip():
        reasons.append("decision_required")
    if not command.expected_outcome.strip():
        reasons.append("expected_outcome_required")
    if command.next_review_at is None:
        reasons.append("next_review_required")
    elif command.next_review_at <= now:
        reasons.append("next_review_must_be_future")
    if not command.follow_ups and not (command.no_action_reason or "").strip():
        reasons.append("follow_up_required")
    if command.follow_ups and (command.no_action_reason or "").strip():
        reasons.append("follow_up_mode_conflict")
    if any(not item.title.strip() for item in command.follow_ups):
        reasons.append("follow_up_title_required")
    if any(item.due_at is not None and item.due_at <= now for item in command.follow_ups):
        reasons.append("follow_up_due_must_be_future")
    if command.option_id not in {item.id for item in options}:
        reasons.append("selected_option_invalid")
    if reasons:
        raise DecisionGateError(reasons)


def append_decision_event(
    db: AsyncSession,
    *,
    decision: Decision,
    actor_id: UUID,
    event_type: str,
    payload: dict[str, Any],
) -> DecisionEvent:
    event = DecisionEvent(
        decision_id=decision.id,
        decision_version=decision.version,
        event_type=event_type,
        payload=payload,
        actor_id=actor_id,
    )
    db.add(event)
    return event


def _safe_decide_payload(
    command: DecisionDecideCommand,
    *,
    current_evidence_count: int,
) -> dict[str, Any]:
    return {
        "selected_option_id": str(command.option_id),
        "follow_up_count": len(command.follow_ups),
        "no_action_reason_recorded": bool((command.no_action_reason or "").strip()),
        "acknowledged_no_opposition": command.acknowledge_no_opposition,
        "current_evidence_count": current_evidence_count,
    }


async def decide(
    db: AsyncSession,
    *,
    command: DecisionDecideCommand,
    actor: Any,
    membership: Any,
) -> Decision:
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
    if decision.status != "open":
        raise DecisionConflict("只有待决定状态可以做出决定")
    options = await _load_options_for_update(db, decision.id)
    evidence = await _load_all_current_decision_evidence(
        db, decision=decision, actor=actor, membership=membership
    )
    assumptions = await _load_assumptions_for_update(db, decision.id)
    _validate_decide_gate(command, options, evidence, assumptions)
    await _validate_follow_up_owners(
        db,
        organization_id=decision.organization_id,
        follow_ups=command.follow_ups,
    )

    now = datetime.now(timezone.utc)
    selected: DecisionOption | None = None
    for option in options:
        option.is_selected = option.id == command.option_id
        option.selection_reason = command.rationale if option.is_selected else None
        if option.is_selected:
            selected = option
    if selected is None:  # defensive after locked validation
        raise DecisionGateError(["selected_option_invalid"])

    decision.status = "decided"
    decision.decision = command.decision_text.strip()
    decision.decision_maker = getattr(actor, "full_name", None)
    decision.selected_option_id = selected.id
    decision.decision_rationale = command.rationale.strip()
    decision.decided_by = actor.id
    decision.expected_outcome = command.expected_outcome.strip()
    decision.next_review_at = command.next_review_at
    decision.decided_at = now
    decision.version += 1

    for item in command.follow_ups:
        db.add(
            DecisionFollowUp(
                decision_id=decision.id,
                title=item.title.strip(),
                owner_id=item.owner_id,
                due_at=item.due_at,
                status="pending",
            )
        )
    append_decision_event(
        db,
        decision=decision,
        actor_id=actor.id,
        event_type="decided",
        payload=_safe_decide_payload(
            command,
            current_evidence_count=sum(state.current for state in evidence),
        ),
    )
    try:
        await db.flush()
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(decision)
    return decision


def _validate_option_command(command: DecisionOptionCommand) -> None:
    if command.risk_level is not None and command.risk_level not in RISK_LEVELS:
        raise ValueError("不支持的风险等级")
    if command.reversibility is not None and command.reversibility not in REVERSIBILITY:
        raise ValueError("不支持的可逆性")
    if not command.title.strip():
        raise ValueError("方案标题不能为空")


async def create_decision(
    db: AsyncSession,
    *,
    command: DecisionCreateCommand,
    actor: Any,
    membership: Any,
) -> Decision:
    _validate_membership(
        organization_id=command.organization_id, actor=actor, membership=membership
    )
    if command.visibility not in {"private", "organization"}:
        raise ValueError("不支持的可见范围")
    if not command.title.strip() or not command.question.strip():
        raise ValueError("决策标题和问题不能为空")
    if command.project_id is not None:
        project_result = await db.execute(
            select(Project.id).where(
                Project.id == command.project_id,
                Project.organization_id == command.organization_id,
            )
        )
        if project_result.scalar_one_or_none() is None:
            raise DecisionNotFound("项目不存在")
    decision = Decision(
        organization_id=command.organization_id,
        created_by=actor.id,
        title=command.title.strip(),
        question=command.question.strip(),
        context=command.context,
        project_id=command.project_id,
        related_persons=list(command.related_persons),
        related_goals=list(command.related_goals),
        deadline=command.deadline,
        status="open",
        visibility=command.visibility,
        allowed_user_ids=[str(value) for value in command.allowed_user_ids],
        version=1,
    )
    db.add(decision)
    try:
        await db.flush()
        append_decision_event(
            db,
            decision=decision,
            actor_id=actor.id,
            event_type="created",
            payload={"visibility": command.visibility},
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(decision)
    return decision


async def add_option(
    db: AsyncSession,
    *,
    decision: Decision,
    command: DecisionOptionCommand,
    actor: Any,
) -> DecisionOption:
    if decision.status != "open":
        raise DecisionConflict("只有待决定状态可以修改方案")
    _validate_option_command(command)
    option = DecisionOption(
        id=uuid4(),
        decision_id=decision.id,
        title=command.title.strip(),
        description=command.description,
        pros=list(command.pros),
        cons=list(command.cons),
        cost_estimate=command.cost_estimate,
        risk_level=command.risk_level,
        reversibility=command.reversibility,
        expected_outcome=command.expected_outcome,
        tradeoffs=list(command.tradeoffs),
        created_by=actor.id,
        is_selected=False,
    )
    db.add(option)
    decision.version += 1
    append_decision_event(
        db,
        decision=decision,
        actor_id=actor.id,
        event_type="option_added",
        payload={"option_id": str(option.id)},
    )
    await db.flush()
    return option


async def update_option(
    db: AsyncSession,
    *,
    decision: Decision,
    option_id: UUID,
    command: DecisionOptionCommand,
    actor: Any,
) -> DecisionOption:
    if decision.status != "open":
        raise DecisionConflict("只有待决定状态可以修改方案")
    _validate_option_command(command)
    result = await db.execute(
        select(DecisionOption)
        .where(
            DecisionOption.id == option_id,
            DecisionOption.decision_id == decision.id,
        )
        .with_for_update()
    )
    option = result.scalar_one_or_none()
    if option is None:
        raise DecisionNotFound("方案不存在")
    option.title = command.title.strip()
    option.description = command.description
    option.pros = list(command.pros)
    option.cons = list(command.cons)
    option.cost_estimate = command.cost_estimate
    option.risk_level = command.risk_level
    option.reversibility = command.reversibility
    option.expected_outcome = command.expected_outcome
    option.tradeoffs = list(command.tradeoffs)
    decision.version += 1
    append_decision_event(
        db,
        decision=decision,
        actor_id=actor.id,
        event_type="option_updated",
        payload={"option_id": str(option.id)},
    )
    await db.flush()
    return option


async def complete_follow_up(
    db: AsyncSession,
    *,
    command: FollowUpCompleteCommand,
    actor: Any,
    membership: Any,
) -> DecisionFollowUp:
    _validate_membership(
        organization_id=command.organization_id, actor=actor, membership=membership
    )
    decision = await _lock_manageable_decision(
        db,
        organization_id=command.organization_id,
        decision_id=command.decision_id,
        user_id=actor.id,
        role=_role(membership),
        expected_version=command.expected_version,
    )
    result = await db.execute(
        select(DecisionFollowUp)
        .where(
            DecisionFollowUp.id == command.follow_up_id,
            DecisionFollowUp.decision_id == decision.id,
        )
        .with_for_update()
    )
    follow_up = result.scalar_one_or_none()
    if follow_up is None:
        raise DecisionNotFound("跟进事项不存在")
    if follow_up.status != "pending":
        raise DecisionConflict("跟进事项已处理")
    follow_up.status = "completed"
    follow_up.completed_at = datetime.now(timezone.utc)
    decision.version += 1
    append_decision_event(
        db,
        decision=decision,
        actor_id=actor.id,
        event_type="follow_up_completed",
        payload={"follow_up_id": str(follow_up.id)},
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return follow_up


async def archive_decision(
    db: AsyncSession,
    *,
    command: DecisionArchiveCommand,
    actor: Any,
    membership: Any,
) -> Decision:
    _validate_membership(
        organization_id=command.organization_id, actor=actor, membership=membership
    )
    decision = await _lock_manageable_decision(
        db,
        organization_id=command.organization_id,
        decision_id=command.decision_id,
        user_id=actor.id,
        role=_role(membership),
        expected_version=command.expected_version,
    )
    if decision.status != "retrospected":
        raise DecisionConflict("只有已复盘决策可以归档")
    decision.status = "archived"
    decision.version += 1
    append_decision_event(
        db,
        decision=decision,
        actor_id=actor.id,
        event_type="archived",
        payload={},
    )
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(decision)
    return decision
