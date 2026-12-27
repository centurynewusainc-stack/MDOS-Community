"""Human-confirmed continuity threads with current-ACL serialization."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from uuid import UUID
from uuid import uuid4

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.audit import KnowledgeAuditEvent
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount, ContinuityThread, ContinuityThreadItem
from app.models.daily_action import DailyAction, DailyActionEvidence
from app.models.decision import Decision, DecisionEvidence
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.memory import Memory, MemoryEvidence
from app.models.organization import OrganizationMember
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.memory_confirmation_service import (
    _evidence_matches_current_document,
)
from app.services.decision_access import decision_access_condition


SOURCE_KINDS = {
    "document", "email", "calendar", "reminder", "memory", "action", "decision"
}
VISIBILITIES = {"private", "organization"}
MAX_CONTINUITY_PAGE_SIZE = 100


@dataclass(frozen=True)
class ContinuityThreadPage:
    items: tuple[ContinuityThread, ...]
    next_cursor: str | None
    page_size: int


@dataclass(frozen=True)
class ContinuityTimelinePage:
    items: tuple[dict[str, Any], ...]
    next_cursor: str | None
    page_size: int


class ContinuityThreadNotFound(LookupError):
    """Thread identifier is absent or outside the caller's current ACL."""


class ContinuityThreadConflict(RuntimeError):
    """The requested mutation conflicts with the current thread state."""


class ContinuityThreadMutationDenied(PermissionError):
    """The current actor cannot perform this local-only mutation."""


def _thread_allowed_user_ids(thread: Any) -> set[str]:
    return {str(value) for value in (getattr(thread, "allowed_user_ids", None) or [])}


def _thread_is_visible(thread: Any, user_id: UUID) -> bool:
    return bool(
        getattr(thread, "visibility", None) == "organization"
        or str(getattr(thread, "created_by", "")) == str(user_id)
        or str(user_id) in _thread_allowed_user_ids(thread)
    )


def _thread_can_mutate(thread: Any, user_id: UUID) -> bool:
    return bool(
        str(getattr(thread, "created_by", "")) == str(user_id)
        or str(user_id) in _thread_allowed_user_ids(thread)
    )


