"""Load evidence-backed Stage C candidates without making AI or network calls."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.memory import Memory, MemoryEvidence, MemoryRelation
from app.services.document_access import document_access_condition
from app.services.memory_access import memory_access_condition
from app.services.memory_confirmation_service import (
    _evidence_matches_current_document,
)


@dataclass(frozen=True)
class DailyActionEvidenceContext:
    evidence_id: UUID
    memory_id: UUID
    document_id: UUID
    document_title: str
    document_version: int
    index_generation: UUID | None
    source_quote: str
    quote_start: int
    quote_end: int


@dataclass(frozen=True)
class DailyActionCandidate:
    source_key: str
    action_type: str
    title: str
    description: str | None
    memory_ids: tuple[UUID, ...]
    evidence: tuple[DailyActionEvidenceContext, ...]
    deadline: datetime | None
    related_project: str | None
    related_goal: str | None
    provider_confidence: float
    uncertainty_reason: str | None
    is_conflict: bool


_ACTION_TYPE_BY_MEMORY_TYPE = {
    "action": "stale_project",
    "promise": "deadline",
    "risk": "risk",
    "decision": "decision",
    "opportunity": "opportunity",
    "project": "stale_project",
}


def canonical_action_source_key(kind: str, memory_ids: tuple[UUID, ...]) -> str:
    canonical_ids = ":".join(sorted(str(memory_id) for memory_id in memory_ids))
    return sha256(f"stage-c:{kind}:{canonical_ids}".encode("utf-8")).hexdigest()


def _evidence_context(
    evidence: MemoryEvidence,
    document: Document,
) -> DailyActionEvidenceContext:
    return DailyActionEvidenceContext(
        evidence_id=evidence.id,
        memory_id=evidence.memory_id,
        document_id=document.id,
        document_title=document.title,
        document_version=evidence.document_version,
        index_generation=evidence.index_generation,
        source_quote=evidence.source_quote,
        quote_start=evidence.quote_start,
        quote_end=evidence.quote_end,
    )


def _normal_candidate(
    memory: Memory,
    evidence: tuple[DailyActionEvidenceContext, ...],
) -> DailyActionCandidate:
    action_type = _ACTION_TYPE_BY_MEMORY_TYPE.get(memory.memory_type, "action")
    return DailyActionCandidate(
        source_key=canonical_action_source_key(action_type, (memory.id,)),
        action_type=action_type,
        title=memory.title,
        description=memory.content,
        memory_ids=(memory.id,),
        evidence=evidence,
        deadline=memory.deadline,
        related_project=memory.related_project,
        related_goal=memory.related_goal,
        provider_confidence=float(memory.confidence or 0.0),
        uncertainty_reason=None,
        is_conflict=False,
    )


def _conflict_candidate(
    first: Memory,
    second: Memory,
    evidence_by_memory: dict[UUID, tuple[DailyActionEvidenceContext, ...]],
) -> DailyActionCandidate:
    ordered = tuple(sorted((first, second), key=lambda memory: str(memory.id)))
    memory_ids = tuple(memory.id for memory in ordered)
    evidence = tuple(
        item
        for memory in ordered
        for item in evidence_by_memory.get(memory.id, ())
    )
    deadlines = [memory.deadline for memory in ordered if memory.deadline]
    return DailyActionCandidate(
        source_key=canonical_action_source_key("conflict", memory_ids),
        action_type="decision",
        title=f"需要判断：{ordered[0].title} / {ordered[1].title}",
        description=(
            f"观点一：{ordered[0].content}\n\n观点二：{ordered[1].content}"
        ),
        memory_ids=memory_ids,
        evidence=evidence,
        deadline=min(deadlines) if deadlines else None,
        related_project=ordered[0].related_project or ordered[1].related_project,
        related_goal=ordered[0].related_goal or ordered[1].related_goal,
        provider_confidence=min(float(memory.confidence or 0.0) for memory in ordered),
        uncertainty_reason="Confirmed memories conflict and requires user judgment",
        is_conflict=True,
    )


async def load_daily_action_candidates(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role,
    limit: int = 200,
) -> list[DailyActionCandidate]:
    """Return confirmed candidates whose canonical evidence is current and visible."""

    bounded_limit = max(1, min(limit, 200))
    memories = list(
        (
            await db.execute(
                select(Memory)
                .where(
                    Memory.status == "confirmed",
                    memory_access_condition(organization_id, user_id, role),
                )
                .order_by(Memory.deadline.asc().nullslast(), Memory.id.asc())
                .limit(bounded_limit)
            )
        )
        .scalars()
        .all()
    )
    if not memories:
        return []

    requested_ids = {memory.id for memory in memories}
    evidence_rows = (
        await db.execute(
            select(MemoryEvidence, Document)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                MemoryEvidence.memory_id.in_(requested_ids),
                Document.deleted_at.is_(None),
                document_access_condition(organization_id, user_id, role),
            )
            .order_by(MemoryEvidence.memory_id.asc(), MemoryEvidence.id.asc())
        )
    ).all()
    evidence_by_memory: dict[UUID, list[DailyActionEvidenceContext]] = {}
    for evidence, document in evidence_rows:
        if not _evidence_matches_current_document(evidence, document):
            continue
        evidence_by_memory.setdefault(evidence.memory_id, []).append(
            _evidence_context(evidence, document)
        )

    eligible = {
        memory.id: memory
        for memory in memories
        if evidence_by_memory.get(memory.id)
    }
    eligible_ids = set(eligible)
    if not eligible_ids:
        # Keep the query count stable for callers and tests.
        await db.execute(
            select(MemoryRelation).where(MemoryRelation.id.is_(None))
        )
        return []

    relations = list(
        (
            await db.execute(
                select(MemoryRelation).where(
                    MemoryRelation.relation_type == "contradicts",
                    MemoryRelation.source_memory_id.in_(eligible_ids),
                    MemoryRelation.target_memory_id.in_(eligible_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    frozen_evidence = {
        memory_id: tuple(items) for memory_id, items in evidence_by_memory.items()
    }
    candidates: list[DailyActionCandidate] = []
    conflicted_ids: set[UUID] = set()
    seen_pairs: set[tuple[UUID, UUID]] = set()
    for relation in relations:
        pair = tuple(
            sorted(
                (relation.source_memory_id, relation.target_memory_id),
                key=str,
            )
        )
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        conflicted_ids.update(pair)
        candidates.append(
            _conflict_candidate(
                eligible[pair[0]],
                eligible[pair[1]],
                frozen_evidence,
            )
        )

    for memory_id in sorted(eligible_ids - conflicted_ids, key=str):
        candidates.append(
            _normal_candidate(eligible[memory_id], frozen_evidence[memory_id])
        )
    return sorted(candidates, key=lambda candidate: candidate.source_key)
