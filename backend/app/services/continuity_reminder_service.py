"""Transactional reminder evidence persistence and current-ACL reads."""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.continuity_base import RemoteReminder
from app.models.continuity import ContinuityAccount, ContinuitySyncJob
from app.models.document import Document
from app.models.reminder_source import ReminderItem, ReminderSource
from app.schemas.reminder import (
    ReminderDetail,
    ReminderDueDateComponents,
    ReminderPage,
    ReminderSummary,
)
from app.services.continuity_document_ingestion import (
    ContinuityDocumentCommand,
    soft_delete_continuity_document,
    upsert_continuity_document,
)
from app.services.continuity_normalization import normalize_reminder
from app.services.document_access import (
    document_access_condition,
    document_is_accessible,
)


BeforeCommit = Callable[[], Awaitable[None]]
MAX_REMINDER_PAGE_SIZE = 100
_CURRENT_CONTENT_STATUSES = ("available", "completed")


@dataclass(frozen=True)
class ReminderChangeContext:
    account: ContinuityAccount
    source: ReminderSource
    job: ContinuitySyncJob
    owner_id: UUID
    before_commit: BeforeCommit | None = None


@dataclass(frozen=True)
class ReminderChangeResult:
    status: str
    item: ReminderItem | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _validate_context(context: ReminderChangeContext) -> None:
    if (
        context.account.organization_id != context.source.organization_id
        or context.account.id != context.source.continuity_account_id
        or context.account.created_by != context.owner_id
        or context.source.created_by != context.owner_id
        or context.job.organization_id != context.account.organization_id
        or context.job.account_id != context.account.id
        or context.job.source_kind != "reminder"
        or context.job.source_id != context.source.id
        or context.job.requested_by != context.owner_id
    ):
        raise ValueError("reminder_change_context_mismatch")
    if (
        context.account.status != "connected"
        or context.source.status != "connected"
        or not context.source.sync_enabled
        or not context.source.source_read_only
    ):
        raise ValueError("reminder_source_unavailable")


def _validate_identity(
    *,
    provider_item_id: str,
    locator: str,
    provider_version: str | None,
) -> None:
    if not provider_item_id or len(provider_item_id) > 500:
        raise ValueError("reminder_provider_identity_invalid")
    if not locator or len(locator) > 1000:
        raise ValueError("reminder_provider_locator_invalid")
    if provider_version is not None and len(provider_version) > 500:
        raise ValueError("reminder_provider_version_invalid")


async def _run_before_commit(context: ReminderChangeContext) -> None:
    if context.before_commit is not None:
        await context.before_commit()


