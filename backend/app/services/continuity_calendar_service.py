"""Read-only calendar persistence and current-owner/current-ACL reads."""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.continuity_base import (
    RemoteCalendarEvent,
    RemoteChange,
    RemoteDateTime,
    TimeWindow,
)
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount, ContinuitySyncJob
from app.models.document import Document
from app.schemas.calendar import (
    CalendarEventDetail,
    CalendarEventPage,
    CalendarEventSource,
    CalendarEventSummary,
    CalendarParticipant,
    CalendarRecurrence,
)
from app.services.continuity_document_ingestion import (
    ContinuityDocumentCommand,
    soft_delete_continuity_document,
    upsert_continuity_document,
)
from app.services.continuity_normalization import (
    normalize_calendar_event,
    participant_scope_allows,
)
from app.services.cldr_windows_zones import WINDOWS_TO_IANA
from app.services.document_access import document_access_condition


BeforeCommit = Callable[[], Awaitable[None]]
MAX_CALENDAR_PAGE_SIZE = 100

@dataclass(frozen=True)
class CalendarChangeContext:
    account: ContinuityAccount
    source: CalendarSource
    job: ContinuitySyncJob
    owner_id: UUID
    window: TimeWindow
    before_commit: BeforeCommit | None = None


@dataclass(frozen=True)
class CalendarChangeResult:
    status: str
    event: CalendarEvent | None = None


class CalendarTimezoneInvalid(ValueError):
    code = "calendar_timezone_invalid"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _reset_analysis_state(event: CalendarEvent) -> None:
    event.analysis_status = "not_requested"
    event.analysis_error_code = None
    event.analyzed_at = None


async def _run_before_commit(context: CalendarChangeContext) -> None:
    if context.before_commit is not None:
        await context.before_commit()


def _safe_web_url(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value)
    return value if parsed.scheme.casefold() in {"http", "https"} and parsed.netloc else None


def _validate_context(context: CalendarChangeContext) -> None:
    source_window = (context.source.initial_sync_since, context.source.sync_until)
    if (
        context.account.organization_id != context.source.organization_id
        or context.account.id != context.source.continuity_account_id
        or context.account.created_by != context.owner_id
        or context.source.created_by != context.owner_id
        or context.job.organization_id != context.account.organization_id
        or context.job.account_id != context.account.id
        or context.job.source_kind != "calendar"
        or context.job.source_id != context.source.id
        or not context.source.provider_collection_id
        or source_window != (context.window.start, context.window.end)
    ):
        raise ValueError("calendar_change_context_mismatch")


def _zone(value: str | None) -> ZoneInfo:
    candidate = WINDOWS_TO_IANA.get(value or "", value or "UTC")
    try:
        return ZoneInfo(candidate)
    except ZoneInfoNotFoundError as exc:
        raise CalendarTimezoneInvalid("calendar_timezone_invalid") from exc


def _provider_datetime(value: RemoteDateTime | None) -> datetime | None:
    if value is None or not value.value:
        return None
    try:
        parsed = datetime.fromisoformat(value.value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("calendar_datetime_invalid") from exc
    provider_zone = _zone(value.time_zone)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=provider_zone)
    return parsed.astimezone(timezone.utc)


def _participant(value) -> dict | None:
    if value is None:
        return None
    return {
        "email": str(value.email).strip().casefold() if value.email else None,
        "name": value.name,
        "response_status": value.response_status,
    }


async def _event_by_provider_identity(
    db: AsyncSession, *, context: CalendarChangeContext, external_id: str
) -> CalendarEvent | None:
    return (
        await db.execute(
            select(CalendarEvent)
            .join(
                CalendarSource,
                CalendarEvent.calendar_source_id == CalendarSource.id,
            )
            .join(
                ContinuityAccount,
                CalendarSource.continuity_account_id == ContinuityAccount.id,
            )
            .where(
                CalendarEvent.calendar_source_id == context.source.id,
                CalendarEvent.external_id == external_id,
                CalendarSource.organization_id == context.account.organization_id,
                CalendarSource.created_by == context.owner_id,
                CalendarSource.continuity_account_id == context.account.id,
                ContinuityAccount.organization_id
                == context.account.organization_id,
                ContinuityAccount.created_by == context.owner_id,
            )
            .with_for_update(of=CalendarEvent)
        )
    ).scalar_one_or_none()


