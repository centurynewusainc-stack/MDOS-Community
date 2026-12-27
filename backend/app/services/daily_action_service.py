"""每日行动大脑服务

核心职责：
1. 从 confirmed 记忆中计算行动价值评分
2. 生成 Top N 行动建议
3. 生成每日简报
4. 幂等持久化行动与证据关联
5. 提供只读查询与统计
"""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select, func, and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.daily_action import (
    DailyAction,
    DailyActionEvidence,
    DailyBriefing,
    FEEDBACK_CATEGORIES,
)
from app.models.memory import Memory
from app.services.daily_action_candidates import (
    DailyActionCandidate,
    load_daily_action_candidates,
)
from app.services.daily_action_scoring import FeedbackState, score_daily_action
from app.services.daily_action_identity import (
    action_family_expression, action_family_key, candidate_revision_key,
    candidate_snapshot_fingerprint, latest_action_condition, lock_action_generation,
    normalized_snapshot_value,
)


# ── 评分算法 ──────────────────────────────────────────────────────

def _compute_urgency(memory: Memory, today: date) -> float:
    """计算紧迫性分数 (0-100)

    基于 deadline 衰减：
    - 已过期 = 100
    - 1 天内 = 90
    - 3 天内 = 70
    - 7 天内 = 50
    - 14 天内 = 30
    - 无 deadline = 10
    """
    if not memory.deadline:
        return 10.0

    delta = (memory.deadline.date() - today).days

    if delta < 0:
        return 100.0  # 已过期
    elif delta == 0:
        return 95.0   # 今天到期
    elif delta <= 1:
        return 90.0
    elif delta <= 3:
        return 70.0
    elif delta <= 7:
        return 50.0
    elif delta <= 14:
        return 30.0
    elif delta <= 30:
        return 15.0
    else:
        return 5.0


def _compute_importance(memory: Memory) -> float:
    """计算重要性分数 (0-100)

    基于关联实体权重：
    - 有 goal = +30
    - 有 project = +20
    - 有 related_person = +15
    - 有 related_organization = +10
    - memory_type 加权：
      - decision: 25
      - risk: 25
      - opportunity: 20
      - promise: 20
      - action: 15
      - project: 15
      - fact: 5
      - event: 5
      - person: 5
      - organization: 5
    """
    base = 0.0

    # 关联实体
    if memory.related_goal:
        base += 30.0
    if memory.related_project:
        base += 20.0
    if memory.related_person:
        base += 15.0
    if memory.related_organization:
        base += 10.0

    # 类型权重
    type_weights = {
        "decision": 25.0,
        "risk": 25.0,
        "opportunity": 20.0,
        "promise": 20.0,
        "action": 15.0,
        "project": 15.0,
        "fact": 5.0,
        "event": 5.0,
        "person": 5.0,
        "organization": 5.0,
    }
    base += type_weights.get(memory.memory_type, 5.0)

    return min(base, 100.0)


def _compute_risk_overlay(memory: Memory) -> float:
    """风险叠加分数 (0-100)

    风险类型记忆直接给高分；其他类型如果关联风险则叠加。
    """
    if memory.memory_type == "risk":
        return 80.0
    # 这里可以扩展：检查 memory_relations 中的 contradicts/depends_on 关系
    # 简化版：如果内容中包含风险关键词
    risk_keywords = ["风险", "危险", "逾期", "延迟", "超支", "落后", "威胁", "紧急"]
    if any(kw in memory.content for kw in risk_keywords):
        return 40.0
    return 0.0


def _compute_confidence_decay(memory: Memory) -> float:
    """置信度衰减因子 (0-1)

    confidence < 0.5 时降权
    """
    if memory.confidence >= 0.8:
        return 1.0
    elif memory.confidence >= 0.5:
        return 0.8
    elif memory.confidence >= 0.3:
        return 0.5
    else:
        return 0.3