async def _lock_context(
    db: AsyncSession, context: ReminderChangeContext
) -> tuple[ContinuityAccount, ReminderSource]:
    account = (
        await db.execute(
            select(ContinuityAccount)
            .where(
                ContinuityAccount.id == context.account.id,
                ContinuityAccount.organization_id == context.account.organization_id,
                ContinuityAccount.created_by == context.owner_id,
                ContinuityAccount.provider == context.account.provider,
                ContinuityAccount.status == "connected",
            )
            .with_for_update(of=ContinuityAccount)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if account is None:
        raise ValueError("reminder_source_unavailable")
    source = (
        await db.execute(
            select(ReminderSource)
            .where(
                ReminderSource.id == context.source.id,
                ReminderSource.organization_id == account.organization_id,
                ReminderSource.created_by == context.owner_id,
                ReminderSource.continuity_account_id == account.id,
                ReminderSource.status == "connected",
                ReminderSource.sync_enabled.is_(True),
                ReminderSource.source_read_only.is_(True),
            )
            .with_for_update(of=ReminderSource)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if source is None:
        raise ValueError("reminder_source_unavailable")
    if (
        account.id != context.account.id
        or account.organization_id != context.account.organization_id
        or account.created_by != context.owner_id
        or account.status != "connected"
        or source.id != context.source.id
        or source.organization_id != account.organization_id
        or source.created_by != context.owner_id
        or source.continuity_account_id != account.id
        or source.status != "connected"
        or not source.sync_enabled
        or not source.source_read_only
    ):
        raise ValueError("reminder_source_unavailable")
    return account, source


async def _item_by_provider_identity(
    db: AsyncSession,
    *,
    source: ReminderSource,
    provider_item_id: str,
) -> ReminderItem | None:
    return (
        await db.execute(
            select(ReminderItem)
            .where(
                ReminderItem.reminder_source_id == source.id,
                ReminderItem.provider_item_id == provider_item_id,
            )
            .with_for_update(of=ReminderItem)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _parse_provider_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError("reminder_datetime_invalid") from exc
    if parsed.tzinfo is None:
        raise ValueError("reminder_datetime_invalid")
    return parsed.astimezone(timezone.utc)


def _due_components(remote: RemoteReminder) -> dict | None:
    return asdict(remote.due_date_components) if remote.due_date_components else None


def _document_command(
    *,
    context: ReminderChangeContext,
    account: ContinuityAccount,
    source: ReminderSource,
    item: ReminderItem,
    title: str,
    markdown: str,
    content_hash: str,
) -> ContinuityDocumentCommand:
    return ContinuityDocumentCommand(
        organization_id=account.organization_id,
        owner_id=context.owner_id,
        source_type="reminder",
        continuity_account_id=account.id,
        continuity_source_id=source.id,
        source_record_id=item.id,
        provider=account.provider,
        provider_external_id=item.provider_item_id,
        title=title,
        markdown=markdown,
        content_hash=content_hash,
        link_document=lambda document_id: setattr(item, "document_id", document_id),
        visibility=source.visibility,
        allowed_user_ids=tuple(str(value) for value in (source.allowed_user_ids or ())),
        source_id=str(source.id),
        source_thread_id=source.provider_collection_id,
        occurred_at=(item.due_at or item.provider_created_at).isoformat()
        if (item.due_at or item.provider_created_at)
        else None,
        source_location=item.provider_locator,
    )


async def upsert_reminder(
    db: AsyncSession,
    *,
    remote: RemoteReminder,
    locator: str,
    provider_version: str | None,
    context: ReminderChangeContext,
) -> ReminderChangeResult:
    """Upsert one current reminder and its document in the same transaction."""

    _validate_context(context)
    _validate_identity(
        provider_item_id=remote.id,
        locator=locator,
        provider_version=provider_version,
    )
    if (
        remote.reminder_list_identifier is not None
        and remote.reminder_list_identifier != context.source.provider_collection_id
    ):
        raise ValueError("reminder_collection_mismatch")
    normalized = normalize_reminder(
        remote,
        source_name=context.source.name,
        locator=locator,
    )
    provider_created_at = _parse_provider_datetime(remote.created_at)
    due_at = _parse_provider_datetime(remote.due_at)
    completed_at = _parse_provider_datetime(remote.completed_at)
    provider_updated_at = _parse_provider_datetime(remote.last_modified_at)
    try:
        account, source = await _lock_context(db, context)
        if (
            remote.reminder_list_identifier is not None
            and remote.reminder_list_identifier != source.provider_collection_id
        ):
            raise ValueError("reminder_collection_mismatch")
        item = await _item_by_provider_identity(
            db,
            source=source,
            provider_item_id=remote.id,
        )
        created = item is None
        if item is None:
            item = ReminderItem(
                reminder_source_id=source.id,
                provider_item_id=remote.id,
                provider_locator=locator,
                generation=0,
                source_read_only=True,
            )
            db.add(item)
        prior_status = item.content_status
        evidence_changed = (
            created
            or item.content_hash != normalized.body_hash
            or item.document_id is None
            or prior_status not in _CURRENT_CONTENT_STATUSES
            or item.is_deleted
        )
        item.provider_version = provider_version or remote.change_version
        item.provider_locator = locator
        item.title = normalized.title
        item.notes = normalized.notes
        item.provider_created_at = provider_created_at
        item.due_at = due_at
        item.due_date_components = _due_components(remote)
        item.completed_at = completed_at
        item.priority = remote.priority
        item.is_completed = remote.is_completed
        if provider_updated_at is not None and (
            item.provider_updated_at is None
            or provider_updated_at > item.provider_updated_at
        ):
            item.provider_updated_at = provider_updated_at
        item.source_read_only = True
        item.content_status = "completed" if remote.is_completed else "available"
        item.scope_excluded_at = None
        item.is_deleted = False
        item.deleted_at = None
        item.content_hash = normalized.body_hash
        if evidence_changed:
            item.generation = int(item.generation or 0) + 1
        await db.flush([item])
        await upsert_continuity_document(
            db,
            command=_document_command(
                context=context,
                account=account,
                source=source,
                item=item,
                title=normalized.title,
                markdown=normalized.markdown,
                content_hash=normalized.body_hash,
            ),
            before_commit=context.before_commit,
        )
        return ReminderChangeResult(
            status="created" if created else "updated" if evidence_changed else "unchanged",
            item=item,
        )
    except BaseException:
        await db.rollback()
        raise


async def mark_reminder_inaccessible(
    db: AsyncSession,
    *,
    provider_item_id: str,
    locator: str,
    provider_version: str | None,
    provider_updated_at: datetime | None = None,
    reason: str,
    context: ReminderChangeContext,
) -> ReminderChangeResult:
    """Retain audit identity/facts while invalidating current derived evidence."""

    _validate_context(context)
    _validate_identity(
        provider_item_id=provider_item_id,
        locator=locator,
        provider_version=provider_version,
    )
    if reason not in {"deleted", "unavailable"}:
        raise ValueError("reminder_inaccessible_reason_invalid")
    try:
        account, source = await _lock_context(db, context)
        item = await _item_by_provider_identity(
            db,
            source=source,
            provider_item_id=provider_item_id,
        )
        if item is None:
            item = ReminderItem(
                reminder_source_id=source.id,
                provider_item_id=provider_item_id,
                provider_locator=locator,
                provider_version=provider_version,
                generation=0,
                source_read_only=True,
            )
            db.add(item)
            await db.flush([item])
        if provider_version is not None:
            item.provider_version = provider_version
        if provider_updated_at is not None and (
            item.provider_updated_at is None
            or provider_updated_at > item.provider_updated_at
        ):
            item.provider_updated_at = provider_updated_at
        item.provider_locator = locator
        item.content_status = reason
        item.scope_excluded_at = None
        item.is_deleted = reason == "deleted"
        if reason == "deleted" and item.deleted_at is None:
            item.deleted_at = _utcnow()
        if reason == "unavailable":
            item.deleted_at = None
        if item.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    account=account,
                    source=source,
                    item=item,
                    title=item.title or "",
                    markdown="# reminder evidence unavailable\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        else:
            await _run_before_commit(context)
            await db.commit()
        return ReminderChangeResult(status=reason, item=item)
    except BaseException:
        await db.rollback()
        raise


async def exclude_reminder(
    db: AsyncSession,
    *,
    provider_item_id: str,
    locator: str,
    provider_version: str | None,
    context: ReminderChangeContext,
) -> ReminderChangeResult:
    """Apply the same current-evidence exclusion semantics as email/calendar."""

    _validate_context(context)
    _validate_identity(
        provider_item_id=provider_item_id,
        locator=locator,
        provider_version=provider_version,
    )
    try:
        account, source = await _lock_context(db, context)
        item = await _item_by_provider_identity(
            db,
            source=source,
            provider_item_id=provider_item_id,
        )
        if item is None:
            await _run_before_commit(context)
            await db.commit()
            return ReminderChangeResult(status="unchanged")
        if provider_version is not None:
            item.provider_version = provider_version
        item.provider_locator = locator
        if item.content_status != "scope_excluded":
            item.scope_excluded_at = _utcnow()
        item.content_status = "scope_excluded"
        if item.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    account=account,
                    source=source,
                    item=item,
                    title=item.title or "",
                    markdown="# reminder scope excluded\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        else:
            await _run_before_commit(context)
            await db.commit()
        return ReminderChangeResult(status="scope_excluded", item=item)
    except BaseException:
        await db.rollback()
        raise


def _encode_cursor(item: ReminderItem) -> str:
    payload = {"id": str(item.id)}
    return base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode().rstrip("=")


def _decode_cursor(value: str) -> UUID:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        payload = json.loads(raw)
        if set(payload) != {"id"}:
            raise ValueError
        return UUID(payload["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_reminder_cursor") from exc


def _summary(
    item: ReminderItem,
    source: ReminderSource,
    account: ContinuityAccount,
    document: Document,
) -> ReminderSummary:
    return ReminderSummary(
        id=item.id,
        reminder_source_id=source.id,
        account_id=account.id,
        source_name=source.name,
        provider=account.provider,
        title=item.title,
        due_at=item.due_at,
        completed_at=item.completed_at,
        priority=item.priority,
        is_completed=bool(item.is_completed),
        document_id=document.id,
        generation=item.generation,
    )


def _current_read_statement(
    *, organization_id: UUID, user_id: UUID, role: Any
):
    tags = cast(Document.tags, JSONB)
    return (
        select(ReminderItem, ReminderSource, ContinuityAccount, Document)
        .join(ReminderSource, ReminderItem.reminder_source_id == ReminderSource.id)
        .join(
            ContinuityAccount,
            ReminderSource.continuity_account_id == ContinuityAccount.id,
        )
        .join(Document, ReminderItem.document_id == Document.id)
        .where(
            ReminderSource.organization_id == organization_id,
            ReminderSource.created_by == user_id,
            ReminderSource.status == "connected",
            ReminderSource.sync_enabled.is_(True),
            ReminderSource.source_read_only.is_(True),
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            ContinuityAccount.status == "connected",
            ReminderItem.is_deleted.is_(False),
            ReminderItem.content_status.in_(_CURRENT_CONTENT_STATUSES),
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
            document_access_condition(organization_id, user_id, role),
        )
    )


def _current_row_is_visible(
    row,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> bool:
    item, source, account, document = row
    tags = document.tags or {}
    return (
        source.organization_id == organization_id
        and source.created_by == user_id
        and source.status == "connected"
        and bool(source.sync_enabled)
        and bool(source.source_read_only)
        and account.id == source.continuity_account_id
        and account.organization_id == organization_id
        and account.created_by == user_id
        and account.status == "connected"
        and item.reminder_source_id == source.id
        and not bool(item.is_deleted)
        and item.content_status in _CURRENT_CONTENT_STATUSES
        and item.document_id == document.id
        and document.organization_id == organization_id
        and document.uploaded_by == source.created_by
        and document.deleted_at is None
        and document.active_index_generation is not None
        and document.content_hash == item.content_hash
        and tags.get("source_read_only") is True
        and tags.get("source_type") == "reminder"
        and tags.get("continuity_account_id") == str(account.id)
        and tags.get("continuity_source_id") == str(source.id)
        and tags.get("source_record_id") == str(item.id)
        and tags.get("provider") == account.provider
        and tags.get("provider_external_id") == item.provider_item_id
        and document_is_accessible(document, user_id, role)
    )


async def list_visible_reminders(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    account_id: UUID | None = None,
    source_id: UUID | None = None,
    is_completed: bool | None = None,
    cursor: str | None = None,
    page_size: int = 50,
) -> ReminderPage:
    bounded = min(MAX_REMINDER_PAGE_SIZE, max(1, int(page_size)))
    statement = _current_read_statement(
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    )
    if account_id is not None:
        statement = statement.where(ContinuityAccount.id == account_id)
    if source_id is not None:
        statement = statement.where(ReminderSource.id == source_id)
    if is_completed is not None:
        statement = statement.where(ReminderItem.is_completed.is_(is_completed))
    if cursor:
        statement = statement.where(ReminderItem.id > _decode_cursor(cursor))
    statement = statement.order_by(ReminderItem.id.asc()).limit(bounded + 1)
    rows = [
        row
        for row in (await db.execute(statement)).all()
        if _current_row_is_visible(
            row,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
    ]
    visible = rows[:bounded]
    next_cursor = _encode_cursor(visible[-1][0]) if len(rows) > bounded else None
    return ReminderPage(
        items=tuple(_summary(*row) for row in visible),
        next_cursor=next_cursor,
        page_size=bounded,
    )


async def get_visible_reminder(
    db: AsyncSession,
    *,
    reminder_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> ReminderDetail | None:
    statement = _current_read_statement(
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    ).where(ReminderItem.id == reminder_id)
    row = (await db.execute(statement)).one_or_none()
    if row is None or not _current_row_is_visible(
        row,
        organization_id=organization_id,
        user_id=user_id,
        role=role,
    ):
        return None
    item, source, account, document = row
    summary = _summary(item, source, account, document)
    components = (
        ReminderDueDateComponents.model_validate(item.due_date_components)
        if item.due_date_components is not None
        else None
    )
    return ReminderDetail(
        **summary.model_dump(),
        notes=item.notes,
        provider_created_at=item.provider_created_at,
        provider_updated_at=item.provider_updated_at,
        due_date_components=components,
        content_hash=document.content_hash or item.content_hash or "",
        document_version=document.version,
        index_generation=document.active_index_generation,
    )
