"""Server-owned evidence provenance and labelled assumption mutations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision import (
    ASSUMPTION_KINDS,
    ASSUMPTION_STATUSES,
    EVIDENCE_TYPES,
    DecisionAssumption,
    DecisionEvidence,
)
from app.models.document import Document
from app.models.memory import Memory, MemoryEvidence
from app.services.decision_access import can_manage_decision
from app.services.document_access import document_access_condition
from app.services.memory_access import load_accessible_memory, memory_access_condition
from app.services.memory_confirmation_service import (
    _evidence_matches_current_document,
    get_memory_review_contexts,
)


class DecisionEvidenceUnavailable(LookupError):
    """The requested immutable evidence cannot be used by this actor."""


class DecisionEvidenceMutationDenied(PermissionError):
    """The actor or decision state does not permit this mutation."""


class DecisionAssumptionUnavailable(LookupError):
    """The assumption does not belong to the requested decision."""


@dataclass(frozen=True)
class DecisionEvidenceState:
    row: DecisionEvidence
    current: bool
    invalidation_reason: str | None
    source: MemoryEvidence | None
    memory: Memory | None = None
    document: Document | None = None
    has_current_conflict: bool = False


def apply_current_conflict_contexts(
    states: list[DecisionEvidenceState] | tuple[DecisionEvidenceState, ...],
    contexts: dict[UUID, dict],
) -> tuple[DecisionEvidenceState, ...]:
    """Annotate states from already ACL-filtered Stage B conflict contexts."""

    marked: list[DecisionEvidenceState] = []
    for state in states:
        memory_id = getattr(state.memory, "id", None) if state.current else None
        conflicts = contexts.get(memory_id, {}).get("conflicts", [])
        has_current_conflict = any(
            any(item.get("is_current") is True for item in conflict.get("evidence", []))
            for conflict in conflicts
        )
        marked.append(replace(state, has_current_conflict=has_current_conflict))
    return tuple(marked)


async def load_decision_evidence_states(
    db: AsyncSession,
    *,
    rows: list[DecisionEvidence] | tuple[DecisionEvidence, ...],
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> tuple[DecisionEvidenceState, ...]:
    """Load evidence truth, then add current accessible Stage B conflicts."""

    candidate_rows = [
        row
        for row in rows
        if row.provenance_status == "verified"
        and row.detached_at is None
        and row.memory_id is not None
        and row.memory_evidence_id is not None
    ]
    memory_ids = {row.memory_id for row in candidate_rows}
    evidence_ids = {row.memory_evidence_id for row in candidate_rows}

    memories: dict[UUID, Memory] = {}
    sources: dict[tuple[UUID, UUID], tuple[MemoryEvidence, Document]] = {}
    if memory_ids:
        memory_result = await db.execute(
            select(Memory).where(
                Memory.id.in_(memory_ids),
                memory_access_condition(organization_id, user_id, role),
            )
        )
        memories = {item.id: item for item in memory_result.scalars().all()}
    if evidence_ids:
        source_result = await db.execute(
            select(MemoryEvidence, Document)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                MemoryEvidence.id.in_(evidence_ids),
                MemoryEvidence.memory_id.in_(memory_ids),
                Document.deleted_at.is_(None),
                document_access_condition(organization_id, user_id, role),
            )
        )
        sources = {
            (source.memory_id, source.id): (source, document)
            for source, document in source_result.all()
        }

    states: list[DecisionEvidenceState] = []
    for row in rows:
        if row.provenance_status != "verified":
            states.append(
                DecisionEvidenceState(row, False, "legacy_unverified", None)
            )
            continue
        if row.detached_at is not None or not row.memory_id or not row.memory_evidence_id:
            states.append(DecisionEvidenceState(row, False, "evidence_revoked", None))
            continue
        memory = memories.get(row.memory_id)
        if memory is None:
            states.append(DecisionEvidenceState(row, False, "evidence_revoked", None))
            continue
        source_pair = sources.get((row.memory_id, row.memory_evidence_id))
        if source_pair is None:
            states.append(
                DecisionEvidenceState(
                    row, False, "evidence_revoked", None, memory=memory
                )
            )
            continue
        source, document = source_pair
        current = memory.status == "confirmed" and _evidence_matches_current_document(
            source, document
        )
        states.append(
            DecisionEvidenceState(
                row=row,
                current=current,
                invalidation_reason=None if current else "evidence_stale",
                source=source if current else None,
                memory=memory if current else None,
                document=document if current else None,
            )
        )
    current_memory_ids = list(
        {
            state.memory.id
            for state in states
            if state.current and state.memory is not None
        }
    )
    contexts = await get_memory_review_contexts(
        db,
        memory_ids=current_memory_ids,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    return apply_current_conflict_contexts(states, contexts)


def _membership_role(membership: Any) -> Any:
    return getattr(membership, "role", membership)


def _validate_actor_scope(*, decision: Any, actor: Any, membership: Any) -> None:
    actor_id = getattr(actor, "id", None)
    if actor_id is None:
        raise DecisionEvidenceMutationDenied("缺少已认证用户")
    if str(getattr(membership, "user_id", actor_id)) != str(actor_id):
        raise DecisionEvidenceMutationDenied("组织成员身份与当前用户不一致")
    if str(getattr(membership, "organization_id", "")) != str(
        getattr(decision, "organization_id", "")
    ):
        raise DecisionEvidenceMutationDenied("决策不属于当前组织")
    if not can_manage_decision(decision, actor_id, _membership_role(membership)):
        raise DecisionEvidenceMutationDenied("无权修改此决策")
    if getattr(decision, "status", None) == "archived":
        raise DecisionEvidenceMutationDenied("已归档决策不可修改")


async def _load_exact_source(
    db: AsyncSession,
    *,
    memory_id: UUID,
    memory_evidence_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> tuple[MemoryEvidence, Document] | None:
    result = await db.execute(
        select(MemoryEvidence, Document)
        .join(Document, Document.id == MemoryEvidence.document_id)
        .where(
            MemoryEvidence.id == memory_evidence_id,
            MemoryEvidence.memory_id == memory_id,
            Document.deleted_at.is_(None),
            document_access_condition(organization_id, user_id, role),
        )
    )
    return result.one_or_none()


async def attach_verified_evidence(
    db: AsyncSession,
    *,
    decision: Any,
    memory_id: UUID,
    memory_evidence_id: UUID,
    stance: str,
    note: str | None = None,
    actor: Any,
    membership: Any,
) -> DecisionEvidence:
    """Attach one current immutable Stage B source without trusting client text."""

    _validate_actor_scope(decision=decision, actor=actor, membership=membership)
    if stance not in EVIDENCE_TYPES:
        raise ValueError("不支持的证据立场")
    if note is not None and len(note) > 2000:
        raise ValueError("证据备注不能超过 2000 字")

    organization_id = decision.organization_id
    user_id = actor.id
    role = _membership_role(membership)
    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=memory_id,
        user_id=user_id,
        role=role,
    )
    if memory is None or memory.status != "confirmed":
        raise DecisionEvidenceUnavailable("记忆不存在、未确认或无权访问")

    source_pair = await _load_exact_source(
        db,
        memory_id=memory_id,
        memory_evidence_id=memory_evidence_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    if source_pair is None:
        raise DecisionEvidenceUnavailable("证据不存在或无权访问")
    source, document = source_pair
    if not _evidence_matches_current_document(source, document):
        raise DecisionEvidenceUnavailable("证据已过期，请重新提取")

    row = DecisionEvidence(
        decision_id=decision.id,
        evidence_type=stance,
        title=memory.title,
        content=memory.content,
        source_quote=source.source_quote,
        memory_id=memory.id,
        memory_evidence_id=source.id,
        source_memory_id_snapshot=memory.id,
        source_memory_evidence_id_snapshot=source.id,
        document_id=source.document_id,
        confidence=memory.confidence,
        provenance_status="verified",
        note=note,
        created_by=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def load_current_decision_evidence(
    db: AsyncSession,
    *,
    row: DecisionEvidence,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> DecisionEvidenceState:
    """Revalidate access and freshness; cached row text is never a fallback."""

    if row.provenance_status != "verified":
        return DecisionEvidenceState(
            row=row,
            current=False,
            invalidation_reason="legacy_unverified",
            source=None,
        )
    if row.detached_at is not None or not row.memory_id or not row.memory_evidence_id:
        return DecisionEvidenceState(
            row=row,
            current=False,
            invalidation_reason="evidence_revoked",
            source=None,
        )

    memory = await load_accessible_memory(
        db,
        organization_id=organization_id,
        memory_id=row.memory_id,
        user_id=user_id,
        role=role,
    )
    if memory is None:
        return DecisionEvidenceState(
            row=row,
            current=False,
            invalidation_reason="evidence_revoked",
            source=None,
        )

    source_pair = await _load_exact_source(
        db,
        memory_id=row.memory_id,
        memory_evidence_id=row.memory_evidence_id,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    if source_pair is None:
        return DecisionEvidenceState(
            row=row,
            current=False,
            invalidation_reason="evidence_revoked",
            source=None,
            memory=memory,
        )
    source, document = source_pair
    current = memory.status == "confirmed" and _evidence_matches_current_document(
        source, document
    )
    return DecisionEvidenceState(
        row=row,
        current=current,
        invalidation_reason=None if current else "evidence_stale",
        source=source if current else None,
        memory=memory if current else None,
        document=document if current else None,
    )


def serialize_decision_evidence(state: DecisionEvidenceState) -> dict[str, Any]:
    """Return a fail-closed evidence payload safe for the current caller."""

    row = state.row
    base: dict[str, Any] = {
        "id": row.id,
        "stance": row.evidence_type,
        "provenance_status": row.provenance_status,
        "current": state.current,
        "invalidation_reason": state.invalidation_reason,
        "note": row.note,
        "created_at": row.created_at,
    }
    if state.current and state.source and state.document and state.memory:
        base.update(
            {
                "title": state.memory.title,
                "content": state.memory.content,
                "memory_id": state.memory.id,
                "memory_evidence_id": state.source.id,
                "document_id": state.document.id,
                "document_title": state.document.title,
                "document_version": state.source.document_version,
                "index_generation": state.source.index_generation,
                "source_quote": state.source.source_quote,
                "open_target": f"/knowledge?document={state.document.id}",
            }
        )
        return base

    if state.invalidation_reason == "legacy_unverified":
        base.update(
            {
                "title": row.title,
                "content": row.content,
                "memory_id": None,
                "memory_evidence_id": None,
                "document_id": None,
                "document_title": None,
                "document_version": None,
                "index_generation": None,
                "source_quote": None,
                "open_target": None,
            }
        )
        return base

    title = (
        "来源已过期"
        if state.invalidation_reason == "evidence_stale"
        else "来源已不可访问"
    )
    base.update(
        {
            "title": title,
            "content": None,
            "memory_id": None,
            "memory_evidence_id": None,
            "document_id": None,
            "document_title": None,
            "document_version": None,
            "index_generation": None,
            "source_quote": None,
            "open_target": None,
        }
    )
    return base


async def add_assumption(
    db: AsyncSession,
    *,
    decision: Any,
    command: Any,
    actor: Any,
) -> DecisionAssumption:
    if decision.status == "archived":
        raise DecisionEvidenceMutationDenied("已归档决策不可修改")
    if command.kind not in ASSUMPTION_KINDS:
        raise ValueError("不支持的假设类型")
    content = command.content.strip()
    if not content or len(content) > 5000:
        raise ValueError("假设内容长度无效")
    row = DecisionAssumption(
        decision_id=decision.id,
        kind=command.kind,
        content=content,
        status="open",
        review_due_at=command.review_due_at,
        created_by=actor.id,
    )
    db.add(row)
    await db.flush()
    return row


async def resolve_assumption(
    db: AsyncSession,
    *,
    decision: Any,
    assumption_id: UUID,
    command: Any,
    actor: Any,
    membership: Any,
) -> DecisionAssumption:
    if decision.status == "archived":
        raise DecisionEvidenceMutationDenied("已归档决策不可修改")
    if command.status not in set(ASSUMPTION_STATUSES) - {"open"}:
        raise ValueError("不支持的假设状态")
    result = await db.execute(
        select(DecisionAssumption)
        .where(
            DecisionAssumption.id == assumption_id,
            DecisionAssumption.decision_id == decision.id,
        )
        .with_for_update()
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise DecisionAssumptionUnavailable("假设不存在")
    if command.resolution_evidence_id is not None:
        evidence_result = await db.execute(
            select(DecisionEvidence)
            .where(
                DecisionEvidence.id == command.resolution_evidence_id,
                DecisionEvidence.decision_id == decision.id,
                DecisionEvidence.detached_at.is_(None),
            )
            .with_for_update()
        )
        evidence_row = evidence_result.scalar_one_or_none()
        if evidence_row is None:
            raise DecisionEvidenceUnavailable("结论证据不属于当前决策")
        evidence_state = await load_current_decision_evidence(
            db,
            row=evidence_row,
            organization_id=decision.organization_id,
            user_id=actor.id,
            role=_membership_role(membership),
        )
        if not evidence_state.current:
            raise DecisionEvidenceUnavailable("结论证据已过期或不可访问")
    row.status = command.status
    row.resolution_evidence_id = command.resolution_evidence_id
    row.resolved_by = actor.id
    row.resolved_at = datetime.now(timezone.utc)
    await db.flush()
    return row