def _document_command(
    *,
    context: CalendarChangeContext,
    event: CalendarEvent,
    title: str,
    markdown: str,
    content_hash: str,
) -> ContinuityDocumentCommand:
    def link(document_id: UUID) -> None:
        event.document_id = document_id

    return ContinuityDocumentCommand(
        organization_id=context.account.organization_id,
        owner_id=context.owner_id,
        source_type="calendar",
        continuity_account_id=context.account.id,
        continuity_source_id=context.source.id,
        source_record_id=event.id,
        provider=context.account.provider,
        provider_external_id=event.external_id,
        title=title,
        markdown=markdown,
        content_hash=content_hash,
        link_document=link,
        source_id=str(context.source.id),
        source_thread_id=event.recurrence_master_id or event.external_id,
        occurred_at=event.start_time.isoformat() if event.start_time else None,
        source_location=event.web_url or event.location,
    )


def _cancellation_state(event: CalendarEvent) -> str:
    if event.is_deleted or event.status == "deleted":
        return "deleted"
    if event.status == "cancelled":
        return "cancelled"
    return "scheduled"


def _set_event_metadata(
    event: CalendarEvent,
    *,
    remote: RemoteCalendarEvent,
    normalized,
    change_version: str | None,
    start_time: datetime,
    end_time: datetime,
    original_start_time: datetime | None,
) -> None:
    event.provider_etag = change_version or remote.change_version
    event.web_url = _safe_web_url(remote.web_url)
    event.organizer = _participant(normalized.organizer)
    provider_updated_at = _provider_datetime(
        RemoteDateTime(remote.last_modified_at, "UTC")
    )
    if provider_updated_at is not None and (
        event.provider_updated_at is None
        or provider_updated_at > event.provider_updated_at
    ):
        event.provider_updated_at = provider_updated_at
    event.recurrence_master_id = remote.series_master_id
    event.original_start_time = original_start_time
    event.start_time_zone = remote.start.time_zone
    event.end_time_zone = remote.end.time_zone
    event.original_start_time_zone = (
        remote.original_start.time_zone if remote.original_start else None
    )
    event.title = normalized.title
    event.start_time = start_time
    event.end_time = end_time
    event.all_day = bool(remote.is_all_day)
    event.location = remote.location
    event.attendees = [
        _participant(participant) for participant in normalized.attendees
    ]
    event.related_persons = [
        participant.email
        for participant in normalized.attendees
        if participant.email
    ]


async def exclude_calendar_change(
    db: AsyncSession, *, change: RemoteChange, context: CalendarChangeContext
) -> CalendarChangeResult:
    """Remove current event evidence after a metadata-only scope rejection."""

    _validate_context(context)
    if not change.locator:
        raise ValueError("calendar_provider_locator_required")
    remote = change.record
    if not isinstance(remote, RemoteCalendarEvent):
        raise ValueError("calendar_scope_metadata_required")
    if remote.id != change.locator:
        raise ValueError("calendar_record_identity_mismatch")
    if remote.body_content is not None or remote.body_content_type is not None:
        raise ValueError("calendar_scope_metadata_required")
    try:
        event = await _event_by_provider_identity(
            db,
            context=context,
            external_id=change.locator,
        )
        if event is None:
            return CalendarChangeResult(status="unchanged")

        # Fail a stale worker before any state mutation or Task 7 command.
        await _run_before_commit(context)
        if event.content_status != "scope_excluded":
            event.scope_excluded_at = _utcnow()
        event.content_status = "scope_excluded"
        _reset_analysis_state(event)
        if event.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    event=event,
                    title=event.title,
                    markdown="# scope excluded\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        await _run_before_commit(context)
        await db.commit()
        return CalendarChangeResult(status="scope_excluded", event=event)
    except BaseException:
        await db.rollback()
        raise


