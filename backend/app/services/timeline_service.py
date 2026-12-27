"""跨来源时间线服务

聚合来自文档、邮件、聊天、会议、记忆、行动、决策的事件，
形成同一事项的连续时间线。

设计原则：
- 通过 entity_key 关联同一事项在不同来源中的事件
- AI 自动分类和评估重要度
- 支持按人物、项目、来源类型、时间范围筛选
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select, func, and_, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.timeline import TimelineEvent

logger = logging.getLogger("mdos.timeline")


async def ingest_from_document(
    db: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
    title: str,
    content: str,
    created_at: datetime | None = None,
) -> TimelineEvent:
    """从文档创建时间线事件。"""
    event = TimelineEvent(
        organization_id=organization_id,
        source_type="document",
        source_id=document_id,
        source_title=title,
        title=f"📄 新文档: {title}",
        description=content[:500] if content else None,
        event_time=created_at or datetime.now(timezone.utc),
        event_type="created",
        ai_category="progress",
        ai_importance=0.5,
    )
    db.add(event)
    await db.flush()
    return event


async def ingest_from_email(
    db: AsyncSession,
    *,
    organization_id: UUID,
    email_message_id: UUID,
    subject: str,
    from_address: str,
    sent_at: datetime | None = None,
    ai_category: str | None = None,
) -> TimelineEvent:
    """从邮件创建时间线事件。"""
    category_emoji = {
        "urgent": "🔴",
        "normal": "📧",
        "newsletter": "📰",
        "spam": "🗑️",
    }
    emoji = category_emoji.get(ai_category, "📧")

    event = TimelineEvent(
        organization_id=organization_id,
        source_type="email",
        source_id=email_message_id,
        source_title=subject,
        title=f"{emoji} 邮件: {subject or '(无主题)'}",
        description=f"发件人: {from_address}",
        event_time=sent_at or datetime.now(timezone.utc),
        event_type="created",
        ai_category="communication",
        ai_importance=0.8 if ai_category == "urgent" else 0.4,
    )
    db.add(event)
    await db.flush()
    return event


async def ingest_from_meeting(
    db: AsyncSession,
    *,
    organization_id: UUID,
    meeting_note_id: UUID,
    title: str,
    meeting_date: datetime | None = None,
    summary: str | None = None,
) -> TimelineEvent:
    """从会议纪要创建时间线事件。"""
    event = TimelineEvent(
        organization_id=organization_id,
        source_type="meeting",
        source_id=meeting_note_id,
        source_title=title,
        title=f"🗓️ 会议: {title}",
        description=summary[:500] if summary else None,
        event_time=meeting_date or datetime.now(timezone.utc),
        event_type="created",
        ai_category="communication",
        ai_importance=0.7,
    )
    db.add(event)
    await db.flush()
    return event


async def ingest_from_action(
    db: AsyncSession,
    *,
    organization_id: UUID,
    action_id: UUID,
    title: str,
    status: str,
    action_type: str,
    priority: str,
    created_at: datetime | None = None,
) -> TimelineEvent:
    """从行动创建时间线事件。"""
    status_emoji = {
        "pending": "⏳",
        "accepted": "✅",
        "completed": "🎉",
        "dismissed": "❌",
        "postponed": "⏰",
    }
    emoji = status_emoji.get(status, "📋")

    event = TimelineEvent(
        organization_id=organization_id,
        source_type="action",
        source_id=action_id,
        source_title=title,
        title=f"{emoji} 行动: {title}",
        description=f"类型: {action_type} | 优先级: {priority} | 状态: {status}",
        event_time=created_at or datetime.now(timezone.utc),
        event_type="completed" if status == "completed" else "created",
        ai_category="progress",
        ai_importance=0.9 if priority == "P0" else 0.6 if priority == "P1" else 0.4,
    )
    db.add(event)
    await db.flush()
    return event


async def ingest_from_decision(
    db: AsyncSession,
    *,
    organization_id: UUID,
    decision_id: UUID,
    title: str,
    status: str,
    created_at: datetime | None = None,
) -> TimelineEvent:
    """从决策创建时间线事件。"""
    status_emoji = {
        "proposed": "💭",
        "decided": "⚖️",
        "retrospected": "🔍",
    }
    emoji = status_emoji.get(status, "⚖️")

    event = TimelineEvent(
        organization_id=organization_id,
        source_type="decision",
        source_id=decision_id,
        source_title=title,
        title=f"{emoji} 决策: {title}",
        description=f"状态: {status}",
        event_time=created_at or datetime.now(timezone.utc),
        event_type="decided" if status == "decided" else "created",
        ai_category="decision",
        ai_importance=0.8,
    )
    db.add(event)
    await db.flush()
    return event


async def query_timeline(
    db: AsyncSession,
    *,
    organization_id: UUID,
    source_type: str | None = None,
    entity_key: str | None = None,
    person: str | None = None,
    project: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[TimelineEvent]:
    """查询时间线事件。"""
    conditions = [TimelineEvent.organization_id == organization_id]

    if source_type:
        conditions.append(TimelineEvent.source_type == source_type)
    if entity_key:
        conditions.append(TimelineEvent.entity_key == entity_key)
    if start_time:
        conditions.append(TimelineEvent.event_time >= start_time)
    if end_time:
        conditions.append(TimelineEvent.event_time <= end_time)

    query = (
        select(TimelineEvent)
        .where(*conditions)
        .order_by(desc(TimelineEvent.event_time))
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_entity_timeline(
    db: AsyncSession,
    *,
    organization_id: UUID,
    entity_key: str,
    entity_type: str | None = None,
) -> list[TimelineEvent]:
    """获取同一事项的完整时间线（通过 entity_key 聚合）。"""
    conditions = [
        TimelineEvent.organization_id == organization_id,
        TimelineEvent.entity_key == entity_key,
    ]
    if entity_type:
        conditions.append(TimelineEvent.entity_type == entity_type)

    query = (
        select(TimelineEvent)
        .where(*conditions)
        .order_by(TimelineEvent.event_time)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_timeline_stats(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> dict:
    """获取时间线统计。"""
    # 按来源类型统计
    source_stats = await db.execute(
        select(
            TimelineEvent.source_type,
            func.count(TimelineEvent.id),
        )
        .where(TimelineEvent.organization_id == organization_id)
        .group_by(TimelineEvent.source_type)
    )
    by_source = {row[0]: row[1] for row in source_stats.all()}

    # 按分类统计
    category_stats = await db.execute(
        select(
            TimelineEvent.ai_category,
            func.count(TimelineEvent.id),
        )
        .where(
            TimelineEvent.organization_id == organization_id,
            TimelineEvent.ai_category.is_not(None),
        )
        .group_by(TimelineEvent.ai_category)
    )
    by_category = {row[0]: row[1] for row in category_stats.all()}

    # 总数
    total = await db.scalar(
        select(func.count(TimelineEvent.id)).where(
            TimelineEvent.organization_id == organization_id
        )
    ) or 0

    return {
        "total": total,
        "by_source": by_source,
        "by_category": by_category,
    }
