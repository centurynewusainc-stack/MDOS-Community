"""记忆确认服务

管理候选记忆 → 正式记忆的确认流程。

设计原则：
- AI 提取为候选（candidate），用户确认后才进入正式记忆（confirmed）
- 确认操作记录确认人和确认时间
- 支持批量确认、单条确认、撤销、过期
- 过期记忆保留历史，不直接删除
"""

from __future__ import annotations

import logging
from hashlib import sha256
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.memory import Memory, MemoryEvidence, MemoryRelation
from app.services.document_access import document_access_condition
from app.services.memory_access import (
    MemoryAccessDenied,
    load_accessible_memory,
    memory_access_condition,
)

logger = logging.getLogger("mdos.memory_confirmation")


class MemoryEvidenceStale(ValueError):
    """The caller can see the memory, but none of its evidence is current."""


def _evidence_matches_current_document(
    evidence: MemoryEvidence,
    document: Document,
) -> bool:
    if bool((getattr(document, "tags", None) or {}).get("evidence_invalidated")):
        return False
    content = document.content or ""
    # Source-backed documents intentionally keep the hash of the original file
    # bytes while ``content`` stores the Markdown projection. Freshness is
    # fenced by the persisted version/hash/generation tuple below; recomputing
    # a Markdown SHA here would therefore reject valid local/cloud evidence.
    if evidence.document_version != document.version:
        return False
    if evidence.document_content_hash != document.content_hash:
        return False
    if evidence.index_generation != document.active_index_generation:
        return False
    if evidence.quote_start < 0 or evidence.quote_end > len(content):
        return False
    quote = content[evidence.quote_start : evidence.quote_end]
    return (
        quote == evidence.source_quote
        and evidence.quote_hash == sha256(quote.encode("utf-8")).hexdigest()
    )


async def _require_current_accessible_evidence(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> None:
    rows = (
        await db.execute(
            select(MemoryEvidence, Document)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                MemoryEvidence.memory_id == memory_id,
                Document.deleted_at.is_(None),
                document_access_condition(organization_id, user_id, role),
            )
            .with_for_update(of=(MemoryEvidence, Document))
        )
    ).all()
    if not rows:
        raise MemoryAccessDenied("记忆不存在或无权访问")
    if not any(
        _evidence_matches_current_document(evidence, document)
        for evidence, document in rows
    ):
        raise MemoryEvidenceStale("记忆证据已过期，请重新提取后再确认")


def _serialize_evidence(evidence: MemoryEvidence, document: Document) -> dict:
    return {
        "memory_evidence_id": str(evidence.id),
        "memory_id": str(evidence.memory_id),
        "document_id": str(document.id),
        "document_title": document.title,
        "document_version": evidence.document_version,
        "document_content_hash": evidence.document_content_hash,
        "index_generation": (
            str(evidence.index_generation) if evidence.index_generation else None
        ),
        "source_quote": evidence.source_quote,
        "quote_start": evidence.quote_start,
        "quote_end": evidence.quote_end,
        "quote_hash": evidence.quote_hash,
        "is_current": _evidence_matches_current_document(evidence, document),
        "open_target": f"/knowledge?document={document.id}",
    }


