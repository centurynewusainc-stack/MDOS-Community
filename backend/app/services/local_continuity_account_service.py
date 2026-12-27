"""Credential-free local account, permission status, and metadata preview."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connectors.continuity_base import ProviderError, RemoteCollection
from app.connectors.continuity_registry import get_continuity_provider
from app.connectors.macos_bridge import MacOSBridgeClient
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import ContinuityAccount, ContinuitySyncJob
from app.models.email_source import EmailMessage, EmailSource
from app.models.reminder_source import ReminderItem, ReminderSource
from app.schemas.local_continuity import (
    LocalCollectionPreview,
    LocalContinuityPreviewResponse,
    LocalContinuityStatusResponse,
    LocalPermissionStatus,
    LocalPermissionRequestResponse,
    LocalChannelAccountStatusResponse,
    LocalChannelJobStatus,
    LocalChannelRescanResponse,
    LocalChannelStatus,
)
from app.services.continuity_account_service import (
    ContinuityAccountDisconnected,
    ContinuityAccountNotFound,
    LocalContinuityInvalidTime,
    normalize_local_continuity_window,
    provider_access_token,
)
from app.services.continuity_disconnect_service import disconnect_cleanup_retryable
from app.services.continuity_sync_service import enqueue_account_continuity_syncs


_SOURCE_CHANNELS = (
    ("apple_mail", "email"),
    ("macos_calendar", "calendar"),
    ("macos_reminder", "reminder"),
)
_PERMISSIONS = {"not_determined", "denied", "authorized"}
_CHANNEL_MODELS = {
    "apple_mail": ("email", EmailSource, EmailMessage, EmailMessage.email_source_id),
    "macos_calendar": (
        "calendar",
        CalendarSource,
        CalendarEvent,
        CalendarEvent.calendar_source_id,
    ),
    "macos_reminder": (
        "reminder",
        ReminderSource,
        ReminderItem,
        ReminderItem.reminder_source_id,
    ),
}


class LocalContinuityUnavailable(RuntimeError):
    code = "bridge_unavailable"


class LocalContinuityPermissionRequired(RuntimeError):
    code = "permission_required"


class LocalContinuityCleanupIncomplete(RuntimeError):
    code = "disconnect_cleanup_incomplete"


class LocalContinuityChannelNotConfigured(RuntimeError):
    code = "local_channel_not_configured"


class LocalContinuityChannelPaused(RuntimeError):
    code = "local_channel_paused"


def _cleanup_allows_reconnect(account: ContinuityAccount) -> bool:
    return not (
        account.disconnect_policy == "delete_imported"
        and (
            account.disconnect_cleanup_status != "completed"
            or account.disconnect_cleanup_error_code is not None
            or account.disconnect_cleanup_lease_owner is not None
            or account.disconnect_cleanup_lease_expires_at is not None
        )
    )


def _is_owner_device_unique_conflict(exc: IntegrityError) -> bool:
    candidate = exc.orig
    while candidate is not None:
        sqlstate = getattr(candidate, "sqlstate", None) or getattr(
            candidate, "pgcode", None
        )
        constraint = getattr(candidate, "constraint_name", None)
        diagnostic = getattr(candidate, "diag", None)
        if constraint is None and diagnostic is not None:
            constraint = getattr(diagnostic, "constraint_name", None)
        if (
            sqlstate == "23505"
            and constraint == "uq_continuity_accounts_owner_provider_account"
        ):
            return True
        candidate = getattr(candidate, "__cause__", None)
    return False


def _bridge_client() -> MacOSBridgeClient:
    return MacOSBridgeClient(
        bridge_path=settings.MACOS_CONTINUITY_BRIDGE_PATH,
        deployment_profile=settings.DEPLOYMENT_PROFILE,
        timeout_seconds=settings.MACOS_CONTINUITY_TIMEOUT_SECONDS,
    )


def _provider():
    return get_continuity_provider("macos_local", allow_local=True)


async def local_macos_status(*, bridge=None) -> LocalContinuityStatusResponse:
    """Read existing authorization state; native status never requests access."""

    client = bridge or _bridge_client()
    sources: list[LocalPermissionStatus] = []
    try:
        for source_kind, channel in _SOURCE_CHANNELS:
            try:
                payload = await client.call(method="status", source_kind=source_kind)
            except ProviderError as exc:
                if source_kind == "apple_mail" and exc.code == "mail_not_running":
                    sources.append(
                        LocalPermissionStatus(
                            source_kind=source_kind,
                            channel=channel,
                            permission="not_determined",
                            available=False,
                        )
                    )
                    continue
                raise
            if set(payload) != {"available", "permission"}:
                raise ProviderError("bridge_invalid_response")
            available = payload.get("available")
            permission = payload.get("permission")
            if not isinstance(available, bool) or permission not in _PERMISSIONS:
                raise ProviderError("bridge_invalid_response")
            sources.append(
                LocalPermissionStatus(
                    source_kind=source_kind,
                    channel=channel,
                    permission=permission,
                    available=available,
                )
            )
    except ProviderError:
        return LocalContinuityStatusResponse(
            bridge_available=False,
            sources=(),
            error_code="bridge_unavailable",
        )
    return LocalContinuityStatusResponse(
        bridge_available=True,
        sources=tuple(sources),
    )


async def request_local_macos_permission(
    *, source_kind: str, bridge=None
) -> LocalPermissionRequestResponse:
    """Request one permission only after an explicit authenticated API action."""

    channels = dict(_SOURCE_CHANNELS)
    channel = channels.get(source_kind)
    if channel is None:
        raise ValueError("invalid_local_source_kind")
    client = bridge or _bridge_client()
    try:
        request_payload = await client.call(
            method="request_permission", source_kind=source_kind
        )
    except ProviderError as exc:
        mail_not_running = (
            source_kind == "apple_mail" and exc.code == "mail_not_running"
        )
        return LocalPermissionRequestResponse(
            source_kind=source_kind,
            channel=channel,
            request_supported=True,
            prompt_attempted=False,
            permission=None,
            available=False,
            action_required=("open_mail_and_retry" if mail_not_running else None),
            error_code=("mail_not_running" if mail_not_running else "bridge_unavailable"),
        )
    if set(request_payload) != {
        "available", "permission", "permission_request_acknowledged"
    }:
        raise LocalContinuityUnavailable()
    acknowledged = request_payload.get("permission_request_acknowledged")
    if not isinstance(acknowledged, bool):
        raise LocalContinuityUnavailable()
    try:
        payload = await client.call(method="status", source_kind=source_kind)
    except ProviderError as exc:
        mail_not_running = (
            source_kind == "apple_mail" and exc.code == "mail_not_running"
        )
        return LocalPermissionRequestResponse(
            source_kind=source_kind,
            channel=channel,
            request_supported=True,
            prompt_attempted=acknowledged,
            permission=None,
            available=False,
            action_required=("open_mail_and_retry" if mail_not_running else None),
            error_code=("mail_not_running" if mail_not_running else "bridge_unavailable"),
        )
    if set(payload) != {"available", "permission"}:
        raise LocalContinuityUnavailable()
    available = payload.get("available")
    permission = payload.get("permission")
    if not isinstance(available, bool) or permission not in _PERMISSIONS:
        raise LocalContinuityUnavailable()
    return LocalPermissionRequestResponse(
        source_kind=source_kind,
        channel=channel,
        request_supported=True,
        prompt_attempted=acknowledged,
        permission=permission,
        available=available,
    )


async def _owned_local_account(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    for_update: bool = False,
) -> ContinuityAccount:
    statement = select(ContinuityAccount).where(
        ContinuityAccount.id == account_id,
        ContinuityAccount.organization_id == organization_id,
        ContinuityAccount.created_by == user_id,
        ContinuityAccount.provider == "macos_local",
    )
    if for_update:
        statement = statement.with_for_update()
    account = (await db.execute(statement)).scalar_one_or_none()
    if (
        account is None
        or account.id != account_id
        or account.organization_id != organization_id
        or account.created_by != user_id
        or account.provider != "macos_local"
    ):
        raise ContinuityAccountNotFound()
    return account


async def _channel_sources(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    source_kind: str,
    for_update: bool = False,
) -> tuple[EmailSource | CalendarSource | ReminderSource, ...]:
    config = _CHANNEL_MODELS.get(source_kind)
    if config is None:
        raise ValueError("invalid_local_source_kind")
    _channel, model, _record_model, _source_column = config
    statement = select(model).where(
        model.continuity_account_id == account.id,
        model.organization_id == account.organization_id,
        model.created_by == account.created_by,
    )
    if for_update:
        statement = statement.with_for_update()
    rows = tuple((await db.execute(statement)).scalars().all())
    return tuple(
        row
        for row in rows
        if row.continuity_account_id == account.id
        and row.organization_id == account.organization_id
        and row.created_by == account.created_by
    )


def _current_record_conditions(source_kind: str, record_model):
    if source_kind == "apple_mail":
        return (
            record_model.is_deleted.is_(False),
            record_model.content_status == "available",
        )
    if source_kind == "macos_calendar":
        return (
            record_model.is_deleted.is_(False),
            record_model.content_status.notin_(
                ("scope_excluded", "cancelled", "deleted")
            ),
        )
    return (
        record_model.is_deleted.is_(False),
        record_model.content_status.notin_(
            ("scope_excluded", "unavailable", "deleted")
        ),
    )


async def _channel_status(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    source_kind: str,
    sources: tuple[EmailSource | CalendarSource | ReminderSource, ...] | None = None,
) -> LocalChannelStatus:
    channel, _model, record_model, source_column = _CHANNEL_MODELS[source_kind]
    rows = sources if sources is not None else await _channel_sources(
        db, account=account, source_kind=source_kind
    )
    source_ids = tuple(row.id for row in rows)
    latest_job = None
    record_count = None
    if source_ids:
        job = (
            await db.execute(
                select(ContinuitySyncJob)
                .where(
                    ContinuitySyncJob.account_id == account.id,
                    ContinuitySyncJob.organization_id == account.organization_id,
                    ContinuitySyncJob.source_kind == channel,
                    ContinuitySyncJob.source_id.in_(source_ids),
                )
                .order_by(
                    ContinuitySyncJob.created_at.desc(),
                    ContinuitySyncJob.id.desc(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if (
            job is not None
            and job.account_id == account.id
            and job.organization_id == account.organization_id
            and job.source_kind == channel
            and job.source_id in source_ids
        ):
            latest_job = LocalChannelJobStatus(
                id=job.id,
                status=job.status,
                failed_count=int(job.failed_count or 0),
                created_at=job.created_at,
                started_at=job.started_at,
                completed_at=job.completed_at,
            )
        record_count = int(
            (
                await db.execute(
                    select(func.count(record_model.id)).where(
                        source_column.in_(source_ids),
                        *_current_record_conditions(source_kind, record_model),
                    )
                )
            ).scalar_one()
            or 0
        )
    last_sync_values = [
        row.last_sync_at for row in rows if row.last_sync_at is not None
    ]
    return LocalChannelStatus(
        source_kind=source_kind,
        channel=channel,
        source_ids=source_ids,
        sync_enabled=(
            all(bool(row.sync_enabled) and row.status == "connected" for row in rows)
            if rows
            else None
        ),
        last_sync_at=max(last_sync_values) if last_sync_values else None,
        record_count=record_count,
        latest_job=latest_job,
    )


async def get_local_macos_channel_status(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
) -> LocalChannelAccountStatusResponse:
    account = await _owned_local_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
    )
    channels: list[LocalChannelStatus] = []
    for source_kind, _channel in _SOURCE_CHANNELS:
        channels.append(
            await _channel_status(
                db, account=account, source_kind=source_kind
            )
        )
    stored_cleanup_error = account.disconnect_cleanup_error_code
    cleanup_error = None if stored_cleanup_error is None else "cleanup_failed"
    return LocalChannelAccountStatusResponse(
        account_id=account.id,
        status=account.status,
        cleanup_status=account.disconnect_cleanup_status,
        cleanup_error_code=cleanup_error,
        cleanup_retryable=disconnect_cleanup_retryable(account),
        channels=tuple(channels),
    )


def _channel_job_fence_statement(
    *,
    account: ContinuityAccount,
    channel: str,
    source_ids: tuple[UUID, ...],
    now: datetime,
):
    return (
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.account_id == account.id,
            ContinuitySyncJob.organization_id == account.organization_id,
            ContinuitySyncJob.source_kind == channel,
            ContinuitySyncJob.source_id.in_(source_ids),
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
            error_summary="channel_paused",
        )
        .execution_options(synchronize_session=False)
    )


async def set_local_macos_channel_enabled(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    source_kind: str,
    sync_enabled: bool,
) -> LocalChannelStatus:
    account = await _owned_local_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
        for_update=True,
    )
    if account.status != "connected":
        raise ContinuityAccountDisconnected()
    sources = await _channel_sources(
        db, account=account, source_kind=source_kind, for_update=True
    )
    if not sources:
        raise LocalContinuityChannelNotConfigured()
    channel = _CHANNEL_MODELS[source_kind][0]
    for source in sources:
        source.sync_enabled = sync_enabled
        source.status = "connected" if sync_enabled else "paused"
    if not sync_enabled:
        await db.execute(
            _channel_job_fence_statement(
                account=account,
                channel=channel,
                source_ids=tuple(source.id for source in sources),
                now=datetime.now(timezone.utc),
            )
        )
    await db.commit()
    return await _channel_status(
        db, account=account, source_kind=source_kind, sources=sources
    )


async def rescan_local_macos_channel(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    source_kind: str,
) -> LocalChannelRescanResponse:
    account = await _owned_local_account(
        db,
        account_id=account_id,
        organization_id=organization_id,
        user_id=user_id,
        for_update=True,
    )
    if account.status != "connected":
        raise ContinuityAccountDisconnected()
    sources = await _channel_sources(
        db, account=account, source_kind=source_kind, for_update=True
    )
    if not sources:
        raise LocalContinuityChannelNotConfigured()
    if any(
        not bool(source.sync_enabled) or source.status != "connected"
        for source in sources
    ):
        raise LocalContinuityChannelPaused()
    source_ids = tuple(source.id for source in sources)
    jobs = await enqueue_account_continuity_syncs(
        db,
        account=account,
        requested_by=user_id,
        source_ids=source_ids,
    )
    current = await _channel_status(
        db, account=account, source_kind=source_kind, sources=sources
    )
    return LocalChannelRescanResponse(
        **current.model_dump(),
        job_ids=tuple(job.id for job in jobs),
    )


async def connect_local_macos_account(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    provider=None,
    bridge=None,
    local_device_id: str | None = None,
) -> ContinuityAccount:
    client_status = await local_macos_status(bridge=bridge)
    if not client_status.bridge_available:
        raise LocalContinuityUnavailable()
    if any(
        row.permission != "authorized" or not row.available
        for row in client_status.sources
    ):
        raise LocalContinuityPermissionRequired("permission_required")

    device_id = (local_device_id or settings.LOCAL_DEVICE_ID).strip()
    local_provider = provider or _provider()
    identity = await local_provider.account_identity("local-macos-session")
    if identity.provider_account_id != device_id:
        raise LocalContinuityUnavailable()

    result = await db.execute(
        select(ContinuityAccount)
        .where(
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            ContinuityAccount.provider == "macos_local",
            ContinuityAccount.external_account_id == device_id,
        )
        .with_for_update()
    )
    account = result.scalar_one_or_none()
    if account is not None and (
        account.organization_id != organization_id or account.created_by != user_id
    ):
        account = None
    created = account is None
    if created:
        account = ContinuityAccount(
            organization_id=organization_id,
            created_by=user_id,
            provider="macos_local",
            external_account_id=device_id,
        )
        db.add(account)
    elif not _cleanup_allows_reconnect(account):
        raise LocalContinuityCleanupIncomplete("disconnect_cleanup_incomplete")

    _restore_connected_account(account, display_name=identity.display_name)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if not created or not _is_owner_device_unique_conflict(exc):
            raise
        # A missing row cannot be locked. If a concurrent request inserted the
        # same owner/device unique key, discard this transaction and load the
        # committed winner instead of surfacing a duplicate-key 500.
        result = await db.execute(
            select(ContinuityAccount)
            .where(
                ContinuityAccount.organization_id == organization_id,
                ContinuityAccount.created_by == user_id,
                ContinuityAccount.provider == "macos_local",
                ContinuityAccount.external_account_id == device_id,
            )
            .with_for_update()
        )
        account = result.scalar_one_or_none()
        if account is None:
            raise LocalContinuityUnavailable() from None
        if not _cleanup_allows_reconnect(account):
            raise LocalContinuityCleanupIncomplete(
                "disconnect_cleanup_incomplete"
            )
        _restore_connected_account(account, display_name=identity.display_name)
        await db.flush()
    await db.commit()
    return account


def _restore_connected_account(
    account: ContinuityAccount, *, display_name: str | None
) -> None:
    now = datetime.now(timezone.utc)
    account.primary_email = None
    account.display_name = display_name
    account.channels = ["email", "calendar", "reminder"]
    account.granted_scopes = []
    account.credential = None
    account.credential_expires_at = None
    account.status = "connected"
    account.last_error_code = None
    account.connected_at = now
    account.disconnected_at = None
    account.disconnect_policy = None
    account.disconnect_requested_by = None
    account.disconnect_cleanup_status = None
    account.disconnect_cleanup_started_at = None
    account.disconnect_cleanup_completed_at = None
    account.disconnect_cleanup_error_code = None
    account.disconnect_cleanup_lease_owner = None
    account.disconnect_cleanup_lease_expires_at = None
    account.disconnect_cleanup_heartbeat_at = None
    account.provider_revoke_status = None
    account.provider_revoke_attempted_at = None
    account.provider_revoke_completed_at = None
    account.provider_revoke_error_code = None


async def preview_local_macos_collections(
    db: AsyncSession,
    *,
    account_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    initial_sync_since: datetime | None = None,
    provider=None,
    now: datetime | None = None,
) -> LocalContinuityPreviewResponse:
    result = await db.execute(
        select(ContinuityAccount).where(
            ContinuityAccount.id == account_id,
            ContinuityAccount.organization_id == organization_id,
            ContinuityAccount.created_by == user_id,
            ContinuityAccount.provider == "macos_local",
        )
    )
    account = result.scalar_one_or_none()
    if (
        account is None
        or account.organization_id != organization_id
        or account.created_by != user_id
        or account.provider != "macos_local"
    ):
        raise ContinuityAccountNotFound()
    if account.status != "connected":
        raise ContinuityAccountDisconnected()

    boundary, _ = normalize_local_continuity_window(
        initial_sync_since=initial_sync_since,
        now=now,
    )

    local_provider = provider or _provider()
    marker = await provider_access_token(db, account)
    collections: list[RemoteCollection] = []
    collections.extend(await local_provider.list_mail_folders(marker))
    collections.extend(await local_provider.list_calendars(marker))
    collections.extend(await local_provider.list_reminder_lists(marker))
    return LocalContinuityPreviewResponse(
        account_id=account.id,
        initial_sync_since=boundary,
        collections=tuple(
            LocalCollectionPreview(
                id=collection.id,
                name=collection.name,
                channel=collection.channel,
                estimated_count=None,
            )
            for collection in collections
        ),
    )