def continuity_thread_access_condition(
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> ColumnElement[bool]:
    """Private thread access never widens merely because an actor is an admin."""

    del role
    return and_(
        ContinuityThread.organization_id == organization_id,
        or_(
            ContinuityThread.visibility == "organization",
            ContinuityThread.created_by == user_id,
            cast(ContinuityThread.allowed_user_ids, JSONB).contains([str(user_id)]),
        ),
    )


def _continuity_document_access_condition(
    organization_id: UUID,
    user_id: UUID,
    *,
    document_id: UUID | None = None,
) -> ColumnElement[bool]:
    """Stage E content remains private even from organization administrators."""

    restrictions: list[ColumnElement[bool]] = [
        Document.organization_id == organization_id,
        or_(
            Document.visibility == "organization",
            Document.uploaded_by == user_id,
            cast(Document.allowed_user_ids, JSONB).contains([str(user_id)]),
        ),
    ]
    if document_id is not None:
        restrictions.append(Document.id == document_id)
    return and_(*restrictions)


def _continuity_document_is_accessible(document: Any, user_id: UUID) -> bool:
    allowed_user_ids = {
        str(value) for value in (getattr(document, "allowed_user_ids", None) or [])
    }
    return bool(
        getattr(document, "visibility", None) == "organization"
        or str(getattr(document, "uploaded_by", "")) == str(user_id)
        or str(user_id) in allowed_user_ids
    )


def _current_document_identity(document: Any) -> tuple[int, str, UUID] | None:
    content = getattr(document, "content", None)
    content_hash = getattr(document, "content_hash", None)
    version = getattr(document, "version", None)
    generation = getattr(document, "active_index_generation", None)
    if (
        not isinstance(content, str)
        or not isinstance(content_hash, str)
        or not isinstance(version, int)
        or version < 1
        or generation is None
        or sha256(content.encode("utf-8")).hexdigest() != content_hash
    ):
        return None
    return version, content_hash, generation


def _item_matches_document_identity(item: Any, document: Any) -> bool:
    identity = _current_document_identity(document)
    return bool(
        identity is not None
        and getattr(item, "document_version", None) == identity[0]
        and getattr(item, "document_content_hash", None) == identity[1]
        and getattr(item, "index_generation", None) == identity[2]
    )


def _items_share_document_identity(left: Any, right: Any) -> bool:
    return bool(
        getattr(left, "document_id", None) == getattr(right, "document_id", None)
        and getattr(left, "document_version", None)
        == getattr(right, "document_version", None)
        and getattr(left, "document_content_hash", None)
        == getattr(right, "document_content_hash", None)
        and getattr(left, "index_generation", None)
        == getattr(right, "index_generation", None)
    )


async def _supersede_pending_reminder_evidence(
    db: AsyncSession,
    *,
    thread: ContinuityThread,
    reminder_item: ContinuityThreadItem,
    actor_id: UUID,
) -> None:
    """Remove only a stale reminder draft basis, preserving unrelated evidence."""

    items = list(
        (
            await db.execute(
                select(ContinuityThreadItem)
                .where(ContinuityThreadItem.thread_id == thread.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not any(item.id == reminder_item.id for item in items):
        items.append(reminder_item)
    stale_items = [
        item
        for item in items
        if item.id == reminder_item.id
        or (
            item.source_kind == "memory"
            and _items_share_document_identity(item, reminder_item)
        )
    ]
    stale_ids = {item.id for item in stale_items}
    remaining_items = [item for item in items if item.id not in stale_ids]
    for item in stale_items:
        await db.delete(item)
        _audit(
            db,
            thread=thread,
            actor_id=actor_id,
            action="continuity_thread.item_removed",
            payload={
                "item_id": str(item.id),
                "source_kind": item.source_kind,
                "reason": "candidate_superseded",
            },
        )

    archived = not remaining_items
    if archived:
        thread.status = "archived"
        thread.archived_at = datetime.now(timezone.utc)
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.candidate_superseded",
        payload={
            "source_kind": "reminder",
            "thread_archived": archived,
            "removed_item_count": len(stale_items),
        },
    )


async def load_visible_continuity_thread(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    for_update: bool = False,
) -> ContinuityThread | None:
    statement = select(ContinuityThread).where(
        ContinuityThread.id == thread_id,
        continuity_thread_access_condition(organization_id, user_id, role),
    )
    if for_update:
        statement = statement.with_for_update()
    row = (await db.execute(statement)).scalar_one_or_none()
    if row is None:
        return None
    if row.organization_id != organization_id or not _thread_is_visible(row, user_id):
        return None
    return row


def _audit(
    db: AsyncSession,
    *,
    thread: ContinuityThread,
    actor_id: UUID,
    action: str,
    payload: dict[str, Any] | None = None,
) -> None:
    db.add(
        KnowledgeAuditEvent(
            organization_id=thread.organization_id,
            document_id=None,
            actor_id=actor_id,
            action=action,
            detail=None,
            payload={"thread_id": str(thread.id), **(payload or {})},
        )
    )


async def create_continuity_candidate(
    db: AsyncSession,
    *,
    organization_id: UUID,
    creator_id: UUID,
    title: str,
    project_id: UUID | None,
) -> ContinuityThread:
    clean_title = " ".join(str(title or "").split())
    if not clean_title or len(clean_title) > 500:
        raise ValueError("invalid_continuity_thread_title")
    membership = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == creator_id,
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if (
        membership is None
        or str(getattr(membership, "organization_id", organization_id))
        != str(organization_id)
        or str(getattr(membership, "user_id", "")) != str(creator_id)
    ):
        raise ContinuityThreadMutationDenied("continuity_member_required")
    row = ContinuityThread(
        organization_id=organization_id,
        created_by=creator_id,
        title=clean_title,
        project_id=project_id,
        status="candidate",
        visibility="private",
        allowed_user_ids=[],
        confirmed_at=None,
        confirmed_by=None,
    )
    db.add(row)
    await db.flush()
    _audit(
        db,
        thread=row,
        actor_id=creator_id,
        action="continuity_thread.candidate_created",
    )
    await db.commit()
    return row


def continuity_candidate_key(
    *,
    creator_id: UUID,
    source_kind: str,
    source_record_id: UUID,
    document_identity: tuple[int, str, UUID] | None = None,
) -> str:
    """Return a stable per-owner source identity independent of AI wording."""

    identity = f"{creator_id}\n{source_kind}\n{source_record_id}"
    if source_kind == "reminder" and document_identity is not None:
        identity += "\n" + "\n".join(str(value) for value in document_identity)
    return sha256(identity.encode("utf-8")).hexdigest()


async def ensure_analysis_continuity_candidate(
    db: AsyncSession,
    *,
    organization_id: UUID,
    creator_id: UUID,
    title: str,
    source_kind: str,
    source_record_id: UUID,
    document: Document,
    occurred_at: datetime | None,
    memories: tuple[Memory, ...],
) -> ContinuityThread | None:
    """Idempotently match AI output to a private candidate in caller transaction."""

    identity = _current_document_identity(document)
    if not memories or identity is None:
        return None
    key = continuity_candidate_key(
        creator_id=creator_id,
        source_kind=source_kind,
        source_record_id=source_record_id,
        document_identity=identity,
    )
    membership = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == creator_id,
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if membership is None:
        raise ContinuityThreadMutationDenied("continuity_member_required")

    # Reminder content generations are distinct candidate evidence identities.
    # Supersede stale pending rows, but retain confirmed history unchanged.
    if source_kind == "reminder":
        pair = (
            await db.execute(
                select(ContinuityThread, ContinuityThreadItem)
                .join(
                    ContinuityThreadItem,
                    ContinuityThreadItem.thread_id == ContinuityThread.id,
                )
                .where(
                    ContinuityThread.organization_id == organization_id,
                    ContinuityThread.created_by == creator_id,
                    ContinuityThread.status == "candidate",
                    ContinuityThreadItem.source_kind == "reminder",
                    ContinuityThreadItem.source_record_id == source_record_id,
                )
                .order_by(ContinuityThread.created_at.desc(), ContinuityThread.id.asc())
                .limit(1)
                .with_for_update(of=(ContinuityThread, ContinuityThreadItem))
            )
        ).one_or_none()
        thread = None
        if pair is not None:
            pending_thread, pending_item = pair
            if _item_matches_document_identity(pending_item, document):
                thread = pending_thread
            else:
                await _supersede_pending_reminder_evidence(
                    db,
                    thread=pending_thread,
                    actor_id=creator_id,
                    reminder_item=pending_item,
                )
        if thread is None:
            confirmed_pair = (
                await db.execute(
                    select(ContinuityThread, ContinuityThreadItem)
                    .join(
                        ContinuityThreadItem,
                        ContinuityThreadItem.thread_id == ContinuityThread.id,
                    )
                    .where(
                        ContinuityThread.organization_id == organization_id,
                        ContinuityThread.created_by == creator_id,
                        ContinuityThread.status == "confirmed",
                        ContinuityThreadItem.source_kind == "reminder",
                        ContinuityThreadItem.source_record_id == source_record_id,
                    )
                    .order_by(
                        ContinuityThread.confirmed_at.desc().nullslast(),
                        ContinuityThread.id.asc(),
                    )
                    .limit(1)
                    .with_for_update(of=(ContinuityThread, ContinuityThreadItem))
                )
            ).one_or_none()
            if confirmed_pair is not None and _item_matches_document_identity(
                confirmed_pair[1], document
            ):
                return None
    else:
        # Repeated analysis first follows its existing item. A different source
        # can then match the same candidate through a shared candidate Memory.
        thread = (
            await db.execute(
                select(ContinuityThread)
                .join(
                    ContinuityThreadItem,
                    ContinuityThreadItem.thread_id == ContinuityThread.id,
                )
                .where(
                    ContinuityThread.organization_id == organization_id,
                    ContinuityThread.created_by == creator_id,
                    ContinuityThreadItem.source_kind == source_kind,
                    ContinuityThreadItem.source_record_id == source_record_id,
                )
                .order_by(ContinuityThread.created_at.asc(), ContinuityThread.id.asc())
                .limit(1)
                .with_for_update(of=ContinuityThread)
            )
        ).scalar_one_or_none()
        if thread is not None and thread.status != "candidate":
            return None

    if thread is None:
        memory_ids = tuple(memory.id for memory in memories)
        thread = (
            await db.execute(
                select(ContinuityThread)
                .join(
                    ContinuityThreadItem,
                    ContinuityThreadItem.thread_id == ContinuityThread.id,
                )
                .where(
                    ContinuityThread.organization_id == organization_id,
                    ContinuityThread.created_by == creator_id,
                    ContinuityThread.status == "candidate",
                    ContinuityThreadItem.source_kind == "memory",
                    ContinuityThreadItem.source_record_id.in_(memory_ids),
                )
                .order_by(ContinuityThread.created_at.asc(), ContinuityThread.id.asc())
                .limit(1)
                .with_for_update(of=ContinuityThread)
            )
        ).scalar_one_or_none()

    inserted_id = None
    if thread is None:
        inserted_id = (
            await db.execute(
                pg_insert(ContinuityThread.__table__)
                .values(
                    id=uuid4(),
                    organization_id=organization_id,
                    created_by=creator_id,
                    title=" ".join(title.split())[:500] or "Continuity candidate",
                    canonical_key=key,
                    project_id=None,
                    status="candidate",
                    visibility="private",
                    allowed_user_ids=[],
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        ContinuityThread.organization_id,
                        ContinuityThread.canonical_key,
                    ],
                    index_where=ContinuityThread.canonical_key.is_not(None),
                )
                .returning(ContinuityThread.__table__.c.id)
            )
        ).scalar_one_or_none()
        thread = (
            await db.execute(
                select(ContinuityThread)
                .where(
                    ContinuityThread.organization_id == organization_id,
                    ContinuityThread.canonical_key == key,
                )
                .with_for_update()
            )
        ).scalar_one()
        if thread.status != "candidate" or str(thread.created_by) != str(creator_id):
            return None

    if inserted_id is not None:
        _audit(
            db,
            thread=thread,
            actor_id=creator_id,
            action="continuity_thread.candidate_created",
            payload={"analysis_generated": True},
        )

    source_rows = [(source_kind, source_record_id)] + [
        ("memory", memory.id) for memory in memories
    ]
    for item_kind, item_source_id in source_rows:
        item_id = uuid4()
        inserted_item_id = (
            await db.execute(
                pg_insert(ContinuityThreadItem.__table__)
                .values(
                    id=item_id,
                    thread_id=thread.id,
                    source_kind=item_kind,
                    source_record_id=item_source_id,
                    document_id=document.id,
                    document_version=identity[0],
                    document_content_hash=identity[1],
                    index_generation=identity[2],
                    occurred_at=occurred_at,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        ContinuityThreadItem.thread_id,
                        ContinuityThreadItem.source_kind,
                        ContinuityThreadItem.source_record_id,
                    ]
                )
                .returning(ContinuityThreadItem.__table__.c.id)
            )
        ).scalar_one_or_none()
        if inserted_item_id is not None:
            _audit(
                db,
                thread=thread,
                actor_id=creator_id,
                action="continuity_thread.item_added",
                payload={
                    "item_id": str(inserted_item_id),
                    "source_kind": item_kind,
                    "analysis_generated": True,
                },
            )
    return thread


async def _lock_mutable_thread(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
) -> ContinuityThread:
    thread = await load_visible_continuity_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        user_id=actor_id,
        role=role,
        for_update=True,
    )
    if thread is None:
        raise ContinuityThreadNotFound("continuity_thread_not_found")
    if not _thread_can_mutate(thread, actor_id):
        raise ContinuityThreadMutationDenied("continuity_thread_mutation_denied")
    return thread


async def confirm_continuity_thread(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
) -> ContinuityThread:
    thread = await _lock_mutable_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        actor_id=actor_id,
        role=role,
    )
    if thread.status != "candidate":
        raise ContinuityThreadConflict("continuity_thread_not_candidate")
    now = datetime.now(timezone.utc)
    thread.status = "confirmed"
    thread.confirmed_at = now
    thread.confirmed_by = actor_id
    thread.archived_at = None
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.confirmed",
    )
    await db.commit()
    return thread