async def get_memory_review_contexts(
    db: AsyncSession,
    *,
    memory_ids: list[UUID],
    organization_id: UUID,
    user_id: UUID,
    role,
) -> dict[UUID, dict]:
    """Load evidence freshness and accessible contradictions in bounded batches."""
    requested_ids = set(memory_ids)
    if not requested_ids:
        return {}

    relation_rows = (
        await db.execute(
            select(
                MemoryRelation.source_memory_id,
                MemoryRelation.target_memory_id,
            ).where(
                MemoryRelation.relation_type == "contradicts",
                or_(
                    MemoryRelation.source_memory_id.in_(requested_ids),
                    MemoryRelation.target_memory_id.in_(requested_ids),
                ),
            )
        )
    ).all()
    involved_ids = set(requested_ids)
    for source_id, target_id in relation_rows:
        involved_ids.update((source_id, target_id))

    accessible_memories = list(
        (
            await db.execute(
                select(Memory).where(
                    Memory.id.in_(involved_ids),
                    memory_access_condition(organization_id, user_id, role),
                )
            )
        )
        .scalars()
        .all()
    )
    memory_by_id = {memory.id: memory for memory in accessible_memories}
    accessible_ids = set(memory_by_id)

    evidence_by_memory: dict[UUID, list[dict]] = {
        memory_id: [] for memory_id in accessible_ids
    }
    if accessible_ids:
        evidence_rows = (
            await db.execute(
                select(MemoryEvidence, Document)
                .join(Document, Document.id == MemoryEvidence.document_id)
                .where(
                    MemoryEvidence.memory_id.in_(accessible_ids),
                    Document.deleted_at.is_(None),
                    document_access_condition(organization_id, user_id, role),
                )
                .order_by(MemoryEvidence.created_at.asc(), MemoryEvidence.id.asc())
            )
        ).all()
        for evidence, document in evidence_rows:
            evidence_by_memory[evidence.memory_id].append(
                _serialize_evidence(evidence, document)
            )

    conflict_ids: dict[UUID, set[UUID]] = {
        memory_id: set() for memory_id in requested_ids
    }
    for source_id, target_id in relation_rows:
        if source_id not in accessible_ids or target_id not in accessible_ids:
            continue
        if source_id in requested_ids:
            conflict_ids[source_id].add(target_id)
        if target_id in requested_ids:
            conflict_ids[target_id].add(source_id)

    contexts: dict[UUID, dict] = {}
    for memory_id in requested_ids & accessible_ids:
        evidence = evidence_by_memory.get(memory_id, [])
        conflicts = []
        for conflict_id in sorted(conflict_ids[memory_id], key=str):
            other = memory_by_id[conflict_id]
            conflicts.append(
                {
                    "memory_id": str(other.id),
                    "title": other.title,
                    "content": other.content,
                    "deadline": other.deadline.isoformat() if other.deadline else None,
                    "event_time": (
                        other.event_time.isoformat() if other.event_time else None
                    ),
                    "evidence": evidence_by_memory.get(conflict_id, []),
                }
            )
        contexts[memory_id] = {
            "evidence": evidence,
            "can_confirm": any(item["is_current"] for item in evidence),
            "conflicts": conflicts,
        }
    return contexts