def compute_action_score(memory: Memory, today: date) -> dict:
    """计算单条记忆的行动价值评分

    Returns: {urgency, importance, risk, confidence_decay, final_score}
    """
    urgency = _compute_urgency(memory, today)
    importance = _compute_importance(memory)
    risk = _compute_risk_overlay(memory)
    confidence_decay = _compute_confidence_decay(memory)

    # 综合评分 = (紧迫性 × 0.4 + 重要性 × 0.35 + 风险 × 0.25) × 置信度衰减
    raw = urgency * 0.4 + importance * 0.35 + risk * 0.25
    final_score = round(raw * confidence_decay, 2)

    return {
        "urgency_score": round(urgency, 2),
        "importance_score": round(importance, 2),
        "risk_score": round(risk, 2),
        "confidence_decay": round(confidence_decay, 2),
        "final_score": final_score,
    }


def _infer_action_type(memory: Memory) -> str:
    """根据记忆类型推断行动类型"""
    mapping = {
        "promise": "deadline",
        "risk": "risk",
        "decision": "decision",
        "opportunity": "opportunity",
        "action": "stale_project",
        "project": "stale_project",
    }
    return mapping.get(memory.memory_type, "deadline")


# ── 行动生成 ──────────────────────────────────────────────────────

async def generate_daily_actions(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    action_date: date | None = None,
    top_n: int = 5,
    role="member",
    evaluation_time: datetime | None = None,
) -> list[DailyAction]:
    """Explicitly generate evidence-backed, idempotent daily suggestions."""
    today = action_date or date.today()
    as_of = evaluation_time or datetime.now(timezone.utc)
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=timezone.utc)
    bounded_top_n = max(3, min(top_n, 5))
    # Read candidates and predecessors only after the transaction lock. Another
    # generator may have published a newer family snapshot while we waited.
    await lock_action_generation(db, org_id, user_id)
    candidates = await load_daily_action_candidates(
        db,
        organization_id=org_id,
        user_id=user_id,
        role=role,
        limit=200,
    )
    if not candidates:
        return await _select_today_actions(db, org_id, user_id, today)

    source_keys = [candidate.source_key for candidate in candidates]
    prior_actions = list(
        (
            await db.execute(
                select(DailyAction)
                .where(
                    DailyAction.organization_id == org_id,
                    DailyAction.user_id == user_id,
                    action_family_expression().in_(source_keys),
                )
                .order_by(DailyAction.action_date.desc(), DailyAction.created_at.desc().nullslast(), DailyAction.id.desc())
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    prior_by_source: dict[str, DailyAction] = {}
    for action in prior_actions:
        family = action_family_key(action)
        if family and family not in prior_by_source:
            prior_by_source[family] = action

    action_types = sorted({candidate.action_type for candidate in candidates})
    feedback_rows = (
        await db.execute(
            select(
                DailyAction.action_type,
                DailyAction.feedback_category,
                func.count(DailyAction.id),
            )
            .where(
                DailyAction.organization_id == org_id,
                DailyAction.user_id == user_id,
                DailyAction.action_type.in_(action_types),
                DailyAction.feedback_category.in_(("not_relevant", "wrong_priority")),
            )
            .group_by(DailyAction.action_type, DailyAction.feedback_category)
        )
    ).all()
    feedback_by_type: dict[str, dict[str, int]] = {}
    for action_type, category, count in feedback_rows:
        feedback_by_type.setdefault(action_type, {})[category] = int(count)

    ranked: list[tuple[DailyActionCandidate, object]] = []
    unchanged_by_source = {}
    for candidate in candidates:
        prior = prior_by_source.get(candidate.source_key)
        unchanged = prior is not None and await _snapshot_matches(db, prior, candidate)
        unchanged_by_source[candidate.source_key] = unchanged
        if unchanged and prior.status in {"completed", "dismissed"}:
            continue
        if unchanged and prior.status == "postponed":
            until = prior.postponed_until
            if until and until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            if until and until <= as_of:
                prior.status = "accepted" if prior.accepted_at else "pending"
                prior.postponed_until = None
        feedback = None
        if unchanged:
            feedback = FeedbackState(
                status=prior.status or "pending",
                action_date=prior.action_date,
                postponed_until=prior.postponed_until,
                category=prior.feedback_category,
                type_feedback_counts=feedback_by_type.get(candidate.action_type, {}),
            )
        elif candidate.action_type in feedback_by_type:
            feedback = FeedbackState(
                status="pending",
                type_feedback_counts=feedback_by_type[candidate.action_type],
            )
        score = score_daily_action(
            candidate,
            today=today,
            feedback=feedback,
            as_of=as_of,
        )
        if score.suppression_reason:
            continue
        ranked.append((candidate, score))
    ranked.sort(key=lambda item: (-item[1].final_score, item[0].source_key))

    for rank, (candidate, score) in enumerate(ranked):
        prior = prior_by_source.get(candidate.source_key)
        # Existing families need current revisions regardless of their rank.
        # Only new families are restricted to the top-ranked selection, so a
        # repeated generation does not gradually admit lower-ranked new work.
        if prior is None and rank >= bounded_top_n:
            continue
        if unchanged_by_source[candidate.source_key]:
            # Scores describe today's priority, not immutable source facts.
            # Preserve snapshot identity, content, evidence and human fields.
            prior.urgency_score = score.components["deadline"]
            prior.importance_score = score.components["type"] + score.components["context"]
            prior.risk_score = score.components["risk"]
            prior.final_score = score.final_score
            prior.score_explanation = {
                **(prior.score_explanation or {}),
                "components": score.components,
                "reasons": list(score.reasons),
                "provider_confidence": score.advisory_confidence,
            }
            continue
        action = await _insert_or_load_action(
            db,
            org_id=org_id,
            user_id=user_id,
            today=today,
            candidate=candidate,
            score=score,
            evaluation_time=as_of,
            predecessor=prior,
        )
        await _ensure_action_evidence(db, action=action, candidate=candidate)

    actions = await _select_today_actions(db, org_id, user_id, today)
    await _ensure_briefing(db, org_id=org_id, user_id=user_id, today=today, actions=actions)
    await db.commit()
    return await _select_today_actions(db, org_id, user_id, today)


async def _snapshot_matches(db, action, candidate):
    stored = (action.score_explanation or {}).get("snapshot_fingerprint")
    if stored:
        return stored == candidate_snapshot_fingerprint(candidate)
    # Legacy rows have no full fingerprint: compare every persisted generated
    # content field and exact evidence links; never overwrite them to backfill.
    linked = set((await db.execute(select(DailyActionEvidence.memory_evidence_id).where(
        DailyActionEvidence.action_id == action.id))).scalars().all())
    deadline = normalized_snapshot_value(action.deadline) if action.deadline else None
    candidate_deadline = normalized_snapshot_value(candidate.deadline) if candidate.deadline else None
    return (action.title == candidate.title and action.description == candidate.description
        and action.action_type == candidate.action_type and deadline == candidate_deadline
        and action.uncertainty_reason == candidate.uncertainty_reason
        and linked == {item.evidence_id for item in candidate.evidence}
        and sorted(action.evidence_quotes or []) == sorted(item.source_quote for item in candidate.evidence)
        and sorted(action.evidence_documents or []) == sorted(str(item.document_id) for item in candidate.evidence))


async def _insert_or_load_action(
    db: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    today: date,
    candidate: DailyActionCandidate,
    score,
    evaluation_time: datetime,
    predecessor: DailyAction | None = None,
) -> DailyAction:
    source_key = candidate_revision_key(candidate, predecessor.id) if predecessor else candidate.source_key
    created_at = datetime.now(timezone.utc)
    if predecessor and predecessor.created_at:
        previous_time = predecessor.created_at
        if previous_time.tzinfo is None:
            previous_time = previous_time.replace(tzinfo=timezone.utc)
        created_at = max(created_at, previous_time + timedelta(microseconds=1))
    action = DailyAction(
        organization_id=org_id,
        user_id=user_id,
        action_type=candidate.action_type,
        title=candidate.title,
        description=candidate.description,
        source_key=source_key,
        score_explanation={
            "components": score.components,
            "reasons": list(score.reasons),
            "provider_confidence": score.advisory_confidence,
            "family_source_key": candidate.source_key,
            "snapshot_fingerprint": candidate_snapshot_fingerprint(candidate),
        },
        uncertainty_reason=candidate.uncertainty_reason,
        # Provider facts (including an externally completed Reminder) never
        # cross the human-controlled Stage C lifecycle boundary.
        status="pending",
        accepted_at=None,
        completed_at=None,
        memory_id=candidate.memory_ids[0] if candidate.memory_ids else None,
        urgency_score=score.components["deadline"],
        importance_score=score.components["type"] + score.components["context"],
        risk_score=score.components["risk"],
        final_score=score.final_score,
        action_date=max(today, predecessor.action_date) if predecessor else today,
        created_at=created_at,
        deadline=candidate.deadline,
        evidence_quotes=[item.source_quote for item in candidate.evidence],
        evidence_documents=[str(item.document_id) for item in candidate.evidence],
    )
    try:
        async with db.begin_nested():
            db.add(action)
            await db.flush()
        return action
    except IntegrityError:
        result = await db.execute(
            select(DailyAction)
            .where(
                DailyAction.organization_id == org_id,
                DailyAction.user_id == user_id,
                DailyAction.action_date == action.action_date,
                DailyAction.source_key == source_key,
            )
            .with_for_update()
        )
        existing = result.scalar_one_or_none()
        if existing is None:
            raise
        if not await _snapshot_matches(db, existing, candidate):
            raise RuntimeError("daily action snapshot identity conflict")
        return existing


async def _ensure_action_evidence(
    db: AsyncSession,
    *,
    action: DailyAction,
    candidate: DailyActionCandidate,
) -> None:
    existing_ids = set(
        (
            await db.execute(
                select(DailyActionEvidence.memory_evidence_id).where(
                    DailyActionEvidence.action_id == action.id
                )
            )
        )
        .scalars()
        .all()
    )
    expected_ids = {item.evidence_id for item in candidate.evidence}
    if existing_ids:
        if existing_ids != expected_ids:
            raise RuntimeError("cannot append changed evidence to an immutable action snapshot")
        return
    for evidence in candidate.evidence:
        if evidence.evidence_id in existing_ids:
            continue
        try:
            async with db.begin_nested():
                db.add(
                    DailyActionEvidence(
                        action_id=action.id,
                        memory_evidence_id=evidence.evidence_id,
                        memory_id=evidence.memory_id,
                    )
                )
                await db.flush()
        except IntegrityError:
            continue


async def _select_today_actions(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    today: date,
) -> list[DailyAction]:
    return list(
        (
            await db.execute(
                select(DailyAction)
                .where(
                    DailyAction.organization_id == org_id,
                    DailyAction.user_id == user_id,
                    latest_action_condition(),
                    or_(
                        DailyAction.action_date == today,
                        and_(DailyAction.action_date < today,
                             DailyAction.status.in_(("pending", "accepted", "postponed"))),
                    ),
                )
                .order_by(DailyAction.final_score.desc(), DailyAction.id.asc())
            )
        )
        .scalars()
        .all()
    )


async def _ensure_briefing(
    db: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    today: date,
    actions: list[DailyAction],
) -> DailyBriefing:
    existing = (
        await db.execute(
            select(DailyBriefing)
            .where(
                DailyBriefing.organization_id == org_id,
                DailyBriefing.user_id == user_id,
                DailyBriefing.briefing_date == today,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing:
        current_actions = await _select_today_actions(db, org_id, user_id, today)
        summary, top_actions, stats = _briefing_values(current_actions)
        existing.summary = summary
        existing.top_actions = top_actions
        existing.stats = stats
        return existing
    summary, top_actions, stats = _briefing_values(actions)
    briefing = DailyBriefing(
        organization_id=org_id,
        user_id=user_id,
        briefing_date=today,
        summary=summary,
        top_actions=top_actions,
        stats=stats,
    )
    try:
        async with db.begin_nested():
            db.add(briefing)
            await db.flush()
        return briefing
    except IntegrityError:
        existing = (
            await db.execute(
                select(DailyBriefing)
                .where(
                    DailyBriefing.organization_id == org_id,
                    DailyBriefing.user_id == user_id,
                    DailyBriefing.briefing_date == today,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        current_actions = await _select_today_actions(db, org_id, user_id, today)
        summary, top_actions, stats = _briefing_values(current_actions)
        existing.summary = summary
        existing.top_actions = top_actions
        existing.stats = stats
        return existing


def _briefing_values(
    actions: list[DailyAction],
) -> tuple[str, list[str], dict[str, int]]:
    summary = (
        f"今日重点：{'；'.join(action.title[:30] for action in actions[:3])}。"
        f"共 {len(actions)} 条行动建议。"
        if actions
        else "今日暂无可验证的行动建议。"
    )
    return (
        summary,
        [str(action.id) for action in actions],
        {
            "total_actions": len(actions),
            "risk_count": sum(action.action_type == "risk" for action in actions),
            "opportunity_count": sum(
                action.action_type == "opportunity" for action in actions
            ),
        },
    )


# ── 简报生成 ──────────────────────────────────────────────────────

async def generate_briefing(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    briefing_date: date | None = None,
) -> DailyBriefing:
    """Compatibility wrapper for explicit generation paths only."""
    today = briefing_date or date.today()
    await generate_daily_actions(db, org_id, user_id, today)
    briefing = await get_daily_briefing(
        db, org_id=org_id, user_id=user_id, briefing_date=today
    )
    if briefing is None:
        raise RuntimeError("daily briefing generation did not persist")
    return briefing


async def get_daily_briefing(
    db: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    briefing_date: date | None = None,
) -> DailyBriefing | None:
    """Read one briefing without creating actions, rows, or side effects."""

    target_date = briefing_date or date.today()
    result = await db.execute(
        select(DailyBriefing).where(
            DailyBriefing.organization_id == org_id,
            DailyBriefing.user_id == user_id,
            DailyBriefing.briefing_date == target_date,
        )
    )
    return result.scalar_one_or_none()


# ── 用户反馈操作 ──────────────────────────────────────────────────

# ── 查询 ──────────────────────────────────────────────────────────

async def get_today_actions(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    action_date: date | None = None,
) -> list[DailyAction]:
    """获取今日行动建议"""
    today = action_date or date.today()
    return await _select_today_actions(db, org_id, user_id, today)


async def get_action_history(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    days: int = 7,
) -> list[DailyAction]:
    """获取行动历史"""
    since = date.today() - timedelta(days=days)
    stmt = (
        select(DailyAction)
        .where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            or_(DailyAction.action_date >= since,
                DailyAction.completed_at >= datetime.combine(since, datetime.min.time(), timezone.utc),
                DailyAction.edited_at >= datetime.combine(since, datetime.min.time(), timezone.utc)),
        )
        .order_by(DailyAction.action_date.desc(), DailyAction.final_score.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_actions_between(
    db: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    first_date: date,
    last_date: date,
) -> list[DailyAction]:
    """Load a bounded briefing window without per-briefing action queries."""

    result = await db.execute(
        select(DailyAction)
        .where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= first_date,
            DailyAction.action_date <= last_date,
        )
        .order_by(DailyAction.action_date, DailyAction.final_score.desc())
    )
    return list(result.scalars().all())


async def get_action_stats(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    days: int = 30,
) -> dict:
    """获取行动统计"""
    since = date.today() - timedelta(days=days)

    # 总数
    total = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
        )
    ) or 0

    # 各状态计数
    accepted = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
            DailyAction.accepted_at.is_not(None),
        )
    ) or 0

    completed = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
            DailyAction.status == "completed",
        )
    ) or 0

    dismissed = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
            DailyAction.status == "dismissed",
        )
    ) or 0

    postponed = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
            DailyAction.status == "postponed",
        )
    ) or 0

    acceptance_rate = round(accepted / total * 100, 1) if total > 0 else 0.0
    completed_after_acceptance = await db.scalar(
        select(func.count(DailyAction.id)).where(
            DailyAction.organization_id == org_id,
            DailyAction.user_id == user_id,
            DailyAction.action_date >= since,
            DailyAction.status == "completed",
            DailyAction.accepted_at.is_not(None),
        )
    ) or 0

    completion_rate = (
        round(completed_after_acceptance / accepted * 100, 1)
        if accepted > 0
        else 0.0
    )
    dismissal_reasons = {category: 0 for category in FEEDBACK_CATEGORIES}
    dismissal_rows = (
        await db.execute(
            select(DailyAction.feedback_category, func.count(DailyAction.id))
            .where(
                DailyAction.organization_id == org_id,
                DailyAction.user_id == user_id,
                DailyAction.action_date >= since,
                DailyAction.status == "dismissed",
                DailyAction.feedback_category.is_not(None),
            )
            .group_by(DailyAction.feedback_category)
        )
    ).all()
    for category, count in dismissal_rows:
        if category in dismissal_reasons:
            dismissal_reasons[category] = int(count)

    return {
        "period_days": days,
        "total": total,
        "accepted": accepted,
        "completed": completed,
        "dismissed": dismissed,
        "postponed": postponed,
        "acceptance_rate": acceptance_rate,
        "completion_rate": completion_rate,
        "dismissal_reasons": dismissal_reasons,
    }