async def reject_continuity_thread(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
) -> ContinuityThread:
    thread = await _lock_mutable_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        actor_id=actor_id,
        role=role,
    )
    if thread.status != "candidate":
        raise ContinuityThreadConflict("continuity_thread_not_candidate")
    thread.status = "archived"
    thread.archived_at = datetime.now(timezone.utc)
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.rejected",
    )
    await db.commit()
    return thread


async def update_continuity_thread_access(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
    visibility: str,
    allowed_user_ids: tuple[UUID, ...],
) -> ContinuityThread:
    if visibility not in VISIBILITIES:
        raise ValueError("invalid_continuity_visibility")
    thread = await _lock_mutable_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        actor_id=actor_id,
        role=role,
    )
    if str(thread.created_by) != str(actor_id):
        raise ContinuityThreadMutationDenied("continuity_thread_share_denied")
    requested = set(allowed_user_ids)
    if actor_id in requested:
        requested.remove(actor_id)
    members = set(
        (
            await db.execute(
                select(OrganizationMember.user_id).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id.in_(requested),
                )
            )
        )
        .scalars()
        .all()
    )
    if members != requested:
        raise ContinuityThreadMutationDenied("continuity_share_member_required")
    thread.visibility = visibility
    thread.allowed_user_ids = sorted(str(value) for value in requested)
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.access_updated",
        payload={
            "visibility": visibility,
            "allowed_user_count": len(requested),
        },
    )
    await db.commit()
    return thread


