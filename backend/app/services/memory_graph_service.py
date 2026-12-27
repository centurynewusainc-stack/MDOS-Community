"""记忆图谱服务

提供记忆关系查询、图谱构建和路径发现功能。

支持的查询：
- 按人物查询相关记忆
- 按项目查询相关记忆
- 查询两个记忆之间的关系路径
- 查询即将到期的承诺/行动
- 查询风险与机会概览
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from uuid import UUID

from sqlalchemy import select, and_, or_, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Memory, MemoryRelation
from app.services.memory_access import (
    MemoryAccessDenied,
    load_accessible_memory,
    memory_access_condition,
)

logger = logging.getLogger("mdos.memory_graph")


async def get_person_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    person_name: str,
    status: str = "confirmed",
    limit: int = 30,
) -> list[Memory]:
    """查询某个人物相关的所有记忆。"""
    query = (
        select(Memory)
        .where(
            memory_access_condition(organization_id, user_id, role),
            Memory.related_person == person_name,
            Memory.status == status,
        )
        .order_by(Memory.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_project_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    project_name: str,
    status: str = "confirmed",
    limit: int = 50,
) -> list[Memory]:
    """查询某个项目相关的所有记忆。"""
    query = (
        select(Memory)
        .where(
            memory_access_condition(organization_id, user_id, role),
            Memory.related_project == project_name,
            Memory.status == status,
        )
        .order_by(Memory.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_deadline_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    within_days: int = 7,
    memory_types: list[str] | None = None,
    status: str = "confirmed",
) -> list[Memory]:
    """查询即将到期的承诺/行动。

    返回 deadline 在未来 within_days 天内、且尚未过期的记忆。
    """
    now = datetime.now(timezone.utc)
    deadline_upper = now + timedelta(days=within_days)

    conditions = [
        memory_access_condition(organization_id, user_id, role),
        Memory.status == status,
        Memory.deadline.is_not(None),
        Memory.deadline >= now,
        Memory.deadline <= deadline_upper,
    ]
    if memory_types:
        conditions.append(Memory.memory_type.in_(memory_types))

    query = (
        select(Memory)
        .where(and_(*conditions))
        .order_by(Memory.deadline.asc())
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_risk_opportunity_overview(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    status: str = "confirmed",
) -> dict:
    """获取风险与机会概览。"""
    now = datetime.now(timezone.utc)

    # 活跃风险
    risks_result = await db.execute(
        select(Memory).where(
            memory_access_condition(organization_id, user_id, role),
            Memory.memory_type == "risk",
            Memory.status == status,
        ).order_by(Memory.confidence.desc()).limit(20)
    )
    risks = risks_result.scalars().all()

    # 活跃机会
    opportunities_result = await db.execute(
        select(Memory).where(
            memory_access_condition(organization_id, user_id, role),
            Memory.memory_type == "opportunity",
            Memory.status == status,
        ).order_by(Memory.confidence.desc()).limit(20)
    )
    opportunities = opportunities_result.scalars().all()

    # 待决策
    pending_decisions_result = await db.execute(
        select(Memory).where(
            memory_access_condition(organization_id, user_id, role),
            Memory.memory_type == "decision",
            Memory.status == status,
        ).order_by(Memory.created_at.desc()).limit(10)
    )
    pending_decisions = pending_decisions_result.scalars().all()

    return {
        "risks": [_serialize_memory(r) for r in risks],
        "opportunities": [_serialize_memory(o) for o in opportunities],
        "pending_decisions": [_serialize_memory(d) for d in pending_decisions],
        "summary": {
            "active_risks": len(risks),
            "active_opportunities": len(opportunities),
            "pending_decisions": len(pending_decisions),
        },
    }


async def get_memory_graph_overview(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    status: str = "confirmed",
    limit: int = 100,
) -> dict:
    """Return a bounded ACL-filtered graph for the default graph tab."""
    memories = list(
        (
            await db.execute(
                select(Memory)
                .where(
                    memory_access_condition(organization_id, user_id, role),
                    Memory.status == status,
                )
                .order_by(Memory.created_at.desc(), Memory.id.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    memory_ids = {memory.id for memory in memories}
    relations: list[MemoryRelation] = []
    if memory_ids:
        relations = list(
            (
                await db.execute(
                    select(MemoryRelation)
                    .where(
                        MemoryRelation.source_memory_id.in_(memory_ids),
                        MemoryRelation.target_memory_id.in_(memory_ids),
                    )
                    .order_by(
                        MemoryRelation.source_memory_id.asc(),
                        MemoryRelation.target_memory_id.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
    return {
        "nodes": [
            {
                "id": str(memory.id),
                "memory_type": memory.memory_type,
                "title": memory.title,
                "confidence": memory.confidence,
            }
            for memory in memories
        ],
        "edges": [
            {
                "source": str(relation.source_memory_id),
                "target": str(relation.target_memory_id),
                "relation_type": relation.relation_type,
            }
            for relation in relations
        ],
    }


async def get_memory_timeline(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    days: int = 30,
    status: str = "confirmed",
) -> list[dict]:
    """获取记忆时间线（按事件时间或创建时间排序）。"""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)

    query = (
        select(Memory)
        .where(
            memory_access_condition(organization_id, user_id, role),
            Memory.status == status,
            Memory.created_at >= since,
        )
        .order_by(
            Memory.event_time.asc().nullslast(),
            Memory.created_at.asc(),
        )
    )
    result = await db.execute(query)
    memories = result.scalars().all()

    return [_serialize_memory(m) for m in memories]


async def search_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    keyword: str,
    memory_type: str | None = None,
    status: str | None = "confirmed",
    limit: int = 20,
) -> list[Memory]:
    """关键词搜索记忆（标题和内容模糊匹配）。"""
    conditions = [
        memory_access_condition(organization_id, user_id, role),
        or_(
            Memory.title.ilike(f"%{keyword}%"),
            Memory.content.ilike(f"%{keyword}%"),
            Memory.related_person.ilike(f"%{keyword}%"),
            Memory.related_project.ilike(f"%{keyword}%"),
        ),
    ]
    if memory_type:
        conditions.append(Memory.memory_type == memory_type)
    if status:
        conditions.append(Memory.status == status)

    query = (
        select(Memory)
        .where(and_(*conditions))
        .order_by(Memory.confidence.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_related_memories(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    depth: int = 1,
) -> dict:
    """按层批量获取关联图，所有节点和边共享当前文档 ACL。"""

    root = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
    )
    if root is None:
        raise MemoryAccessDenied("记忆不存在或无权访问")

    accessible_ids = select(Memory.id).where(
        memory_access_condition(organization_id, user_id, role)
    )
    memories_by_id = {root.id: root}
    relations_by_pair: dict[tuple[UUID, UUID], MemoryRelation] = {}
    frontier = {root.id}

    for _current_depth in range(depth):
        if not frontier:
            break
        relation_rows = (
            await db.execute(
                select(MemoryRelation).where(
                    or_(
                        MemoryRelation.source_memory_id.in_(frontier),
                        MemoryRelation.target_memory_id.in_(frontier),
                    ),
                    MemoryRelation.source_memory_id.in_(accessible_ids),
                    MemoryRelation.target_memory_id.in_(accessible_ids),
                )
            )
        ).scalars().all()
        neighbor_ids: set[UUID] = set()
        for relation in relation_rows:
            relations_by_pair[(relation.source_memory_id, relation.target_memory_id)] = relation
            neighbor_ids.add(relation.source_memory_id)
            neighbor_ids.add(relation.target_memory_id)

        unseen_ids = neighbor_ids.difference(memories_by_id)
        if not unseen_ids:
            frontier = set()
            continue
        batch = (
            await db.execute(
                select(Memory).where(
                    Memory.id.in_(unseen_ids),
                    memory_access_condition(organization_id, user_id, role),
                )
            )
        ).scalars().all()
        frontier = {memory.id for memory in batch}
        memories_by_id.update({memory.id: memory for memory in batch})

    edges = [
        {
            "source": str(relation.source_memory_id),
            "target": str(relation.target_memory_id),
            "relation_type": relation.relation_type,
            "confidence": relation.confidence,
        }
        for relation in relations_by_pair.values()
        if relation.source_memory_id in memories_by_id
        and relation.target_memory_id in memories_by_id
    ]
    return {
        "nodes": [_serialize_memory(memory) for memory in memories_by_id.values()],
        "edges": edges,
    }


def _serialize_memory(memory: Memory) -> dict:
    """将 Memory 对象序列化为字典。"""
    return {
        "id": str(memory.id),
        "memory_type": memory.memory_type,
        "title": memory.title,
        "content": memory.content,
        "source_quote": memory.source_quote,
        "confidence": memory.confidence,
        "status": memory.status,
        "event_time": memory.event_time.isoformat() if memory.event_time else None,
        "deadline": memory.deadline.isoformat() if memory.deadline else None,
        "related_person": memory.related_person,
        "related_organization": memory.related_organization,
        "related_project": memory.related_project,
        "related_goal": memory.related_goal,
        "confirmed_by": str(memory.confirmed_by) if memory.confirmed_by else None,
        "confirmed_at": memory.confirmed_at.isoformat() if memory.confirmed_at else None,
        "document_id": str(memory.document_id) if memory.document_id else None,
        "created_at": memory.created_at.isoformat() if memory.created_at else None,
    }
