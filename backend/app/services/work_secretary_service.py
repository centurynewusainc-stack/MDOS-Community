"""Aggregate existing Stage B/C evidence into one work-secretary read model."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.daily_action import WorkSecretaryGeneration

from app.schemas.daily_action import DailyBriefingResponse, serialize_daily_action
from app.schemas.work_secretary import (
    ActionGroup,
    WorkSecretaryActionResponse,
    WorkSecretaryDashboard,
    WorkSecretaryGenerationResponse,
)
from app.services.daily_action_candidates import load_daily_action_candidates
from app.services.daily_action_evidence import load_action_evidence_states
from app.services.daily_action_identity import action_family_key
from app.services.daily_action_service import (
    _snapshot_matches,
    generate_daily_actions,
    get_daily_briefing,
    get_today_actions,
)
from app.services.memory_pipeline_status import load_memory_pipeline_status


ACTION_GROUPS: tuple[ActionGroup, ...] = (
    "top_priorities",
    "decisions",
    "commitments",
    "waiting_replies",
    "stalled_projects",
    "risks",
    "opportunities",
    "meeting_preparation",
    "information_changes",
)

_GROUP_BY_ACTION_TYPE: dict[str, ActionGroup] = {
    "decision": "decisions",
    "deadline": "commitments",
    "waiting_reply": "waiting_replies",
    "stale_project": "stalled_projects",
    "risk": "risks",
    "opportunity": "opportunities",
}


def canonical_generation_fingerprint(
    *,
    organization_id: UUID,
    user_id: UUID,
    target_date: date,
    candidates,
) -> str:
    """Hash evidence identity and context, never model wording or array order."""

    candidate_rows = []
    for candidate in candidates:
        evidence = sorted(
            (
                str(item.evidence_id),
                str(item.document_id),
                int(item.document_version),
                str(item.index_generation) if item.index_generation else None,
            )
            for item in candidate.evidence
        )
        candidate_rows.append(
            {
                "source_key": candidate.source_key,
                "memory_ids": sorted(str(value) for value in candidate.memory_ids),
                "related_project": candidate.related_project,
                "related_goal": candidate.related_goal,
                "deadline": str(getattr(candidate, "deadline", None)),
                "title": getattr(candidate, "title", None),
                "description": getattr(candidate, "description", None),
                "evidence": evidence,
            }
        )
    payload = {
        "organization_id": str(organization_id),
        "user_id": str(user_id),
        "date": target_date.isoformat(),
        "candidates": sorted(candidate_rows, key=lambda value: value["source_key"]),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


async def _load_generation(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    target_date: date,
    fingerprint: str | None = None,
) -> WorkSecretaryGeneration | None:
    statement = select(WorkSecretaryGeneration).where(
        WorkSecretaryGeneration.organization_id == organization_id,
        WorkSecretaryGeneration.user_id == user_id,
        WorkSecretaryGeneration.dashboard_date == target_date,
    )
    if fingerprint is not None:
        statement = statement.where(WorkSecretaryGeneration.fingerprint == fingerprint)
    statement = statement.order_by(WorkSecretaryGeneration.created_at.desc()).limit(1)
    return (await db.execute(statement)).scalar_one_or_none()


def _category_for_action(action) -> ActionGroup:
    text = f"{action.title} {action.description or ''}".casefold()
    if any(token in text for token in ("会议", "会前", "meeting")):
        return "meeting_preparation"
    return _GROUP_BY_ACTION_TYPE.get(action.action_type, "information_changes")


def _group_actions(serialized_actions) -> tuple[list[WorkSecretaryActionResponse], dict]:
    groups: dict[str, list[WorkSecretaryActionResponse]] = {
        group: [] for group in ACTION_GROUPS
    }
    grouped: list[WorkSecretaryActionResponse] = []
    for index, action in enumerate(serialized_actions):
        category = _category_for_action(action)
        primary: ActionGroup = "top_priorities" if index < 5 else category
        secondary = [] if primary == category else [category]
        item = WorkSecretaryActionResponse(
            **action.model_dump(),
            primary_group=primary,
            secondary_tags=secondary,
        )
        groups[primary].append(item)
        grouped.append(item)
    return grouped, groups


def _safe_briefing(briefing, serialized_actions) -> DailyBriefingResponse | None:
    if briefing is None:
        return None
    invalid = any(not action.can_execute for action in serialized_actions)
    returned_ids = {str(action.id) for action in serialized_actions if action.can_execute}
    missing = any(str(item) not in returned_ids for item in (briefing.top_actions or ()))
    stats = dict(briefing.stats or {})
    if invalid or missing:
        stats["invalidated_count"] = sum(
            not action.can_execute for action in serialized_actions
        ) + int(missing)
    return DailyBriefingResponse(
        id=briefing.id,
        briefing_date=briefing.briefing_date,
        summary=(
            "部分行动的证据已失效或无权访问，请重新生成。"
            if invalid or missing
            else briefing.summary
        ),
        stats=stats,
    )


async def build_work_secretary_dashboard(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    target_date: date,
) -> WorkSecretaryDashboard:
    """Read one ACL-bound dashboard without triggering generation or external I/O."""

    pipeline = await load_memory_pipeline_status(db, organization_id, user_id, role)
    actions = await get_today_actions(db, organization_id, user_id, target_date)
    briefing = await get_daily_briefing(
        db,
        org_id=organization_id,
        user_id=user_id,
        briefing_date=target_date,
    )
    states = await load_action_evidence_states(
        db,
        action_ids=[action.id for action in actions],
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    serialized = [serialize_daily_action(action, states[action.id]) for action in actions]
    grouped_actions, groups = _group_actions(serialized)
    evidence_valid_actions = [
        action for action in grouped_actions if action.invalidation_reason is None
    ]

    candidates = await load_daily_action_candidates(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        limit=200,
    )
    current_fingerprint = canonical_generation_fingerprint(
        organization_id=organization_id,
        user_id=user_id,
        target_date=target_date,
        candidates=candidates,
    )
    generation = await _load_generation(
        db,
        organization_id=organization_id,
        user_id=user_id,
        target_date=target_date,
        fingerprint=current_fingerprint,
    )
    if generation is None:
        generation = await _load_generation(
            db, organization_id=organization_id, user_id=user_id, target_date=target_date,
        )
    generation_matches = bool(
        generation and generation.fingerprint == current_fingerprint
    )
    if generation_matches:
        # Generation records cache facts, not chronology. A -> B -> A may reuse
        # the A cache, but only after the current action rows actually carry A.
        candidates_by_family = {candidate.source_key: candidate for candidate in candidates}
        for action in actions:
            candidate = candidates_by_family.get(action_family_key(action))
            if candidate is None or not await _snapshot_matches(db, action, candidate):
                generation_matches = False
                break

    if pipeline.confirmed_count == 0:
        blocking_reason, recovery_action = "no_confirmed_memory", "review_memories"
    elif not grouped_actions:
        blocking_reason, recovery_action = "not_generated", "generate_dashboard"
    elif not evidence_valid_actions:
        blocking_reason, recovery_action = "evidence_invalidated", "generate_dashboard"
    elif not generation_matches:
        blocking_reason, recovery_action = "evidence_changed", "generate_dashboard"
    else:
        blocking_reason, recovery_action = None, None
    return WorkSecretaryDashboard(
        dashboard_date=target_date,
        source_health=pipeline,
        briefing=_safe_briefing(briefing, serialized),
        actions=grouped_actions,
        groups=groups,
        blocking_reason=blocking_reason,
        recovery_action=recovery_action,
        generation_id=generation.id if generation else None,
        generation_fingerprint=generation.fingerprint if generation else None,
        generated_at=generation.created_at if generation else None,
        is_fresh=bool(
            generation_matches
            and grouped_actions
            and len(evidence_valid_actions) == len(grouped_actions)
        ),
    )


async def generate_work_secretary_dashboard(
    db,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    target_date: date,
) -> WorkSecretaryGenerationResponse:
    """Generate once per canonical evidence snapshot and return server truth."""

    candidates = await load_daily_action_candidates(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        limit=200,
    )
    fingerprint = canonical_generation_fingerprint(
        organization_id=organization_id,
        user_id=user_id,
        target_date=target_date,
        candidates=candidates,
    )
    generation = await _load_generation(
        db,
        organization_id=organization_id,
        user_id=user_id,
        target_date=target_date,
        fingerprint=fingerprint,
    )
    reused = generation is not None
    # Re-evaluate lifecycle even when evidence has not changed: a postponed
    # action may have become due, or user feedback may change today's ranking.
    if generation is not None:
        await generate_daily_actions(
            db, organization_id, user_id, action_date=target_date, role=role,
        )
    if generation is None:
        await generate_daily_actions(
            db,
            organization_id,
            user_id,
            action_date=target_date,
            role=role,
        )
        briefing = await get_daily_briefing(
            db,
            org_id=organization_id,
            user_id=user_id,
            briefing_date=target_date,
        )
        generation = WorkSecretaryGeneration(
            id=uuid4(),
            organization_id=organization_id,
            user_id=user_id,
            dashboard_date=target_date,
            fingerprint=fingerprint,
            briefing_id=briefing.id if briefing else None,
        )
        try:
            async with db.begin_nested():
                db.add(generation)
                await db.flush()
            await db.commit()
        except IntegrityError:
            generation = await _load_generation(
                db,
                organization_id=organization_id,
                user_id=user_id,
                target_date=target_date,
                fingerprint=fingerprint,
            )
            if generation is None:
                raise
            reused = True

    dashboard = await build_work_secretary_dashboard(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        target_date=target_date,
    )
    return WorkSecretaryGenerationResponse(
        generation_id=generation.id,
        fingerprint=fingerprint,
        reused=reused,
        dashboard=dashboard.model_copy(
            update={
                "generation_id": generation.id,
                "generation_fingerprint": fingerprint,
                "generated_at": generation.created_at,
                "is_fresh": dashboard.is_fresh,
            }
        ),
    )