async def mark_calendar_inaccessible(
    db: AsyncSession,
    *,
    provider_event_id: str,
    provider_locator: str,
    provider_version: str | None,
    provider_updated_at: datetime | None = None,
    context: CalendarChangeContext,
) -> CalendarChangeResult:
    """Invalidate current event evidence while retaining its provider identity."""

    _validate_context(context)
    if not provider_event_id or not provider_locator:
        raise ValueError("calendar_provider_identity_required")
    try:
        event = await _event_by_provider_identity(
            db,
            context=context,
            external_id=provider_event_id,
        )
        if event is None:
            await _run_before_commit(context)
            await db.commit()
            return CalendarChangeResult(status="unchanged")
        event.provider_etag = provider_version or event.provider_etag
        if provider_updated_at is not None and (
            event.provider_updated_at is None
            or provider_updated_at > event.provider_updated_at
        ):
            event.provider_updated_at = provider_updated_at
        event.status = "unavailable"
        # The frozen Task 6 check constraint has no temporary-unavailable
        # value. scope_excluded is the existing non-deletion current-evidence
        # invalidation state; status retains the operational distinction.
        event.content_status = "scope_excluded"
        event.scope_excluded_at = _utcnow()
        event.is_deleted = False
        event.deleted_at = None
        _reset_analysis_state(event)
        if event.document_id is not None:
            await soft_delete_continuity_document(
                db,
                command=_document_command(
                    context=context,
                    event=event,
                    title=event.title,
                    markdown="# calendar evidence unavailable\n",
                    content_hash="0" * 64,
                ),
                before_commit=context.before_commit,
            )
        await _run_before_commit(context)
        await db.commit()
        return CalendarChangeResult(status="unavailable", event=event)
    except BaseException:
        await db.rollback()
        raise


async def apply_calendar_change(
    db: AsyncSession,
    *,
    change: RemoteChange,
    context: CalendarChangeContext,
    provider_updated_at: datetime | None = None,
) -> CalendarChangeResult:
    """Apply one calendar delta item under its selected source and fixed window."""

    _validate_context(context)
    if not change.locator:
        raise ValueError("calendar_provider_locator_required")
    try:
        event = await _event_by_provider_identity(
            db,
            context=context,
            external_id=change.locator,
        )
        if change.change_type == "deleted":
            if event is None:
                return CalendarChangeResult(status="unchanged")
            if not event.is_deleted:
                event.deleted_at = _utcnow()
            event.is_deleted = True
            event.status = "deleted"
            event.content_status = "deleted"
            if provider_updated_at is not None and (
                event.provider_updated_at is None
                or provider_updated_at > event.provider_updated_at
            ):
                event.provider_updated_at = provider_updated_at
            event.scope_excluded_at = None
            _reset_analysis_state(event)
            if event.document_id is not None:
                await soft_delete_continuity_document(
                    db,
                    command=_document_command(
                        context=context,
                        event=event,
                        title=event.title,
                        markdown=event.description or "# deleted\n",
                        content_hash="0" * 64,
                    ),
                    before_commit=context.before_commit,
                )
            await _run_before_commit(context)
            await db.commit()
            return CalendarChangeResult(status="deleted", event=event)

        remote = change.record
        if not isinstance(remote, RemoteCalendarEvent):
            raise ValueError("calendar_remote_record_required")
        if remote.id != change.locator:
            raise ValueError("calendar_record_identity_mismatch")
        if not participant_scope_allows(
            remote,
            include_contacts=context.source.include_contacts or (),
            exclude_contacts=context.source.exclude_contacts or (),
            include_domains=context.source.include_domains or (),
            exclude_domains=context.source.exclude_domains or (),
        ):
            return CalendarChangeResult(status="skipped_filtered")

        start_time = _provider_datetime(remote.start)
        end_time = _provider_datetime(remote.end)
        if start_time is None or end_time is None or start_time >= end_time:
            raise ValueError("calendar_time_range_invalid")
        if end_time <= context.window.start or start_time >= context.window.end:
            return CalendarChangeResult(status="skipped_outside_window")
        original_start_time = _provider_datetime(remote.original_start)
        normalized = normalize_calendar_event(remote)
        created = event is None
        if event is None:
            event = CalendarEvent(
                calendar_source_id=context.source.id,
                external_id=remote.id,
                title=normalized.title,
                start_time=start_time,
                end_time=end_time,
            )
            db.add(event)

        prior_content_status = event.content_status

        _set_event_metadata(
            event,
            remote=remote,
            normalized=normalized,
            change_version=change.change_version,
            start_time=start_time,
            end_time=end_time,
            original_start_time=original_start_time,
        )
        event.is_deleted = False
        event.deleted_at = None
        event.scope_excluded_at = None
        await db.flush()

        if remote.is_cancelled:
            event.status = "cancelled"
            event.content_status = "cancelled"
            _reset_analysis_state(event)
            if event.document_id is not None:
                await soft_delete_continuity_document(
                    db,
                    command=_document_command(
                        context=context,
                        event=event,
                        title=event.title,
                        markdown=event.description or normalized.markdown,
                        content_hash="0" * 64,
                    ),
                    before_commit=context.before_commit,
                )
            await _run_before_commit(context)
            await db.commit()
            return CalendarChangeResult(status="cancelled", event=event)

        event.status = "confirmed"
        event.content_status = "available"
        event.description = normalized.markdown
        document_result = await upsert_continuity_document(
            db,
            command=_document_command(
                context=context,
                event=event,
                title=normalized.title,
                markdown=normalized.markdown,
                content_hash=normalized.body_hash,
            ),
            before_commit=context.before_commit,
        )
        if created or document_result.changed or prior_content_status != "available":
            _reset_analysis_state(event)
        await _run_before_commit(context)
        await db.commit()
        return CalendarChangeResult(
            status="created"
            if created
            else (
                "updated"
                if document_result.changed or prior_content_status != "available"
                else "unchanged"
            ),
            event=event,
        )
    except BaseException:
        await db.rollback()
        raise