async def get_weekly_briefings(
    db: AsyncSession,
    org_id: UUID,
    user_id: UUID,
    week_start: date | None = None,
) -> list[DailyBriefing]:
    """获取一周的简报"""
    if week_start is None:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())

    week_end = week_start + timedelta(days=6)

    stmt = (
        select(DailyBriefing)
        .where(
            DailyBriefing.organization_id == org_id,
            DailyBriefing.user_id == user_id,
            DailyBriefing.briefing_date >= week_start,
            DailyBriefing.briefing_date <= week_end,
        )
        .order_by(DailyBriefing.briefing_date)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


# ── 简报邮件推送 ─────────────────────────────────────────────────


async def send_briefing_email(
    db: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    email_address: str,
    briefing_date: date | None = None,
) -> dict:
    """将每日简报通过邮件发送给用户。

    1. 生成/获取简报
    2. 格式化为 HTML
    3. 通过组织的 SMTP 发送
    """
    from app.models.email_source import EmailSource
    from app.services.email_service import send_email

    today = briefing_date or date.today()

    # 生成简报
    briefing = await generate_briefing(db, org_id, user_id, today)

    # 获取行动详情
    action_ids = briefing.top_actions or []
    actions = []
    for aid in action_ids[:5]:
        try:
            from uuid import UUID as _UUID
            action = await db.get(DailyAction, _UUID(aid))
            if action:
                actions.append(action)
        except Exception:
            pass

    # 获取 SMTP 源
    source_result = await db.execute(
        select(EmailSource).where(
            EmailSource.organization_id == org_id,
            EmailSource.smtp_host.is_not(None),
        )
    )
    source = source_result.scalar_one_or_none()
    if not source:
        return {"status": "no_smtp", "message": "未配置 SMTP 邮件源，无法发送简报"}

    # 格式化 HTML 简报
    html = _format_briefing_html(briefing, actions, today)

    # 发送
    result = await send_email(
        db,
        source_id=source.id,
        to=[email_address],
        subject=f"[MDOS] 每日简报 — {today.strftime('%Y-%m-%d')}",
        body=html,
        draft=False,
    )

    return {
        "status": "sent",
        "briefing_id": str(briefing.id),
        "to": email_address,
        "date": today.isoformat(),
        **result,
    }


def _format_briefing_html(
    briefing: DailyBriefing,
    actions: list[DailyAction],
    today: date,
) -> str:
    """将简报格式化为 HTML 邮件。"""
    stats = briefing.stats or {}
    action_rows = ""
    for i, a in enumerate(actions, 1):
        priority_color = {"P0": "#dc2626", "P1": "#d97706", "P2": "#6b7280"}.get(a.priority, "#6b7280")
        action_rows += f"""
        <tr style="border-bottom:1px solid #eee;">
          <td style="padding:12px 8px;font-weight:600;color:#333;">{i}</td>
          <td style="padding:12px 8px;">
            <div style="font-weight:600;color:#1a1a1a;">{a.title}</div>
            <div style="font-size:12px;color:#666;margin-top:4px;">{a.reason or ''}</div>
          </td>
          <td style="padding:12px 8px;">
            <span style="background:{priority_color}20;color:{priority_color};padding:2px 8px;border-radius:12px;font-size:11px;font-weight:600;">{a.priority}</span>
          </td>
          <td style="padding:12px 8px;color:#666;font-size:12px;">{a.action_type}</td>
        </tr>"""

    if not action_rows:
        action_rows = '<tr><td colspan="4" style="padding:24px;text-align:center;color:#999;">今日暂无紧急行动建议</td></tr>'

    return f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"></head>
    <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;max-width:640px;margin:0 auto;padding:20px;background:#fafafa;">
      <div style="background:white;border-radius:12px;padding:32px;box-shadow:0 1px 3px rgba(0,0,0,0.1);">
        <h1 style="font-size:22px;color:#1a1a1a;margin:0 0 8px;">📋 每日简报</h1>
        <p style="color:#666;font-size:14px;margin:0 0 24px;">{today.strftime('%Y年%m月%d日')} · MDOS 智能决策支持系统</p>

        <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:16px;margin-bottom:24px;">
          <div style="font-weight:600;color:#166534;font-size:14px;">💬 {briefing.summary}</div>
        </div>

        <div style="display:flex;gap:16px;margin-bottom:24px;">
          <div style="flex:1;background:#f8fafc;border-radius:8px;padding:12px;text-align:center;">
            <div style="font-size:24px;font-weight:700;color:#1a1a1a;">{stats.get('total_actions', 0)}</div>
            <div style="font-size:11px;color:#666;">行动建议</div>
          </div>
          <div style="flex:1;background:#fef2f2;border-radius:8px;padding:12px;text-align:center;">
            <div style="font-size:24px;font-weight:700;color:#dc2626;">{stats.get('risk_count', 0)}</div>
            <div style="font-size:11px;color:#666;">风险</div>
          </div>
          <div style="flex:1;background:#f0f9ff;border-radius:8px;padding:12px;text-align:center;">
            <div style="font-size:24px;font-weight:700;color:#0284c7;">{stats.get('opportunity_count', 0)}</div>
            <div style="font-size:11px;color:#666;">机会</div>
          </div>
          <div style="flex:1;background:#faf5ff;border-radius:8px;padding:12px;text-align:center;">
            <div style="font-size:24px;font-weight:700;color:#7c3aed;">{stats.get('new_memories', 0)}</div>
            <div style="font-size:11px;color:#666;">新记忆</div>
          </div>
        </div>

        <h2 style="font-size:16px;color:#1a1a1a;margin:0 0 12px;">🎯 今日 Top {len(actions)} 行动</h2>
        <table style="width:100%;border-collapse:collapse;">
          <thead>
            <tr style="background:#f8fafc;">
              <th style="padding:8px;text-align:left;font-size:11px;color:#666;width:30px;">#</th>
              <th style="padding:8px;text-align:left;font-size:11px;color:#666;">行动</th>
              <th style="padding:8px;text-align:left;font-size:11px;color:#666;">优先级</th>
              <th style="padding:8px;text-align:left;font-size:11px;color:#666;">类型</th>
            </tr>
          </thead>
          <tbody>
            {action_rows}
          </tbody>
        </table>

        <div style="margin-top:24px;padding-top:16px;border-top:1px solid #eee;text-align:center;">
          <p style="color:#999;font-size:11px;">由 MDOS 智能决策支持系统自动生成</p>
        </div>
      </div>
    </body>
    </html>
    """
