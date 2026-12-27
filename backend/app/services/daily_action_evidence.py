"""Current-access validation for Stage C action evidence."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.daily_action import DailyActionEvidence
from app.models.document import Document
from app.models.memory import Memory, MemoryEvidence
from app.services.document_access import document_access_condition
from app.services.memory_confirmation_service import (
    _evidence_matches_current_document,
)


@dataclass(frozen=True)
class VisibleActionEvidence:
    memory_id: UUID
    memory_evidence_id: UUID
    document_id: UUID
    document_title: str
    source_quote: str
    document_version: int
    index_generation: UUID | None
    open_target: str


@dataclass(frozen=True)
class ActionEvidenceState:
    items: tuple[VisibleActionEvidence, ...]
    expected_count: int
    current_complete: bool
    reason: str | None
    # Only for aggregate completed-history counts, never execution or old quotes.
    history_complete: bool = False


async def load_action_evidence_states(
    db: AsyncSession,
    *,
    action_ids: list[UUID],
    organization_id: UUID,
    user_id: UUID,
    role,
) -> dict[UUID, ActionEvidenceState]:
    if not action_ids:
        return {}

    all_links = (
        await db.execute(
            select(DailyActionEvidence.action_id, DailyActionEvidence.id).where(
                DailyActionEvidence.action_id.in_(action_ids)
            )
        )
    ).all()
    expected: dict[UUID, int] = {action_id: 0 for action_id in action_ids}
    for action_id, _link_id in all_links:
        expected[action_id] = expected.get(action_id, 0) + 1

    rows = (
        await db.execute(
            select(DailyActionEvidence, MemoryEvidence, Memory, Document)
            .join(
                MemoryEvidence,
                MemoryEvidence.id == DailyActionEvidence.memory_evidence_id,
            )
            .join(Memory, Memory.id == DailyActionEvidence.memory_id)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                DailyActionEvidence.action_id.in_(action_ids),
                Memory.status == "confirmed",
                Memory.organization_id == organization_id,
                Document.deleted_at.is_(None),
                document_access_condition(organization_id, user_id, role),
            )
            .order_by(DailyActionEvidence.action_id, DailyActionEvidence.id)
        )
    ).all()
    visible: dict[UUID, list[VisibleActionEvidence]] = {
        action_id: [] for action_id in action_ids
    }
    historical_counts: dict[UUID, int] = {}
    for link, evidence, _memory, document in rows:
        if not bool((document.tags or {}).get("evidence_invalidated")):
            historical_counts[link.action_id] = historical_counts.get(link.action_id, 0) + 1
        if not _evidence_matches_current_document(evidence, document):
            continue
        visible[link.action_id].append(
            VisibleActionEvidence(
                memory_id=link.memory_id,
                memory_evidence_id=evidence.id,
                document_id=document.id,
                document_title=document.title,
                source_quote=evidence.source_quote,
                document_version=evidence.document_version,
                index_generation=evidence.index_generation,
                open_target=f"/knowledge?document={document.id}",
            )
        )

    states = {}
    for action_id in action_ids:
        items = tuple(visible.get(action_id, ()))
        expected_count = expected.get(action_id, 0)
        if expected_count == 0:
            reason = "legacy_unverifiable"
        elif len(items) != expected_count:
            reason = "evidence_revoked_or_stale"
        else:
            reason = None
        states[action_id] = ActionEvidenceState(
            items=items,
            expected_count=expected_count,
            current_complete=reason is None,
            reason=reason,
            history_complete=expected_count > 0 and historical_counts.get(action_id, 0) == expected_count,
        )
    return states
