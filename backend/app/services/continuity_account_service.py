"""Owner-scoped continuity account, collection and local scope operations."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import JSON, and_, case, cast, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.continuity_base import Channel, RemoteCollection
from app.connectors.continuity_registry import get_continuity_provider
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import (
    ContinuityAccount,
    ContinuitySyncCheckpoint,
    ContinuitySyncJob,
    EmailAttachment,
    EmailThreadState,
)
from app.models.document import Document
from app.models.email_source import EmailMessage, EmailSource
from app.models.reminder_source import ReminderItem, ReminderSource
from app.schemas.continuity import (
    ContinuityScopeResponse,
    ContinuityScopeResult,
    ContinuityScopeUpdate,
)
from app.services.continuity_oauth_service import (
    credential_payload,
    refresh_account_tokens,
)


_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class ContinuityAccountNotFound(RuntimeError):
    code = "continuity_account_not_found"


class ContinuityCollectionInvalid(RuntimeError):
    code = "continuity_collection_invalid"


class ContinuityScopeConflict(RuntimeError):
    code = "continuity_scope_changed"


class ContinuityAccountDisconnected(RuntimeError):
    code = "continuity_account_disconnected"


class ContinuityScopeInvalidTime(RuntimeError):
    """Stable client error for an invalid provider scope time window."""


class LocalContinuityInvalidTime(ContinuityScopeInvalidTime):
    """Stable client error for tokenless local collection windows."""


def _is_timezone_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def normalize_local_continuity_window(
    *,
    initial_sync_since: datetime | None,
    sync_until: datetime | None = None,
    now: datetime | None = None,
) -> tuple[datetime, datetime | None]:
    """Validate local-only time inputs and return canonical UTC values."""

    current = now or datetime.now(timezone.utc)
    if not _is_timezone_aware(current):
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)

    if initial_sync_since is None:
        initial = current - timedelta(days=90)
    else:
        if not _is_timezone_aware(initial_sync_since):
            raise LocalContinuityInvalidTime("invalid_initial_sync_since")
        initial = initial_sync_since.astimezone(timezone.utc)
    if initial >= current:
        raise LocalContinuityInvalidTime("invalid_initial_sync_since")

    if sync_until is None:
        return initial, None
    if not _is_timezone_aware(sync_until):
        raise LocalContinuityInvalidTime("invalid_sync_until")
    normalized_until = sync_until.astimezone(timezone.utc)
    if normalized_until <= initial:
        raise LocalContinuityInvalidTime("invalid_sync_window")
    return initial, normalized_until


@dataclass(frozen=True)
class AccountCollection:
    account_id: UUID
    id: str
    name: str
    channel: Channel
    web_url: str | None
    local_source_id: UUID | None


async def load_owned_account(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    for_update: bool = False,
) -> ContinuityAccount | None:
    statement = select(ContinuityAccount).where(
        ContinuityAccount.id == account_id,
        ContinuityAccount.organization_id == organization_id,
        ContinuityAccount.created_by == user_id,
    )
    if for_update:
        statement = statement.with_for_update()
    result = await db.execute(statement)
    return result.scalar_one_or_none()


async def list_owned_accounts(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> tuple[ContinuityAccount, ...]:
    result = await db.execute(
        select(ContinuityAccount).where(
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
        )
    )
    return tuple(result.scalars().all())


async def provider_access_token(
    db: AsyncSession,
    account: ContinuityAccount,
    *,
    commit_refresh: bool = True,
) -> str:
    if account.provider == "macos_local":
        # A stable, process-only call marker satisfies the provider protocol.
        # Never inspect credential fields for a credential-free local account.
        return "local-macos-session"
    expires_at = account.credential_expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            account = await refresh_account_tokens(
                db,
                account=account,
                commit=commit_refresh,
            )
    payload = credential_payload(account)
    return str(payload["access_token"])


def _provider_for_account(account: ContinuityAccount):
    return get_continuity_provider(
        account.provider,
        allow_local=account.provider == "macos_local",
    )


async def list_account_collections(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> tuple[AccountCollection, ...]:
    account = await load_owned_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
    )
    if account is None:
        raise ContinuityAccountNotFound()
    if account.status != "connected":
        raise ContinuityAccountDisconnected()
    access_token = await provider_access_token(db, account)
    provider = _provider_for_account(account)
    collections: list[RemoteCollection] = []
    granted_channels = set(account.channels)
    if "email" in granted_channels:
        collections.extend(await provider.list_mail_folders(access_token))
    if "calendar" in granted_channels:
        collections.extend(await provider.list_calendars(access_token))
    if "reminder" in granted_channels:
        collections.extend(await provider.list_reminder_lists(access_token))
    email_sources = await _source_rows(db, EmailSource, account)
    calendar_sources = await _source_rows(db, CalendarSource, account)
    reminder_sources = (
        await _source_rows(db, ReminderSource, account)
        if "reminder" in granted_channels
        else []
    )
    local_ids = {
        **{("email", row.provider_collection_id): row.id for row in email_sources},
        **{("calendar", row.provider_collection_id): row.id for row in calendar_sources},
        **{("reminder", row.provider_collection_id): row.id for row in reminder_sources},
    }
    return tuple(
        AccountCollection(
            account_id=account.id,
            id=row.id,
            name=row.name,
            channel=row.channel,
            web_url=row.web_url,
            local_source_id=local_ids.get((row.channel, row.id)),
        )
        for row in collections
    )


async def _source_rows(db: AsyncSession, model, account: ContinuityAccount) -> list:
    result = await db.execute(
        select(model).where(
            model.continuity_account_id == account.id,
            model.organization_id == account.organization_id,
            model.created_by == account.created_by,
        )
    )
    return list(result.scalars().all())


def _date_value(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _source_scope_state(source, channel: Channel) -> dict[str, object]:
    return {
        "channel": channel,
        "provider_collection_id": source.provider_collection_id,
        "sync_enabled": bool(source.sync_enabled),
        "initial_sync_since": _date_value(source.initial_sync_since),
        "sync_until": _date_value(getattr(source, "sync_until", None)),
        "include_contacts": tuple(getattr(source, "include_contacts", None) or ()),
        "exclude_contacts": tuple(getattr(source, "exclude_contacts", None) or ()),
        "include_domains": tuple(getattr(source, "include_domains", None) or ()),
        "exclude_domains": tuple(getattr(source, "exclude_domains", None) or ()),
        "analysis_enabled": bool(source.analysis_enabled),
        "auto_sync": bool(source.auto_sync),
        "sync_interval_minutes": int(source.sync_interval_minutes or 60),
    }


def _scope_response(
    email_sources: list, calendar_sources: list, reminder_sources: list
) -> ContinuityScopeResponse:
    source_states = sorted(
        (
            *(_source_scope_state(row, "email") for row in email_sources),
            *(_source_scope_state(row, "calendar") for row in calendar_sources),
            *(_source_scope_state(row, "reminder") for row in reminder_sources),
        ),
        key=lambda row: (str(row["channel"]), str(row["provider_collection_id"])),
    )
    version = sha256(
        json.dumps(source_states, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    all_sources = email_sources + calendar_sources + reminder_sources
    active = [row for row in all_sources if bool(row.sync_enabled)]
    baseline = (
        active[0]
        if active
        else all_sources[0]
        if all_sources
        else None
    )
    calendar_baseline = next(
        (row for row in calendar_sources if bool(row.sync_enabled)),
        calendar_sources[0]
        if calendar_sources
        else next(
            (row for row in reminder_sources if bool(row.sync_enabled)),
            reminder_sources[0] if reminder_sources else None,
        ),
    )
    return ContinuityScopeResponse(
        email_collection_ids=tuple(
            sorted(
                str(row.provider_collection_id)
                for row in email_sources
                if bool(row.sync_enabled) and row.provider_collection_id
            )
        ),
        calendar_collection_ids=tuple(
            sorted(
                str(row.provider_collection_id)
                for row in calendar_sources
                if bool(row.sync_enabled) and row.provider_collection_id
            )
        ),
        reminder_collection_ids=tuple(
            sorted(
                str(row.provider_collection_id)
                for row in reminder_sources
                if bool(row.sync_enabled) and row.provider_collection_id
            )
        ),
        initial_sync_since=getattr(baseline, "initial_sync_since", None),
        sync_until=getattr(calendar_baseline, "sync_until", None),
        include_contacts=tuple(getattr(baseline, "include_contacts", None) or ()),
        exclude_contacts=tuple(getattr(baseline, "exclude_contacts", None) or ()),
        include_domains=tuple(getattr(baseline, "include_domains", None) or ()),
        exclude_domains=tuple(getattr(baseline, "exclude_domains", None) or ()),
        analysis_enabled=bool(getattr(baseline, "analysis_enabled", False)),
        auto_sync=bool(getattr(baseline, "auto_sync", False)),
        sync_interval_minutes=int(getattr(baseline, "sync_interval_minutes", 60) or 60),
        scope_version=version,
    )


async def get_account_scope(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> ContinuityScopeResponse:
    account = await load_owned_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
    )
    if account is None:
        raise ContinuityAccountNotFound()
    email_sources = await _source_rows(db, EmailSource, account)
    calendar_sources = await _source_rows(db, CalendarSource, account)
    reminder_sources = (
        await _source_rows(db, ReminderSource, account)
        if "reminder" in set(account.channels)
        else []
    )
    return _scope_response(email_sources, calendar_sources, reminder_sources)


def _scope_is_unchanged(current: ContinuityScopeResponse, requested: ContinuityScopeUpdate) -> bool:
    return bool(
        current.email_collection_ids == tuple(sorted(requested.email_collection_ids))
        and current.calendar_collection_ids == tuple(sorted(requested.calendar_collection_ids))
        and current.reminder_collection_ids == tuple(sorted(requested.reminder_collection_ids))
        and current.initial_sync_since == requested.initial_sync_since
        and current.sync_until == requested.sync_until
        and current.include_contacts == requested.include_contacts
        and current.exclude_contacts == requested.exclude_contacts
        and current.include_domains == requested.include_domains
        and current.exclude_domains == requested.exclude_domains
        and current.analysis_enabled == requested.analysis_enabled
        and current.auto_sync == requested.auto_sync
        and current.sync_interval_minutes == requested.sync_interval_minutes
    )


def _apply_shared_scope(source, scope: ContinuityScopeUpdate) -> None:
    source.initial_sync_since = scope.initial_sync_since
    if hasattr(source, "include_contacts"):
        source.include_contacts = list(scope.include_contacts)
        source.exclude_contacts = list(scope.exclude_contacts)
        source.include_domains = list(scope.include_domains)
        source.exclude_domains = list(scope.exclude_domains)
    source.analysis_enabled = scope.analysis_enabled
    source.auto_sync = scope.auto_sync
    source.sync_interval_minutes = scope.sync_interval_minutes
    source.sync_enabled = True
    source.status = "connected"


def _shared_scope_changed(source, scope: ContinuityScopeUpdate) -> bool:
    return any(
        (
            source.initial_sync_since != scope.initial_sync_since,
            tuple(getattr(source, "include_contacts", None) or ()) != scope.include_contacts,
            tuple(getattr(source, "exclude_contacts", None) or ()) != scope.exclude_contacts,
            tuple(getattr(source, "include_domains", None) or ()) != scope.include_domains,
            tuple(getattr(source, "exclude_domains", None) or ()) != scope.exclude_domains,
            bool(source.analysis_enabled) != scope.analysis_enabled,
            int(source.sync_interval_minutes or 60) != scope.sync_interval_minutes,
        )
    )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _email_time_scope_narrowed(
    previous: datetime | None, requested: datetime | None
) -> bool:
    if requested is None:
        return False
    return previous is None or _utc(requested) > _utc(previous)


def _email_time_scope_changed(
    previous: datetime | None, requested: datetime | None
) -> bool:
    if previous is None or requested is None:
        return previous is not requested
    return _utc(previous) != _utc(requested)


def _email_scope_job_fence_statement(
    *,
    account_id: UUID,
    organization_id: UUID,
    source_id: UUID,
    now: datetime,
):
    return (
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.account_id == account_id,
            ContinuitySyncJob.organization_id == organization_id,
            ContinuitySyncJob.source_kind == "email",
            ContinuitySyncJob.source_id == source_id,
            or_(
                ContinuitySyncJob.status == "queued",
                ContinuitySyncJob.status == "running",
                ContinuitySyncJob.status == "partial",
            ),
        )
        .values(
            status="cancelled",
            lease_owner=None,
            lease_expires_at=None,
            lease_fence=func.coalesce(ContinuitySyncJob.lease_fence, 0) + 1,
            completed_at=now,
            error_summary="scope_changed",
        )
        .execution_options(synchronize_session=False)
    )


async def fence_email_scope_jobs(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    source_id: UUID,
    now: datetime,
) -> int:
    result = await db.execute(
        _email_scope_job_fence_statement(
            account_id=account_id,
            organization_id=organization_id,
            source_id=source_id,
            now=now,
        )
    )
    return max(0, int(getattr(result, "rowcount", 0) or 0))


def _scope_job_fence_statement(
    *,
    account_id: UUID,
    organization_id: UUID,
    checkpoint_ids: tuple[UUID, ...],
    now: datetime,
):
    return (
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.account_id == account_id,
            ContinuitySyncJob.organization_id == organization_id,
            ContinuitySyncJob.checkpoint_id.in_(checkpoint_ids),
            ContinuitySyncJob.status.in_(("queued", "running", "partial")),
        )
        .values(
            status="cancelled",
            lease_owner=None,
            lease_expires_at=None,
            lease_fence=func.coalesce(ContinuitySyncJob.lease_fence, 0) + 1,
            completed_at=now,
            error_summary="scope_changed",
        )
        .execution_options(synchronize_session=False)
    )


def _email_scope_narrowing_statements(
    *,
    account_id: UUID,
    organization_id: UUID,
    owner_id: UUID,
    source_id: UUID,
    boundary: datetime,
    now: datetime,
) -> tuple[object, ...]:
    """Build constant-parameter, account-scoped invalidation statements.

    The five updates execute in one scope-change transaction. Source records,
    attachments and Documents are invalidated before the thread projection is
    recalculated from only the remaining available rows and the old job fenced.
    """

    source_ids = select(EmailSource.id).where(
        EmailSource.id == source_id,
        EmailSource.continuity_account_id == account_id,
        EmailSource.organization_id == organization_id,
        EmailSource.created_by == owner_id,
    )
    jobs = _email_scope_job_fence_statement(
        account_id=account_id,
        organization_id=organization_id,
        source_id=source_id,
        now=now,
    )
    time_message_conditions = (
        EmailMessage.email_source_id.in_(source_ids),
        or_(
            EmailMessage.received_at.is_(None),
            EmailMessage.received_at < _utc(boundary),
        ),
        EmailMessage.is_deleted.is_(False),
    )
    time_message_ids = select(EmailMessage.id).where(*time_message_conditions)
    direct_document_ids = select(EmailMessage.document_id).where(
        *time_message_conditions,
        EmailMessage.document_id.is_not(None),
    )
    attachment_document_ids = (
        select(EmailAttachment.document_id)
        .join(
            EmailMessage,
            EmailAttachment.email_message_id == EmailMessage.id,
        )
        .where(
            *time_message_conditions,
            EmailAttachment.document_id.is_not(None),
        )
    )
    locked_document = Document.tags["locked"].as_boolean().is_(True)
    invalidated_tags = cast(
        func.coalesce(cast(Document.tags, JSONB), cast({}, JSONB)).op("||")(
            cast({"evidence_invalidated": True}, JSONB)
        ),
        JSON,
    )
    documents = (
        update(Document)
        .where(
            Document.organization_id == organization_id,
            or_(
                Document.id.in_(direct_document_ids),
                Document.id.in_(attachment_document_ids),
            ),
        )
        .values(
            deleted_at=case(
                (locked_document, Document.deleted_at),
                else_=func.coalesce(Document.deleted_at, now),
            ),
            deleted_by=case(
                (locked_document, Document.deleted_by),
                else_=owner_id,
            ),
            deletion_reason=case(
                (locked_document, Document.deletion_reason),
                else_="continuity_scope_excluded",
            ),
            active_index_generation=None,
            chunk_count=0,
            is_processed=False,
            tags=invalidated_tags,
        )
        .execution_options(synchronize_session=False)
    )
    attachments = (
        update(EmailAttachment)
        .where(EmailAttachment.email_message_id.in_(time_message_ids))
        .values(status="removed", last_error_code="scope_excluded")
        .execution_options(synchronize_session=False)
    )
    messages = (
        update(EmailMessage)
        .where(*time_message_conditions)
        .values(
            content_status="scope_excluded",
            scope_excluded_at=func.coalesce(EmailMessage.scope_excluded_at, now),
            analysis_status="not_requested",
            analysis_error_code=None,
            analyzed_at=None,
        )
        .execution_options(synchronize_session=False)
    )

    affected_conversations = select(EmailMessage.conversation_id).where(
        EmailMessage.email_source_id.in_(source_ids),
        or_(
            EmailMessage.received_at.is_(None),
            EmailMessage.received_at < _utc(boundary),
        ),
        EmailMessage.is_deleted.is_(False),
        EmailMessage.conversation_id.is_not(None),
    )
    remaining_conditions = (
        EmailMessage.email_source_id == EmailThreadState.email_source_id,
        EmailMessage.conversation_id == EmailThreadState.conversation_id,
        EmailMessage.is_deleted.is_(False),
        EmailMessage.content_status == "available",
    )
    remaining_exists = exists(select(EmailMessage.id).where(*remaining_conditions))
    latest_message_id = (
        select(EmailMessage.id)
        .where(*remaining_conditions)
        .order_by(
            EmailMessage.sent_at.desc().nulls_first(),
            EmailMessage.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    latest_document_id = (
        select(EmailMessage.document_id)
        .where(*remaining_conditions)
        .order_by(
            EmailMessage.sent_at.desc().nulls_first(),
            EmailMessage.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    threads = (
        update(EmailThreadState)
        .where(
            EmailThreadState.email_source_id.in_(source_ids),
            EmailThreadState.conversation_id.in_(affected_conversations),
        )
        .values(
            latest_message_id=latest_message_id,
            latest_evidence_id=latest_document_id,
            awaiting_party=case(
                (remaining_exists, "uncertain"),
                else_="none",
            ),
            due_at=None,
            status_version=func.coalesce(EmailThreadState.status_version, 0) + 1,
        )
        .execution_options(synchronize_session=False)
    )
    # Match the sync worker's derivative/source-record -> job fence lock order.
    # If the worker commits first, these updates invalidate its old evidence;
    # if this transaction wins, the final job fence makes its commit fail.
    return messages, attachments, documents, threads, jobs


def _local_source_scope_exclusion_statements(
    *,
    source_kind: str,
    account_id: UUID,
    organization_id: UUID,
    owner_id: UUID,
    source_id: UUID,
    selected: bool,
    window_start: datetime,
    window_end: datetime | None,
    now: datetime,
) -> tuple[object, object]:
    """Build tenant-fenced source-record and Document invalidation updates."""

    if source_kind == "calendar":
        source_model = CalendarSource
        record_model = CalendarEvent
        source_field = CalendarEvent.calendar_source_id
        authority = CalendarEvent.start_time >= _utc(window_start)
        if window_end is not None:
            authority = and_(
                authority,
                CalendarEvent.start_time < _utc(window_end),
            )
    elif source_kind == "reminder":
        source_model = ReminderSource
        record_model = ReminderItem
        source_field = ReminderItem.reminder_source_id
        timestamp_fields = (
            ReminderItem.provider_created_at,
            ReminderItem.provider_updated_at,
            ReminderItem.due_at,
            ReminderItem.completed_at,
        )
        dated_terms = []
        for field in timestamp_fields:
            term = and_(field.is_not(None), field >= _utc(window_start))
            if field.key == "provider_updated_at":
                term = and_(term, field != _UNIX_EPOCH)
            if window_end is not None:
                term = and_(term, field < _utc(window_end))
            dated_terms.append(term)
        authority = or_(
            *dated_terms,
            and_(
                ReminderItem.provider_created_at.is_(None),
                or_(
                    ReminderItem.provider_updated_at.is_(None),
                    ReminderItem.provider_updated_at == _UNIX_EPOCH,
                ),
                ReminderItem.due_at.is_(None),
                ReminderItem.completed_at.is_(None),
            ),
        )
    else:
        raise ValueError("local_scope_source_kind_invalid")

    source_ids = select(source_model.id).where(
        source_model.id == source_id,
        source_model.continuity_account_id == account_id,
        source_model.organization_id == organization_id,
        source_model.created_by == owner_id,
    )
    affected_conditions = [
        source_field.in_(source_ids),
        record_model.is_deleted.is_(False),
    ]
    if selected:
        affected_conditions.append(~authority)
    affected_ids = select(record_model.id).where(*affected_conditions)
    document_ids = select(record_model.document_id).where(
        *affected_conditions,
        record_model.document_id.is_not(None),
    )
    invalidated_tags = cast(
        func.coalesce(cast(Document.tags, JSONB), cast({}, JSONB)).op("||")(
            cast({"evidence_invalidated": True}, JSONB)
        ),
        JSON,
    )
    locked_document = Document.tags["locked"].as_boolean().is_(True)
    record_values = {
        "content_status": "scope_excluded",
        "scope_excluded_at": func.coalesce(record_model.scope_excluded_at, now),
    }
    if source_kind == "calendar":
        record_values.update(
            analysis_status="not_requested",
            analysis_error_code=None,
            analyzed_at=None,
        )
    records = (
        update(record_model)
        .where(record_model.id.in_(affected_ids))
        .values(**record_values)
        .execution_options(synchronize_session=False)
    )
    documents = (
        update(Document)
        .where(
            Document.organization_id == organization_id,
            Document.id.in_(document_ids),
        )
        .values(
            deleted_at=case(
                (locked_document, Document.deleted_at),
                else_=func.coalesce(Document.deleted_at, now),
            ),
            deleted_by=case(
                (locked_document, Document.deleted_by),
                else_=owner_id,
            ),
            deletion_reason=case(
                (locked_document, Document.deletion_reason),
                else_="continuity_scope_excluded",
            ),
            active_index_generation=None,
            chunk_count=0,
            is_processed=False,
            tags=invalidated_tags,
        )
        .execution_options(synchronize_session=False)
    )
    return records, documents


async def exclude_local_source_records(
    db: AsyncSession,
    **kwargs,
) -> int:
    changed = 0
    for statement in _local_source_scope_exclusion_statements(**kwargs):
        result = await db.execute(statement)
        changed += max(0, int(getattr(result, "rowcount", 0) or 0))
    return changed


async def exclude_email_records_before(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    owner_id: UUID,
    source_id: UUID,
    boundary: datetime,
    now: datetime | None = None,
) -> int:
    """Invalidate already-imported evidence without committing partial scope."""

    changed = 0
    for statement in _email_scope_narrowing_statements(
        account_id=account_id,
        organization_id=organization_id,
        owner_id=owner_id,
        source_id=source_id,
        boundary=boundary,
        now=now or datetime.now(timezone.utc),
    ):
        result = await db.execute(statement)
        changed += max(0, int(getattr(result, "rowcount", 0) or 0))
    return changed


async def update_account_scope(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    scope: ContinuityScopeUpdate,
) -> ContinuityScopeResult:
    account = await load_owned_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
        for_update=True,
    )
    if account is None:
        raise ContinuityAccountNotFound()
    if account.status != "connected":
        raise ContinuityAccountDisconnected()
    if account.provider == "macos_local":
        initial_sync_since, sync_until = normalize_local_continuity_window(
            initial_sync_since=scope.initial_sync_since,
            sync_until=scope.sync_until,
        )
        scope = scope.model_copy(
            update={
                "initial_sync_since": initial_sync_since,
                "sync_until": sync_until,
            }
        )
    elif (
        scope.sync_until is not None
        and _is_timezone_aware(scope.initial_sync_since)
        != _is_timezone_aware(scope.sync_until)
    ):
        # Legacy Microsoft scopes permit naive-naive and aware-aware windows,
        # but mixed values were never a valid comparable time range.
        raise ContinuityScopeInvalidTime("invalid_sync_window")

    email_sources = await _source_rows(db, EmailSource, account)
    calendar_sources = await _source_rows(db, CalendarSource, account)
    reminder_sources = (
        await _source_rows(db, ReminderSource, account)
        if "reminder" in set(account.channels)
        else []
    )
    current_scope = _scope_response(email_sources, calendar_sources, reminder_sources)
    if _scope_is_unchanged(current_scope, scope):
        # The account row was selected FOR UPDATE. Commit the read-only
        # transaction so identical concurrent PUTs do not retain that lock.
        await db.commit()
        return ContinuityScopeResult(
            requested_channels=tuple(
                channel
                for channel, selected in (
                    ("email", scope.email_collection_ids),
                    ("calendar", scope.calendar_collection_ids),
                    ("reminder", scope.reminder_collection_ids),
                )
                if selected
            ),
            scope_version=current_scope.scope_version,
        )
    if scope.expected_scope_version != current_scope.scope_version:
        raise ContinuityScopeConflict()

    requested_channels: tuple[Channel, ...] = tuple(
        channel
        for channel, selected in (
            ("email", scope.email_collection_ids),
            ("calendar", scope.calendar_collection_ids),
            ("reminder", scope.reminder_collection_ids),
        )
        if selected
    )
    if set(requested_channels).difference(account.channels):
        return ContinuityScopeResult(
            reauthorization_required=True,
            requested_channels=requested_channels,
            scope_version=current_scope.scope_version,
        )

    remote: list[RemoteCollection] = []
    if (
        scope.email_collection_ids
        or scope.calendar_collection_ids
        or scope.reminder_collection_ids
    ):
        access_token = await provider_access_token(
            db, account, commit_refresh=False
        )
        provider = _provider_for_account(account)
        if scope.email_collection_ids:
            remote.extend(await provider.list_mail_folders(access_token))
        if scope.calendar_collection_ids:
            remote.extend(await provider.list_calendars(access_token))
        if scope.reminder_collection_ids:
            remote.extend(await provider.list_reminder_lists(access_token))
    valid = {(row.channel, row.id): row for row in remote}
    requested = {
        *(("email", collection_id) for collection_id in scope.email_collection_ids),
        *(("calendar", collection_id) for collection_id in scope.calendar_collection_ids),
        *(("reminder", collection_id) for collection_id in scope.reminder_collection_ids),
    }
    if requested.difference(valid):
        raise ContinuityCollectionInvalid()

    checkpoint_result = await db.execute(
        select(ContinuitySyncCheckpoint).where(
            ContinuitySyncCheckpoint.account_id == account.id,
        ).with_for_update()
    )
    checkpoints = list(checkpoint_result.scalars().all())
    selected_by_channel = {
        "email": set(scope.email_collection_ids),
        "calendar": set(scope.calendar_collection_ids),
        "reminder": set(scope.reminder_collection_ids),
    }
    source_by_id = {
        **{row.id: row for row in email_sources},
        **{row.id: row for row in calendar_sources},
        **{row.id: row for row in reminder_sources},
    }

    def checkpoint_is_affected(checkpoint: ContinuitySyncCheckpoint) -> bool:
        selected = checkpoint.collection_id in selected_by_channel.get(
            checkpoint.source_kind,
            set(),
        )
        if not selected:
            return True
        source = source_by_id.get(checkpoint.source_id)
        if source is None:
            return True
        if _shared_scope_changed(source, scope):
            return True
        return (
            checkpoint.source_kind in {"calendar", "reminder"}
            and source.sync_until != scope.sync_until
        )

    affected = tuple(
        checkpoint
        for checkpoint in checkpoints
        if checkpoint_is_affected(checkpoint)
    )
    if affected and not scope.confirm_rebuild:
        return ContinuityScopeResult(
            requested_channels=requested_channels,
            checkpoint_reset_required=True,
            affected_checkpoint_ids=tuple(row.id for row in affected),
            scope_version=current_scope.scope_version,
        )

    email_by_collection = {row.provider_collection_id: row for row in email_sources}
    calendar_by_collection = {row.provider_collection_id: row for row in calendar_sources}
    reminder_by_collection = {
        row.provider_collection_id: row for row in reminder_sources
    }
    try:
        narrowing_now = datetime.now(timezone.utc)
        if affected:
            # Fence every old-scope writer before locking and invalidating its
            # source records/Documents. Checkpoint rows are already FOR UPDATE.
            await db.execute(
                _scope_job_fence_statement(
                    account_id=account.id,
                    organization_id=organization_id,
                    checkpoint_ids=tuple(row.id for row in affected),
                    now=narrowing_now,
                )
            )
        if account.provider == "macos_local":
            for source_kind, sources, selected_collections in (
                ("calendar", calendar_sources, set(scope.calendar_collection_ids)),
                ("reminder", reminder_sources, set(scope.reminder_collection_ids)),
            ):
                for source in sources:
                    selected = source.provider_collection_id in selected_collections
                    await exclude_local_source_records(
                        db,
                        source_kind=source_kind,
                        account_id=account.id,
                        organization_id=organization_id,
                        owner_id=user_id,
                        source_id=source.id,
                        selected=selected,
                        window_start=scope.initial_sync_since,
                        window_end=scope.sync_until,
                        now=narrowing_now,
                    )
        for collection_id in scope.email_collection_ids:
            source = email_by_collection.get(collection_id)
            if source is not None and _email_time_scope_narrowed(
                source.initial_sync_since, scope.initial_sync_since
            ):
                await exclude_email_records_before(
                    db,
                    account_id=account.id,
                    organization_id=organization_id,
                    owner_id=user_id,
                    source_id=source.id,
                    boundary=scope.initial_sync_since,
                    now=narrowing_now,
                )
            elif source is not None and _email_time_scope_changed(
                source.initial_sync_since, scope.initial_sync_since
            ):
                # Widening keeps retained rows intact, but an in-flight delta
                # still carries the old embedded filter and must not overwrite
                # the checkpoint reset after this transaction commits.
                await fence_email_scope_jobs(
                    db,
                    account_id=account.id,
                    organization_id=organization_id,
                    source_id=source.id,
                    now=narrowing_now,
                )
            if source is None:
                collection = valid[("email", collection_id)]
                source = EmailSource(
                    organization_id=organization_id,
                    created_by=user_id,
                    name=collection.name,
                    email_address=account.primary_email or "connected-account",
                    continuity_account_id=account.id,
                    provider_kind=account.provider,
                    provider_collection_id=collection_id,
                    imap_credential=None,
                    smtp_credential=None,
                    visibility="private",
                    allowed_user_ids=[str(user_id)],
                )
                db.add(source)
                email_sources.append(source)
            source.sync_folders = [collection_id]
            _apply_shared_scope(source, scope)
        for source in email_sources:
            if source.provider_collection_id not in scope.email_collection_ids:
                source.sync_enabled = False
                source.auto_sync = False
                source.status = "disconnected"

        for collection_id in scope.calendar_collection_ids:
            source = calendar_by_collection.get(collection_id)
            if source is None:
                collection = valid[("calendar", collection_id)]
                source = CalendarSource(
                    organization_id=organization_id,
                    created_by=user_id,
                    name=collection.name,
                    source_type=(
                        "macos_eventkit"
                        if account.provider == "macos_local"
                        else "microsoft_oauth"
                    ),
                    continuity_account_id=account.id,
                    provider_kind=account.provider,
                    provider_collection_id=collection_id,
                    oauth_provider=None,
                    oauth_token=None,
                    oauth_refresh_token=None,
                    visibility="private",
                    allowed_user_ids=[str(user_id)],
                )
                db.add(source)
                calendar_sources.append(source)
            source.sync_until = scope.sync_until
            _apply_shared_scope(source, scope)
        for source in calendar_sources:
            if source.provider_collection_id not in scope.calendar_collection_ids:
                source.sync_enabled = False
                source.auto_sync = False
                source.status = "disconnected"

        for collection_id in scope.reminder_collection_ids:
            source = reminder_by_collection.get(collection_id)
            if source is None:
                collection = valid[("reminder", collection_id)]
                source = ReminderSource(
                    organization_id=organization_id,
                    created_by=user_id,
                    name=collection.name,
                    continuity_account_id=account.id,
                    provider_kind="macos_eventkit",
                    provider_collection_id=collection_id,
                    source_read_only=True,
                    visibility="private",
                    allowed_user_ids=[str(user_id)],
                )
                db.add(source)
                reminder_sources.append(source)
            source.sync_until = scope.sync_until
            _apply_shared_scope(source, scope)
        for source in reminder_sources:
            if source.provider_collection_id not in scope.reminder_collection_ids:
                source.sync_enabled = False
                source.auto_sync = False
                source.status = "disconnected"

        for checkpoint in affected:
            checkpoint.cursor = None
            checkpoint.cursor_version = (checkpoint.cursor_version or 0) + 1
            checkpoint.last_error_code = None
        await db.flush()
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    return ContinuityScopeResult(
        requested_channels=requested_channels,
        affected_checkpoint_ids=tuple(row.id for row in affected),
        scope_version=_scope_response(
            email_sources, calendar_sources, reminder_sources
        ).scope_version,
    )