async def _load_source_document(
    db: AsyncSession,
    *,
    source_kind: str,
    source_record_id: UUID,
    document_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> Document | None:
    doc_condition = _continuity_document_access_condition(
        organization_id, user_id, document_id=document_id
    )
    if source_kind == "document":
        if source_record_id != document_id:
            return None
        return (
            await db.execute(
                select(Document).where(
                    Document.id == document_id,
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        ).scalar_one_or_none()
    if source_kind == "email":
        return (
            await db.execute(
                select(Document)
                .join(EmailMessage, EmailMessage.document_id == Document.id)
                .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
                .join(
                    ContinuityAccount,
                    EmailSource.continuity_account_id == ContinuityAccount.id,
                )
                .where(
                    EmailMessage.id == source_record_id,
                    EmailMessage.document_id == document_id,
                    EmailMessage.is_deleted.is_(False),
                    EmailMessage.content_status == "available",
                    EmailSource.organization_id == organization_id,
                    EmailSource.created_by == user_id,
                    EmailSource.status == "connected",
                    EmailSource.sync_enabled.is_(True),
                    ContinuityAccount.organization_id == organization_id,
                    ContinuityAccount.created_by == user_id,
                    ContinuityAccount.status == "connected",
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        ).scalar_one_or_none()
    if source_kind == "calendar":
        return (
            await db.execute(
                select(Document)
                .join(CalendarEvent, CalendarEvent.document_id == Document.id)
                .join(
                    CalendarSource,
                    CalendarEvent.calendar_source_id == CalendarSource.id,
                )
                .join(
                    ContinuityAccount,
                    CalendarSource.continuity_account_id == ContinuityAccount.id,
                )
                .where(
                    CalendarEvent.id == source_record_id,
                    CalendarEvent.document_id == document_id,
                    CalendarEvent.is_deleted.is_(False),
                    CalendarEvent.content_status == "available",
                    CalendarSource.organization_id == organization_id,
                    CalendarSource.created_by == user_id,
                    CalendarSource.status == "connected",
                    CalendarSource.sync_enabled.is_(True),
                    ContinuityAccount.organization_id == organization_id,
                    ContinuityAccount.created_by == user_id,
                    ContinuityAccount.status == "connected",
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        ).scalar_one_or_none()
    if source_kind == "reminder":
        tags = cast(Document.tags, JSONB)
        return (
            await db.execute(
                select(Document)
                .join(ReminderItem, ReminderItem.document_id == Document.id)
                .join(
                    ReminderSource,
                    ReminderItem.reminder_source_id == ReminderSource.id,
                )
                .join(
                    ContinuityAccount,
                    ReminderSource.continuity_account_id == ContinuityAccount.id,
                )
                .where(
                    ReminderItem.id == source_record_id,
                    ReminderItem.document_id == document_id,
                    ReminderItem.is_deleted.is_(False),
                    ReminderItem.content_status.in_(("available", "completed")),
                    ReminderItem.source_read_only.is_(True),
                    ReminderSource.organization_id == organization_id,
                    ReminderSource.created_by == user_id,
                    ReminderSource.status == "connected",
                    ReminderSource.sync_enabled.is_(True),
                    ReminderSource.source_read_only.is_(True),
                    ContinuityAccount.organization_id == organization_id,
                    ContinuityAccount.created_by == user_id,
                    ContinuityAccount.status == "connected",
                    Document.deleted_at.is_(None),
                    Document.active_index_generation.is_not(None),
                    Document.content_hash == ReminderItem.content_hash,
                    Document.organization_id == ReminderSource.organization_id,
                    Document.uploaded_by == ReminderSource.created_by,
                    tags.contains({"source_read_only": True}),
                    tags["source_type"].as_string() == "reminder",
                    tags["continuity_account_id"].as_string()
                    == cast(ContinuityAccount.id, String),
                    tags["continuity_source_id"].as_string()
                    == cast(ReminderSource.id, String),
                    tags["source_record_id"].as_string()
                    == cast(ReminderItem.id, String),
                    tags["provider"].as_string() == ContinuityAccount.provider,
                    tags["provider_external_id"].as_string()
                    == ReminderItem.provider_item_id,
                    doc_condition,
                )
            )
        ).scalar_one_or_none()

    if source_kind == "memory":
        statement = (
            select(MemoryEvidence, Document)
            .join(Memory, Memory.id == MemoryEvidence.memory_id)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                Memory.id == source_record_id,
                Memory.organization_id == organization_id,
                MemoryEvidence.document_id == document_id,
                Document.deleted_at.is_(None),
                doc_condition,
            )
        )
    elif source_kind == "action":
        statement = (
            select(MemoryEvidence, Document)
            .join(
                DailyActionEvidence,
                DailyActionEvidence.memory_evidence_id == MemoryEvidence.id,
            )
            .join(DailyAction, DailyAction.id == DailyActionEvidence.action_id)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                DailyAction.id == source_record_id,
                DailyAction.organization_id == organization_id,
                DailyAction.user_id == user_id,
                MemoryEvidence.document_id == document_id,
                Document.deleted_at.is_(None),
                doc_condition,
            )
        )
    elif source_kind == "decision":
        statement = (
            select(MemoryEvidence, Document)
            .join(
                DecisionEvidence,
                DecisionEvidence.memory_evidence_id == MemoryEvidence.id,
            )
            .join(Decision, Decision.id == DecisionEvidence.decision_id)
            .join(Document, Document.id == MemoryEvidence.document_id)
            .where(
                Decision.id == source_record_id,
                Decision.organization_id == organization_id,
                DecisionEvidence.provenance_status == "verified",
                DecisionEvidence.detached_at.is_(None),
                decision_access_condition(
                    organization_id, user_id, role, decision_id=source_record_id
                ),
                MemoryEvidence.document_id == document_id,
                Document.deleted_at.is_(None),
                doc_condition,
            )
        )
    else:
        return None
    pairs = (await db.execute(statement.limit(100))).all()
    for evidence, document in pairs:
        if _evidence_matches_current_document(evidence, document):
            return document
    return None


async def add_continuity_item(
    db: AsyncSession,
    *,
    thread_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
    source_kind: str,
    source_record_id: UUID,
    document_id: UUID,
    occurred_at: datetime | None,
) -> ContinuityThreadItem:
    if source_kind not in SOURCE_KINDS:
        raise ValueError("invalid_continuity_source_kind")
    thread = await _lock_mutable_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        actor_id=actor_id,
        role=role,
    )
    if thread.status == "archived":
        raise ContinuityThreadConflict("continuity_thread_archived")
    document = await _load_source_document(
        db,
        source_kind=source_kind,
        source_record_id=source_record_id,
        document_id=document_id,
        organization_id=organization_id,
        user_id=actor_id,
        role=role,
    )
    if document is None or not _continuity_document_is_accessible(document, actor_id):
        raise ContinuityThreadMutationDenied("continuity_source_unavailable")
    identity = _current_document_identity(document)
    if identity is None:
        raise ContinuityThreadMutationDenied("continuity_source_unavailable")
    existing = (
        await db.execute(
            select(ContinuityThreadItem)
            .where(
                ContinuityThreadItem.thread_id == thread.id,
                ContinuityThreadItem.source_kind == source_kind,
                ContinuityThreadItem.source_record_id == source_record_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.document_id != document_id:
            raise ContinuityThreadConflict("continuity_item_document_mismatch")
        return existing
    item = ContinuityThreadItem(
        thread_id=thread.id,
        source_kind=source_kind,
        source_record_id=source_record_id,
        document_id=document_id,
        document_version=identity[0],
        document_content_hash=identity[1],
        index_generation=identity[2],
        occurred_at=occurred_at,
    )
    try:
        db.add(item)
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ContinuityThreadConflict("continuity_item_exists") from exc
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.item_added",
        payload={"item_id": str(item.id), "source_kind": source_kind},
    )
    await db.commit()
    return item


async def remove_continuity_item(
    db: AsyncSession,
    *,
    thread_id: UUID,
    item_id: UUID,
    organization_id: UUID,
    actor_id: UUID,
    role: Any,
) -> None:
    thread = await _lock_mutable_thread(
        db,
        thread_id=thread_id,
        organization_id=organization_id,
        actor_id=actor_id,
        role=role,
    )
    item = (
        await db.execute(
            select(ContinuityThreadItem)
            .where(
                ContinuityThreadItem.id == item_id,
                ContinuityThreadItem.thread_id == thread.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if item is None:
        raise ContinuityThreadNotFound("continuity_item_not_found")
    await db.delete(item)
    _audit(
        db,
        thread=thread,
        actor_id=actor_id,
        action="continuity_thread.item_removed",
        payload={"item_id": str(item_id), "source_kind": item.source_kind},
    )
    await db.commit()


def _encode_page_cursor(timestamp: datetime | None, row_id: UUID) -> str:
    payload = json.dumps(
        [timestamp.isoformat() if timestamp is not None else None, str(row_id)],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_page_cursor(value: str | None, *, error_code: str) -> tuple[datetime | None, UUID] | None:
    if value is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        timestamp_raw, row_id = json.loads(raw)
        timestamp = datetime.fromisoformat(timestamp_raw) if timestamp_raw else None
        if timestamp is not None and timestamp.tzinfo is None:
            raise ValueError(error_code)
        return timestamp, UUID(row_id)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(error_code) from exc


async def list_visible_continuity_thread_page(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    status: str | None = None,
    search: str | None = None,
    cursor: str | None = None,
    page_size: int = 50,
) -> ContinuityThreadPage:
    if not 1 <= int(page_size) <= MAX_CONTINUITY_PAGE_SIZE:
        raise ValueError("invalid_continuity_thread_page_size")
    clean_search = " ".join((search or "").split()) or None
    if clean_search is not None and len(clean_search) > 100:
        raise ValueError("invalid_continuity_thread_search")
    decoded = _decode_page_cursor(
        cursor, error_code="invalid_continuity_thread_cursor"
    )
    statement = select(ContinuityThread).where(
        continuity_thread_access_condition(organization_id, user_id, role)
    )
    if status is not None:
        statement = statement.where(ContinuityThread.status == status)
    if clean_search is not None:
        statement = statement.where(
            func.lower(ContinuityThread.title).contains(clean_search.lower())
        )
    if decoded is not None:
        updated_at, row_id = decoded
        if updated_at is None:
            statement = statement.where(
                ContinuityThread.updated_at.is_(None),
                ContinuityThread.id > row_id,
            )
        else:
            statement = statement.where(
                or_(
                    ContinuityThread.updated_at < updated_at,
                    ContinuityThread.updated_at.is_(None),
                    and_(
                        ContinuityThread.updated_at == updated_at,
                        ContinuityThread.id > row_id,
                    ),
                )
            )
    rows = list(
        (
            await db.execute(
                statement.order_by(
                    ContinuityThread.updated_at.desc().nullslast(),
                    ContinuityThread.id.asc(),
                ).limit(page_size + 1)
            )
        )
        .scalars()
        .all()
    )
    visible = tuple(
        row
        for row in rows
        if row.organization_id == organization_id and _thread_is_visible(row, user_id)
    )
    page = visible[:page_size]
    return ContinuityThreadPage(
        items=page,
        next_cursor=(
            _encode_page_cursor(page[-1].updated_at, page[-1].id)
            if len(visible) > page_size and page
            else None
        ),
        page_size=page_size,
    )


async def list_visible_continuity_threads(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    status: str | None = None,
) -> tuple[ContinuityThread, ...]:
    """Compatibility wrapper for bounded first-page callers."""

    page = await list_visible_continuity_thread_page(
        db,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        status=status,
        page_size=MAX_CONTINUITY_PAGE_SIZE,
    )
    return page.items


def _timeline_after_cursor(
    cursor: tuple[datetime | None, UUID] | None,
) -> ColumnElement[bool] | None:
    if cursor is None:
        return None
    occurred_at, row_id = cursor
    if occurred_at is None:
        return or_(
            and_(
                ContinuityThreadItem.occurred_at.is_(None),
                ContinuityThreadItem.id > row_id,
            ),
            ContinuityThreadItem.occurred_at.is_not(None),
        )
    return or_(
        ContinuityThreadItem.occurred_at > occurred_at,
        and_(
            ContinuityThreadItem.occurred_at == occurred_at,
            ContinuityThreadItem.id > row_id,
        ),
    )


async def _batch_current_source_keys(
    db: AsyncSession,
    *,
    rows: tuple[tuple[ContinuityThreadItem, Document], ...],
    organization_id: UUID,
    user_id: UUID,
) -> set[tuple[str, UUID, UUID]]:
    """Validate one bounded timeline page with at most one query per kind.

    Sync authorization is intentionally absent: retained evidence remains
    current after ``keep_imported``. Document ACL and immutable identity were
    already checked by the page query before a key reaches this function.
    """

    grouped: dict[str, list[ContinuityThreadItem]] = {}
    current: set[tuple[str, UUID, UUID]] = set()
    for item, _document in rows:
        if item.source_kind == "document":
            if item.source_record_id == item.document_id:
                current.add(("document", item.source_record_id, item.document_id))
            continue
        grouped.setdefault(item.source_kind, []).append(item)

    for source_kind, items in grouped.items():
        source_ids = tuple(item.source_record_id for item in items)
        document_ids = tuple(item.document_id for item in items)
        if source_kind == "email":
            statement = (
                select(EmailMessage.id, EmailMessage.document_id)
                .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
                .where(
                    EmailMessage.id.in_(source_ids),
                    EmailMessage.document_id.in_(document_ids),
                    EmailMessage.is_deleted.is_(False),
                    EmailMessage.content_status == "available",
                    EmailSource.organization_id == organization_id,
                )
            )
            for source_id, document_id in (await db.execute(statement)).all():
                current.add((source_kind, source_id, document_id))
            continue
        if source_kind == "calendar":
            statement = (
                select(CalendarEvent.id, CalendarEvent.document_id)
                .join(
                    CalendarSource,
                    CalendarEvent.calendar_source_id == CalendarSource.id,
                )
                .where(
                    CalendarEvent.id.in_(source_ids),
                    CalendarEvent.document_id.in_(document_ids),
                    CalendarEvent.is_deleted.is_(False),
                    CalendarEvent.content_status == "available",
                    CalendarSource.organization_id == organization_id,
                )
            )
            for source_id, document_id in (await db.execute(statement)).all():
                current.add((source_kind, source_id, document_id))
            continue
        if source_kind == "reminder":
            tags = cast(Document.tags, JSONB)
            statement = (
                select(ReminderItem.id, ReminderItem.document_id)
                .join(
                    ReminderSource,
                    ReminderItem.reminder_source_id == ReminderSource.id,
                )
                .join(
                    ContinuityAccount,
                    ReminderSource.continuity_account_id == ContinuityAccount.id,
                )
                .join(Document, ReminderItem.document_id == Document.id)
                .where(
                    ReminderItem.id.in_(source_ids),
                    ReminderItem.document_id.in_(document_ids),
                    ReminderItem.is_deleted.is_(False),
                    ReminderItem.content_status.in_(("available", "completed")),
                    ReminderItem.source_read_only.is_(True),
                    ReminderSource.organization_id == organization_id,
                    ReminderSource.created_by == user_id,
                    ReminderSource.status == "connected",
                    ReminderSource.sync_enabled.is_(True),
                    ReminderSource.source_read_only.is_(True),
                    ContinuityAccount.organization_id == organization_id,
                    ContinuityAccount.created_by == user_id,
                    ContinuityAccount.status == "connected",
                    Document.deleted_at.is_(None),
                    Document.active_index_generation.is_not(None),
                    Document.content_hash == ReminderItem.content_hash,
                    Document.organization_id == ReminderSource.organization_id,
                    Document.uploaded_by == ReminderSource.created_by,
                    tags.contains({"source_read_only": True}),
                    tags["source_type"].as_string() == "reminder",
                    tags["continuity_account_id"].as_string()
                    == cast(ContinuityAccount.id, String),
                    tags["continuity_source_id"].as_string()
                    == cast(ReminderSource.id, String),
                    tags["source_record_id"].as_string()
                    == cast(ReminderItem.id, String),
                    tags["provider"].as_string() == ContinuityAccount.provider,
                    tags["provider_external_id"].as_string()
                    == ReminderItem.provider_item_id,
                )
            )
            for source_id, document_id in (await db.execute(statement)).all():
                current.add((source_kind, source_id, document_id))
            continue

        doc_condition = _continuity_document_access_condition(
            organization_id, user_id
        )
        if source_kind == "memory":
            statement = (
                select(Memory.id, MemoryEvidence, Document)
                .join(MemoryEvidence, MemoryEvidence.memory_id == Memory.id)
                .join(Document, Document.id == MemoryEvidence.document_id)
                .where(
                    Memory.id.in_(source_ids),
                    Memory.organization_id == organization_id,
                    MemoryEvidence.document_id.in_(document_ids),
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        elif source_kind == "action":
            statement = (
                select(DailyAction.id, MemoryEvidence, Document)
                .join(
                    DailyActionEvidence,
                    DailyActionEvidence.action_id == DailyAction.id,
                )
                .join(
                    MemoryEvidence,
                    MemoryEvidence.id == DailyActionEvidence.memory_evidence_id,
                )
                .join(Document, Document.id == MemoryEvidence.document_id)
                .where(
                    DailyAction.id.in_(source_ids),
                    DailyAction.organization_id == organization_id,
                    MemoryEvidence.document_id.in_(document_ids),
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        elif source_kind == "decision":
            statement = (
                select(Decision.id, MemoryEvidence, Document)
                .join(
                    DecisionEvidence,
                    DecisionEvidence.decision_id == Decision.id,
                )
                .join(
                    MemoryEvidence,
                    MemoryEvidence.id == DecisionEvidence.memory_evidence_id,
                )
                .join(Document, Document.id == MemoryEvidence.document_id)
                .where(
                    Decision.id.in_(source_ids),
                    Decision.organization_id == organization_id,
                    DecisionEvidence.provenance_status == "verified",
                    DecisionEvidence.detached_at.is_(None),
                    MemoryEvidence.document_id.in_(document_ids),
                    Document.deleted_at.is_(None),
                    doc_condition,
                )
            )
        else:
            continue
        for source_id, evidence, document in (await db.execute(statement)).all():
            if _evidence_matches_current_document(evidence, document):
                current.add((source_kind, source_id, document.id))
    return current


async def serialize_continuity_timeline_page(
    db: AsyncSession,
    *,
    thread: ContinuityThread,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    cursor: str | None = None,
    page_size: int = 50,
) -> ContinuityTimelinePage:
    del role
    if not 1 <= int(page_size) <= MAX_CONTINUITY_PAGE_SIZE:
        raise ValueError("invalid_continuity_timeline_page_size")
    decoded = _decode_page_cursor(
        cursor, error_code="invalid_continuity_timeline_cursor"
    )
    join_condition = and_(
        Document.id == ContinuityThreadItem.document_id,
        Document.deleted_at.is_(None),
        _continuity_document_access_condition(organization_id, user_id),
    )
    statement = (
        select(ContinuityThreadItem, Document)
        .outerjoin(Document, join_condition)
        .where(ContinuityThreadItem.thread_id == thread.id)
    )
    after = _timeline_after_cursor(decoded)
    if after is not None:
        statement = statement.where(after)
    rows = tuple(
        (
            await db.execute(
                statement.order_by(
                    ContinuityThreadItem.occurred_at.asc().nullsfirst(),
                    ContinuityThreadItem.id.asc(),
                ).limit(page_size + 1)
            )
        ).all()
    )
    page_rows = rows[:page_size]
    identity_valid_rows = tuple(
        (item, document)
        for item, document in page_rows
        if document is not None
        and document.organization_id == organization_id
        and document.deleted_at is None
        and _continuity_document_is_accessible(document, user_id)
        and _item_matches_document_identity(item, document)
    )
    current_source_keys = await _batch_current_source_keys(
        db,
        rows=identity_valid_rows,
        organization_id=organization_id,
        user_id=user_id,
    )
    result: list[dict[str, Any]] = []
    for item, document in page_rows:
        visible = bool(
            document is not None
            and document.organization_id == organization_id
            and document.deleted_at is None
            and _continuity_document_is_accessible(document, user_id)
            and _item_matches_document_identity(item, document)
            and (item.source_kind, item.source_record_id, item.document_id)
            in current_source_keys
        )
        base: dict[str, Any] = {
            "id": item.id,
            "source_kind": item.source_kind,
            "occurred_at": item.occurred_at,
            "evidence_status": "available" if visible else "evidence_unavailable",
        }
        if visible:
            base.update(
                {
                    "source_record_id": item.source_record_id,
                    "document_id": document.id,
                    "document_title": document.title,
                    "open_target": f"/knowledge?document={document.id}",
                }
            )
        else:
            base.update(
                {
                    "source_record_id": None,
                    "document_id": None,
                    "document_title": None,
                    "open_target": None,
                }
            )
        result.append(base)
    return ContinuityTimelinePage(
        items=tuple(result),
        next_cursor=(
            _encode_page_cursor(page_rows[-1][0].occurred_at, page_rows[-1][0].id)
            if len(rows) > page_size and page_rows
            else None
        ),
        page_size=page_size,
    )


async def serialize_continuity_timeline(
    db: AsyncSession,
    *,
    thread: ContinuityThread,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> tuple[dict[str, Any], ...]:
    """Compatibility wrapper returning the bounded first timeline page."""

    page = await serialize_continuity_timeline_page(
        db,
        thread=thread,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        page_size=MAX_CONTINUITY_PAGE_SIZE,
    )
    return page.items


async def serialize_continuity_thread(
    db: AsyncSession,
    *,
    thread: ContinuityThread,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    cursor: str | None = None,
    page_size: int = 50,
) -> dict[str, Any]:
    timeline = await serialize_continuity_timeline_page(
        db,
        thread=thread,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        cursor=cursor,
        page_size=page_size,
    )
    return {
        "id": thread.id,
        "title": thread.title,
        "project_id": thread.project_id,
        "status": thread.status,
        "visibility": thread.visibility,
        "allowed_user_ids": tuple(UUID(str(value)) for value in thread.allowed_user_ids),
        "created_by": thread.created_by,
        "confirmed_at": thread.confirmed_at,
        "confirmed_by": thread.confirmed_by,
        "archived_at": thread.archived_at,
        "created_at": thread.created_at,
        "updated_at": thread.updated_at,
        "items": timeline.items,
        "next_cursor": timeline.next_cursor,
        "page_size": timeline.page_size,
    }
