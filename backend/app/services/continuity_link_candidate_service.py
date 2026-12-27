"""Bounded current-ACL evidence candidates for manual continuity linking."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import String, and_, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.continuity_thread_service import _continuity_document_access_condition


LinkCandidateKind = Literal["document", "email", "calendar", "reminder"]
LINK_CANDIDATE_KINDS: tuple[LinkCandidateKind, ...] = (
    "document",
    "email",
    "calendar",
    "reminder",
)


@dataclass(frozen=True)
class ContinuityLinkCandidate:
    source_kind: LinkCandidateKind
    source_record_id: UUID
    document_id: UUID
    label: str
    occurred_at: datetime | None
    source_generation: int | None = None
    document_version: int | None = None
    document_content_hash: str | None = None
    index_generation: UUID | None = None


@dataclass(frozen=True)
class ContinuityLinkCandidatePage:
    items: tuple[ContinuityLinkCandidate, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class _Cursor:
    occurred_at: datetime | None
    source_kind: LinkCandidateKind
    source_record_id: UUID


def _encode_cursor(item: ContinuityLinkCandidate) -> str:
    payload = json.dumps(
        [
            item.occurred_at.isoformat() if item.occurred_at else None,
            item.source_kind,
            str(item.source_record_id),
        ],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> _Cursor | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        occurred_raw, source_kind, source_record_id = json.loads(raw)
        if source_kind not in LINK_CANDIDATE_KINDS:
            raise ValueError
        occurred_at = datetime.fromisoformat(occurred_raw) if occurred_raw else None
        return _Cursor(
            occurred_at=occurred_at,
            source_kind=source_kind,
            source_record_id=UUID(source_record_id),
        )
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_link_candidate_cursor") from exc


def _after_cursor(
    *,
    occurred_column,
    id_column,
    source_kind: LinkCandidateKind,
    cursor: _Cursor | None,
) -> ColumnElement[bool] | None:
    if cursor is None:
        return None
    if cursor.occurred_at is None:
        if source_kind < cursor.source_kind:
            return literal(False)
        if source_kind > cursor.source_kind:
            return occurred_column.is_(None)
        return and_(
            occurred_column.is_(None),
            id_column > cursor.source_record_id,
        )
    earlier = or_(occurred_column < cursor.occurred_at, occurred_column.is_(None))
    if source_kind < cursor.source_kind:
        return earlier
    if source_kind > cursor.source_kind:
        return or_(earlier, occurred_column == cursor.occurred_at)
    return or_(
        earlier,
        and_(
            occurred_column == cursor.occurred_at,
            id_column > cursor.source_record_id,
        ),
    )


def _candidate_sort_key(item: ContinuityLinkCandidate) -> tuple[Any, ...]:
    if item.occurred_at is None:
        return (1, 0.0, item.source_kind, str(item.source_record_id))
    return (
        0,
        -item.occurred_at.timestamp(),
        item.source_kind,
        str(item.source_record_id),
    )


def _base_document_conditions(organization_id: UUID, user_id: UUID):
    return (
        Document.deleted_at.is_(None),
        _continuity_document_access_condition(organization_id, user_id),
    )


def _document_statement(
    *,
    organization_id: UUID,
    user_id: UUID,
    search: str | None,
    cursor: _Cursor | None,
    limit: int,
):
    conditions: list[ColumnElement[bool]] = list(
        _base_document_conditions(organization_id, user_id)
    )
    if search:
        conditions.append(func.lower(Document.title).contains(search.lower()))
    after = _after_cursor(
        occurred_column=Document.updated_at,
        id_column=Document.id,
        source_kind="document",
        cursor=cursor,
    )
    if after is not None:
        conditions.append(after)
    return (
        select(
            literal("document").label("source_kind"),
            Document.id.label("source_record_id"),
            Document.id.label("document_id"),
            Document.title.label("label"),
            Document.updated_at.label("occurred_at"),
        )
        .where(*conditions)
        .order_by(Document.updated_at.desc().nullslast(), Document.id.asc())
        .limit(limit)
    )


def _email_statement(
    *,
    organization_id: UUID,
    user_id: UUID,
    search: str | None,
    cursor: _Cursor | None,
    limit: int,
):
    occurred = func.coalesce(EmailMessage.received_at, EmailMessage.sent_at)
    label = func.coalesce(EmailMessage.subject, "无主题")
    conditions: list[ColumnElement[bool]] = [
        *_base_document_conditions(organization_id, user_id),
        EmailSource.organization_id == organization_id,
        EmailSource.created_by == user_id,
        EmailSource.status == "connected",
        EmailSource.sync_enabled.is_(True),
        ContinuityAccount.organization_id == organization_id,
        ContinuityAccount.created_by == user_id,
        ContinuityAccount.status == "connected",
        EmailMessage.is_deleted.is_(False),
        EmailMessage.content_status == "available",
    ]
    if search:
        term = search.lower()
        conditions.append(
            or_(
                func.lower(EmailMessage.subject).contains(term),
                func.lower(EmailMessage.from_address).contains(term),
            )
        )
    after = _after_cursor(
        occurred_column=occurred,
        id_column=EmailMessage.id,
        source_kind="email",
        cursor=cursor,
    )
    if after is not None:
        conditions.append(after)
    return (
        select(
            literal("email").label("source_kind"),
            EmailMessage.id.label("source_record_id"),
            Document.id.label("document_id"),
            label.label("label"),
            occurred.label("occurred_at"),
        )
        .join(Document, EmailMessage.document_id == Document.id)
        .join(EmailSource, EmailMessage.email_source_id == EmailSource.id)
        .join(ContinuityAccount, EmailSource.continuity_account_id == ContinuityAccount.id)
        .where(*conditions)
        .order_by(occurred.desc().nullslast(), EmailMessage.id.asc())
        .limit(limit)
    )


def _calendar_statement(
    *,
    organization_id: UUID,
    user_id: UUID,
    search: str | None,
    cursor: _Cursor | None,
    limit: int,
):
    conditions: list[ColumnElement[bool]] = [
        *_base_document_conditions(organization_id, user_id),
        CalendarSource.organization_id == organization_id,
        CalendarSource.created_by == user_id,
        CalendarSource.status == "connected",
        CalendarSource.sync_enabled.is_(True),
        ContinuityAccount.organization_id == organization_id,
        ContinuityAccount.created_by == user_id,
        ContinuityAccount.status == "connected",
        CalendarEvent.is_deleted.is_(False),
        CalendarEvent.content_status == "available",
    ]
    if search:
        conditions.append(func.lower(CalendarEvent.title).contains(search.lower()))
    after = _after_cursor(
        occurred_column=CalendarEvent.start_time,
        id_column=CalendarEvent.id,
        source_kind="calendar",
        cursor=cursor,
    )
    if after is not None:
        conditions.append(after)
    return (
        select(
            literal("calendar").label("source_kind"),
            CalendarEvent.id.label("source_record_id"),
            Document.id.label("document_id"),
            CalendarEvent.title.label("label"),
            CalendarEvent.start_time.label("occurred_at"),
        )
        .join(Document, CalendarEvent.document_id == Document.id)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .join(
            ContinuityAccount,
            CalendarSource.continuity_account_id == ContinuityAccount.id,
        )
        .where(*conditions)
        .order_by(CalendarEvent.start_time.desc().nullslast(), CalendarEvent.id.asc())
        .limit(limit)
    )


def _reminder_statement(
    *,
    organization_id: UUID,
    user_id: UUID,
    search: str | None,
    cursor: _Cursor | None,
    limit: int,
):
    occurred = func.coalesce(
        ReminderItem.due_at,
        ReminderItem.provider_updated_at,
        ReminderItem.provider_created_at,
        ReminderItem.completed_at,
    )
    label = func.coalesce(ReminderItem.title, "无标题提醒")
    tags = cast(Document.tags, JSONB)
    conditions: list[ColumnElement[bool]] = [
        *_base_document_conditions(organization_id, user_id),
        ReminderSource.organization_id == organization_id,
        ReminderSource.created_by == user_id,
        ReminderSource.status == "connected",
        ReminderSource.sync_enabled.is_(True),
        ReminderSource.source_read_only.is_(True),
        ContinuityAccount.organization_id == organization_id,
        ContinuityAccount.created_by == user_id,
        ContinuityAccount.status == "connected",
        ReminderItem.is_deleted.is_(False),
        ReminderItem.content_status.in_(("available", "completed")),
        ReminderItem.source_read_only.is_(True),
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
        tags["source_record_id"].as_string() == cast(ReminderItem.id, String),
        tags["provider"].as_string() == ContinuityAccount.provider,
        tags["provider_external_id"].as_string()
        == ReminderItem.provider_item_id,
    ]
    if search:
        conditions.append(func.lower(ReminderItem.title).contains(search.lower()))
    after = _after_cursor(
        occurred_column=occurred,
        id_column=ReminderItem.id,
        source_kind="reminder",
        cursor=cursor,
    )
    if after is not None:
        conditions.append(after)
    return (
        select(
            literal("reminder").label("source_kind"),
            ReminderItem.id.label("source_record_id"),
            Document.id.label("document_id"),
            label.label("label"),
            occurred.label("occurred_at"),
            ReminderItem.generation.label("source_generation"),
            Document.version.label("document_version"),
            Document.content_hash.label("document_content_hash"),
            Document.active_index_generation.label("index_generation"),
        )
        .join(ReminderSource, ReminderItem.reminder_source_id == ReminderSource.id)
        .join(
            ContinuityAccount,
            ReminderSource.continuity_account_id == ContinuityAccount.id,
        )
        .join(Document, ReminderItem.document_id == Document.id)
        .where(*conditions)
        .order_by(occurred.desc().nullslast(), ReminderItem.id.asc())
        .limit(limit)
    )


async def list_continuity_link_candidates(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    source_kind: LinkCandidateKind | None = None,
    search: str | None = None,
    cursor: str | None = None,
    page_size: int = 25,
) -> ContinuityLinkCandidatePage:
    """List only currently addable evidence; unavailable rows are omitted entirely."""

    del role  # Organization roles never widen private Stage E evidence access.
    if source_kind is not None and source_kind not in LINK_CANDIDATE_KINDS:
        raise ValueError("invalid_link_candidate_source_kind")
    if not 1 <= page_size <= 100:
        raise ValueError("invalid_link_candidate_page_size")
    normalized_search = search.strip() if search is not None else None
    if normalized_search is not None and not 1 <= len(normalized_search) <= 100:
        raise ValueError("invalid_link_candidate_search")
    decoded_cursor = _decode_cursor(cursor)
    builders = {
        "document": _document_statement,
        "email": _email_statement,
        "calendar": _calendar_statement,
        "reminder": _reminder_statement,
    }
    kinds = (source_kind,) if source_kind else LINK_CANDIDATE_KINDS
    candidates: list[ContinuityLinkCandidate] = []
    for kind in kinds:
        statement = builders[kind](
            organization_id=organization_id,
            user_id=user_id,
            search=normalized_search,
            cursor=decoded_cursor,
            limit=page_size + 1,
        )
        rows = (await db.execute(statement)).mappings().all()
        candidates.extend(
            ContinuityLinkCandidate(
                source_kind=row["source_kind"],
                source_record_id=row["source_record_id"],
                document_id=row["document_id"],
                label=row["label"],
                occurred_at=row["occurred_at"],
                source_generation=row.get("source_generation"),
                document_version=row.get("document_version"),
                document_content_hash=row.get("document_content_hash"),
                index_generation=row.get("index_generation"),
            )
            for row in rows
        )
    ordered = sorted(candidates, key=_candidate_sort_key)
    page = ordered[:page_size]
    return ContinuityLinkCandidatePage(
        items=tuple(page),
        next_cursor=_encode_cursor(page[-1]) if len(ordered) > page_size and page else None,
    )