async def list_candidate_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    memory_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Memory]:
    """列出待确认的候选记忆。"""
    conditions = [
        memory_access_condition(organization_id, user_id, role),
        Memory.status == "candidate",
    ]
    if memory_type:
        conditions.append(Memory.memory_type == memory_type)

    query = (
        select(Memory)
        .where(and_(*conditions))
        .order_by(Memory.confidence.desc(), Memory.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def list_confirmed_memories(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    memory_type: str | None = None,
    related_person: str | None = None,
    related_project: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Memory]:
    """列出已确认的正式记忆。"""
    conditions = [
        memory_access_condition(organization_id, user_id, role),
        Memory.status == "confirmed",
    ]
    if memory_type:
        conditions.append(Memory.memory_type == memory_type)
    if related_person:
        conditions.append(Memory.related_person == related_person)
    if related_project:
        conditions.append(Memory.related_project == related_project)

    query = (
        select(Memory)
        .where(and_(*conditions))
        .order_by(Memory.confirmed_at.desc(), Memory.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def confirm_memory(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> Memory:
    """确认单条候选记忆为正式记忆。

    操作：
    1. 验证记忆存在且状态为 candidate
    2. 更新状态为 confirmed，记录确认人和时间
    3. 返回更新后的记忆
    """
    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
        for_update=True,
    )
    if not memory:
        raise MemoryAccessDenied("记忆不存在或无权访问")
    if memory.status != "candidate":
        raise ValueError(f"记忆状态为 {memory.status}，只有候选记忆可以确认")
    if memory.confidence < 0.3:
        raise ValueError("置信度过低（< 0.3），请先检查或编辑后再确认")
    await _require_current_accessible_evidence(
        db,
        memory_id=memory.id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )

    now = datetime.now(timezone.utc)
    memory.status = "confirmed"
    memory.confirmed_by = user_id
    memory.confirmed_at = now
    memory.updated_at = now

    await db.commit()
    logger.info("memory_confirmed memory=%s user=%s", memory_id, user_id)
    return memory


async def batch_confirm_memories(
    db: AsyncSession,
    *,
    memory_ids: list[UUID],
    organization_id: UUID,
    user_id: UUID,
    role,
) -> dict:
    """批量确认候选记忆。

    返回：{"confirmed": int, "skipped": int, "errors": list[str]}
    """
    confirmed = 0
    skipped = 0
    errors = []

    for mid in memory_ids:
        try:
            await confirm_memory(
                db,
                memory_id=mid,
                organization_id=organization_id,
                user_id=user_id,
                role=role,
            )
            confirmed += 1
        except (MemoryAccessDenied, ValueError) as e:
            skipped += 1
            errors.append(f"{mid}: {e}")

    return {"confirmed": confirmed, "skipped": skipped, "errors": errors}


async def reject_memory(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
    reason: str = "用户拒绝",
) -> Memory:
    """拒绝候选记忆（标记为 revoked）。"""
    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
        for_update=True,
    )
    if not memory:
        raise MemoryAccessDenied("记忆不存在或无权访问")
    if memory.status != "candidate":
        raise ValueError(f"记忆状态为 {memory.status}，只能拒绝候选记忆")

    now = datetime.now(timezone.utc)
    memory.status = "revoked"
    memory.metadata_ = {
        **(memory.metadata_ or {}),
        "rejection_reason": reason,
        "rejected_at": now.isoformat(),
    }
    memory.updated_at = now

    await db.commit()
    logger.info("memory_rejected memory=%s reason=%s", memory_id, reason)
    return memory


async def expire_memory(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> Memory:
    """标记记忆为过期（deadline 已过或内容已失效）。"""
    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
        for_update=True,
    )
    if not memory:
        raise MemoryAccessDenied("记忆不存在或无权访问")
    if memory.status not in ("candidate", "confirmed"):
        raise ValueError(f"记忆状态为 {memory.status}，无法标记过期")

    now = datetime.now(timezone.utc)
    memory.status = "expired"
    memory.updated_at = now

    await db.commit()
    logger.info("memory_expired memory=%s", memory_id)
    return memory


async def get_memory_stats(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> dict:
    """获取记忆统计信息。"""
    base = memory_access_condition(organization_id, user_id, role)

    total = (await db.execute(
        select(func.count(Memory.id)).where(base)
    )).scalar() or 0

    by_status = {}
    for status in ("candidate", "confirmed", "expired", "revoked"):
        count = (await db.execute(
            select(func.count(Memory.id)).where(
                base,
                Memory.status == status,
            )
        )).scalar() or 0
        by_status[status] = count

    by_type = {}
    for mem_type in ("person", "organization", "project", "event", "fact",
                      "promise", "decision", "risk", "opportunity", "action"):
        count = (await db.execute(
            select(func.count(Memory.id)).where(
                base,
                Memory.memory_type == mem_type,
                Memory.status == "confirmed",
            )
        )).scalar() or 0
        by_type[mem_type] = count

    # AI 自动确认的记忆数量（metadata_.auto_confirmed = true）
    auto_confirmed = (await db.execute(
        select(func.count(Memory.id)).where(
            base,
            Memory.status == "confirmed",
            Memory.metadata_["auto_confirmed"].as_boolean() == True,  # noqa: E712
        )
    )).scalar() or 0

    return {
        "total": total,
        "by_status": by_status,
        "by_type": by_type,
        "auto_confirmed_count": auto_confirmed,
    }


async def get_memory_with_relations(
    db: AsyncSession,
    *,
    memory_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role,
) -> dict | None:
    """获取单条记忆及其所有关联关系。"""
    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
    )
    if not memory:
        return None

    accessible_ids = select(Memory.id).where(
        memory_access_condition(organization_id, user_id, role)
    )

    # 查询出向关系
    outgoing_result = await db.execute(
        select(MemoryRelation).where(
            MemoryRelation.source_memory_id == memory_id,
            MemoryRelation.target_memory_id.in_(accessible_ids),
        )
    )
    outgoing = outgoing_result.scalars().all()

    # 查询入向关系
    incoming_result = await db.execute(
        select(MemoryRelation).where(
            MemoryRelation.target_memory_id == memory_id,
            MemoryRelation.source_memory_id.in_(accessible_ids),
        )
    )
    incoming = incoming_result.scalars().all()

    return {
        "memory": memory,
        "outgoing_relations": [
            {
                "relation_type": r.relation_type,
                "confidence": r.confidence,
                "evidence": r.evidence,
                "target_memory_id": str(r.target_memory_id),
            }
            for r in outgoing
        ],
        "incoming_relations": [
            {
                "relation_type": r.relation_type,
                "confidence": r.confidence,
                "evidence": r.evidence,
                "source_memory_id": str(r.source_memory_id),
            }
            for r in incoming
        ],
    }