def _encode_cursor(event: CalendarEvent) -> str:
    payload = {"start_time": event.start_time.isoformat(), "id": str(event.id)}
    return (
        base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode()
        )
        .decode()
        .rstrip("=")
    )


def _decode_cursor(value: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        payload = json.loads(raw)
        return datetime.fromisoformat(payload["start_time"]), UUID(payload["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_calendar_cursor") from exc


def _summary(event, document, source, account) -> CalendarEventSummary:
    evidence_available = document is not None
    return CalendarEventSummary(
        id=event.id,
        calendar_source_id=source.id if evidence_available else None,
        account_id=account.id if evidence_available else None,
        external_id=event.external_id if evidence_available else None,
        title=event.title if evidence_available else None,
        start_time=event.start_time if evidence_available else None,
        end_time=event.end_time if evidence_available else None,
        start_time_zone=event.start_time_zone if evidence_available else None,
        end_time_zone=event.end_time_zone if evidence_available else None,
        all_day=bool(event.all_day) if evidence_available else None,
        location=event.location if evidence_available else None,
        status=event.status if evidence_available else None,
        cancellation_state=_cancellation_state(event),
        related_project=event.related_project if evidence_available else None,
        evidence_status="available" if evidence_available else "evidence_unavailable",
        web_url=event.web_url if evidence_available else None,
        document_id=document.id if evidence_available else None,
    )


async def list_visible_calendar_events(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
    account_id: UUID | None = None,
    calendar_id: UUID | None = None,
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    project: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    page_size: int = 50,
) -> CalendarEventPage:
    bounded = min(MAX_CALENDAR_PAGE_SIZE, max(1, int(page_size)))
    current_document = and_(
        CalendarEvent.document_id == Document.id,
        Document.deleted_at.is_(None),
        document_access_condition(
            organization_id,
            user_id,
            role,
            document_id=CalendarEvent.document_id,
        ),
    )
    statement = (
        select(CalendarEvent, Document, CalendarSource, ContinuityAccount)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .join(
            ContinuityAccount,
            CalendarSource.continuity_account_id == ContinuityAccount.id,
        )
        .outerjoin(Document, current_document)
        .where(
            CalendarSource.organization_id == organization_id,
            CalendarSource.created_by == user_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            CalendarEvent.content_status != "scope_excluded",
        )
    )
    if account_id is not None:
        statement = statement.where(ContinuityAccount.id == account_id)
    if calendar_id is not None:
        statement = statement.where(CalendarEvent.calendar_source_id == calendar_id)
    if time_from is not None:
        statement = statement.where(CalendarEvent.end_time > time_from)
    if time_to is not None:
        statement = statement.where(CalendarEvent.start_time < time_to)
    if project:
        statement = statement.where(CalendarEvent.related_project == project)
    if status == "deleted":
        statement = statement.where(CalendarEvent.is_deleted.is_(True))
    else:
        statement = statement.where(CalendarEvent.is_deleted.is_(False))
        if status:
            statement = statement.where(CalendarEvent.status == status)
    if cursor:
        cursor_start, cursor_id = _decode_cursor(cursor)
        statement = statement.where(
            or_(
                CalendarEvent.start_time > cursor_start,
                and_(
                    CalendarEvent.start_time == cursor_start,
                    CalendarEvent.id > cursor_id,
                ),
            )
        )
    statement = statement.order_by(
        CalendarEvent.start_time.asc(), CalendarEvent.id.asc()
    ).limit(bounded + 1)
    rows = list((await db.execute(statement)).all())
    visible = rows[:bounded]
    next_cursor = _encode_cursor(visible[-1][0]) if len(rows) > bounded else None
    return CalendarEventPage(
        items=tuple(_summary(*row) for row in visible),
        next_cursor=next_cursor,
        page_size=bounded,
    )


def _participant_response(value: dict | None) -> CalendarParticipant | None:
    if not value:
        return None
    return CalendarParticipant(
        email=value.get("email"),
        name=value.get("name"),
        response_status=value.get("response_status") or value.get("status"),
    )


async def get_visible_calendar_event(
    db: AsyncSession,
    *,
    event_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    role: Any,
) -> CalendarEventDetail | None:
    current_document = and_(
        CalendarEvent.document_id == Document.id,
        Document.deleted_at.is_(None),
        document_access_condition(
            organization_id,
            user_id,
            role,
            document_id=CalendarEvent.document_id,
        ),
    )
    statement = (
        select(CalendarEvent, CalendarSource, ContinuityAccount, Document)
        .join(CalendarSource, CalendarEvent.calendar_source_id == CalendarSource.id)
        .join(
            ContinuityAccount,
            CalendarSource.continuity_account_id == ContinuityAccount.id,
        )
        .outerjoin(Document, current_document)
        .where(
            CalendarEvent.id == event_id,
            CalendarEvent.content_status != "scope_excluded",
            CalendarSource.organization_id == organization_id,
            CalendarSource.created_by == user_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
        )
    )
    result = await db.execute(statement)
    if hasattr(result, "one_or_none"):
        row = result.one_or_none()
    else:
        # Compatibility with the pre-Task-9 cross-organization boundary fake,
        # which can only represent an empty scalar result. Real SQLAlchemy
        # tuple results always take the branch above.
        scalar = result.scalar_one_or_none()
        if scalar is not None:
            raise TypeError("calendar_detail_result_shape_invalid")
        row = None
    if row is None:
        return None
    event, source, account, document = row
    summary = _summary(event, document, source, account)
    evidence_available = document is not None
    return CalendarEventDetail(
        **summary.model_dump(),
        description=document.content if evidence_available else None,
        organizer=_participant_response(event.organizer)
        if evidence_available
        else None,
        attendees=tuple(
            response
            for value in (event.attendees or ())
            if (response := _participant_response(value)) is not None
        )
        if evidence_available
        else (),
        recurrence=CalendarRecurrence(
            master_external_id=event.recurrence_master_id,
            original_start_time=event.original_start_time,
            original_start_time_zone=event.original_start_time_zone,
            is_instance=bool(
                event.recurrence_master_id or event.original_start_time
            ),
        ) if evidence_available else None,
        source=CalendarEventSource(
            account_id=account.id,
            calendar_id=source.id,
            calendar_name=source.name,
            provider=account.provider,
            provider_collection_id=source.provider_collection_id,
            provider_external_id=event.external_id,
            provider_etag=event.provider_etag,
            provider_updated_at=event.provider_updated_at,
            web_url=event.web_url,
        ) if evidence_available else None,
        content_hash=document.content_hash if evidence_available else None,
        document_version=document.version if evidence_available else None,
        index_generation=document.active_index_generation
        if evidence_available
        else None,
        related_memories=(),
        continuity_items=(),
        pre_meeting_candidates=(),
    )
