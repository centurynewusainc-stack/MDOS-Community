"""Recoverable, per-checkpoint continuity synchronization.

This module owns job durability and cursor ordering. Email/calendar persistence
remains isolated behind a narrow dispatcher so metadata filtering can happen
before any body, description, or attachment fetch.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connectors.continuity_base import (
    ProviderError,
    RemoteCalendarEvent,
    RemoteChange,
    RemoteChangeSet,
    RemoteEmail,
    RemoteReminder,
    TimeWindow,
)
from app.connectors.macos_continuity import MacOSRemoteChange, MacOSRemoteChangePage
from app.connectors.continuity_registry import get_continuity_provider
from app.database import async_session
from app.models.calendar_source import CalendarEvent, CalendarSource
from app.models.continuity import (
    ContinuityAccount,
    ContinuitySyncCheckpoint,
    ContinuitySyncJob,
    ContinuitySyncJobItem,
)
from app.models.email_source import EmailMessage, EmailSource
from app.models.reminder_source import ReminderItem, ReminderSource
from app.services.continuity_account_service import provider_access_token
from app.services.continuity_normalization import participant_scope_allows
from app.services.continuity_oauth_service import (
    ContinuityOAuthError,
    credential_payload,
    refresh_account_tokens,
)


logger = logging.getLogger("mdos.continuity_sync")

MAX_LEASE_SECONDS = 300
DEFAULT_LEASE_SECONDS = 120
MAX_RETRY_AFTER_SECONDS = 3600
_TERMINAL_ITEM_STATUSES = frozenset({"succeeded", "skipped", "retry"})

Dispatcher = Callable[..., Awaitable[str | None]]
TokenRefresher = Callable[[AsyncSession, ContinuityAccount], Awaitable[object]]
Clock = Callable[[], datetime]

SOURCE_MODELS = {
    "email": EmailSource,
    "calendar": CalendarSource,
    "reminder": ReminderSource,
}
PROVIDER_CHANGE_METHODS = {
    "email": "email_changes",
    "calendar": "calendar_changes",
    "reminder": "reminder_changes",
}
PROVIDER_RECORD_METHODS = {
    "email": "email_record",
    "calendar": "calendar_record",
    "reminder": "reminder_record",
}
PROVIDER_METADATA_METHODS = {
    "email": "email_metadata",
    "calendar": "calendar_metadata",
    "reminder": "reminder_record",
}
_LOCAL_CHECKPOINT_V2_KEYS = frozenset(
    {
        "v",
        "source_kind",
        "collection_id",
        "window_start",
        "window_end",
        "native_cursor",
        "terminal",
        "snapshot_phase",
        "initial_snapshot_complete",
    }
)
_LOCAL_CHECKPOINT_KEYS = frozenset(
    {
        "v",
        "source_kind",
        "collection_id",
        "window_start",
        "window_end",
        "native_cursor",
        "terminal",
        "snapshot_phase",
        "initial_snapshot_complete",
        "last_undated_authority_at",
        "undated_authority_round",
        "stable_present",
        "replay_active",
        "replay_window_start",
        "replay_window_end",
        "replay_cursor_reset",
    }
)
_LOCAL_SNAPSHOT_PHASES = frozenset({"scanning", "replaying", "complete"})
_LOCAL_CHECKPOINT_VERSION = 4
_LOCAL_NATIVE_CURSOR_MAX_BYTES = 8192
_LOCAL_CHECKPOINT_MAX_BYTES = 11000
LOCAL_UNDATED_AUTHORITY_INTERVAL = timedelta(hours=24)
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _terminal_cursor_valid(source_kind: str, native_cursor: object) -> bool:
    if source_kind in {"email", "reminder"}:
        return isinstance(native_cursor, str) and bool(native_cursor)
    return source_kind == "calendar" and native_cursor is None


def _utf8_size(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeError as exc:
        raise LocalCheckpointInvalid() from exc


class ContinuityDispatchError(RuntimeError):
    """Stable channel-dispatch failure that is safe to persist."""

    def __init__(self, code: str, *, retryable: bool):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


class CalendarWindowMismatch(RuntimeError):
    code = "checkpoint_rebuild_required"


class ContinuityLeaseLost(RuntimeError):
    code = "continuity_lease_lost"


class LocalCheckpointInvalid(RuntimeError):
    code = "checkpoint_rebuild_required"


@dataclass(frozen=True)
class LocalCheckpointState:
    source_kind: str
    collection_id: str
    window_start: datetime
    window_end: datetime
    native_cursor: str | None
    terminal: bool
    snapshot_phase: str
    initial_snapshot_complete: bool
    last_undated_authority_at: datetime | None = None
    undated_authority_round: bool = False
    stable_present: bool = True
    replay_active: bool = False
    replay_window_start: datetime | None = None
    replay_window_end: datetime | None = None
    replay_cursor_reset: bool = False


@dataclass(frozen=True)
class LocalProviderRound:
    page: MacOSRemoteChangePage
    state: LocalCheckpointState
    window: TimeWindow
    page_input_cursor: str | None
    undated_authority_round: bool

    def __iter__(self):
        # Preserve the existing private helper's three-value test/debug contract.
        yield self.page
        yield self.state
        yield self.window


@dataclass(frozen=True)
class LocalProviderChange:
    native_change_type: str
    provider_identity: str
    native_locator: str
    updated_at: str | None
    remote_change: RemoteChange


def _aware_utc(value: object) -> datetime:
    if not isinstance(value, str):
        raise LocalCheckpointInvalid()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise LocalCheckpointInvalid() from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise LocalCheckpointInvalid()
    return parsed.astimezone(timezone.utc)


def _checkpoint_utc(value: object) -> datetime:
    if not isinstance(value, str):
        raise LocalCheckpointInvalid()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise LocalCheckpointInvalid() from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise LocalCheckpointInvalid()
    return parsed.astimezone(timezone.utc)


def encode_local_checkpoint(state: LocalCheckpointState) -> str:
    cursor_bytes = _utf8_size(state.native_cursor) if isinstance(state.native_cursor, str) else 0
    replay_window_valid = (
        isinstance(state.replay_window_start, datetime)
        and isinstance(state.replay_window_end, datetime)
        and state.replay_window_start.tzinfo is not None
        and state.replay_window_end.tzinfo is not None
        and state.replay_window_start.utcoffset() is not None
        and state.replay_window_end.utcoffset() is not None
        and state.replay_window_start < state.replay_window_end
    )
    if (
        state.source_kind not in SOURCE_MODELS
        or not isinstance(state.collection_id, str)
        or not state.collection_id
        or not isinstance(state.window_start, datetime)
        or not isinstance(state.window_end, datetime)
        or state.window_start.tzinfo is None
        or state.window_end.tzinfo is None
        or state.window_start.utcoffset() is None
        or state.window_end.utcoffset() is None
        or state.window_start >= state.window_end
        or state.snapshot_phase not in _LOCAL_SNAPSHOT_PHASES
        or not isinstance(state.terminal, bool)
        or not isinstance(state.initial_snapshot_complete, bool)
        or (
            state.last_undated_authority_at is not None
            and (
                not isinstance(state.last_undated_authority_at, datetime)
                or state.last_undated_authority_at.tzinfo is None
                or state.last_undated_authority_at.utcoffset() is None
                or state.source_kind != "reminder"
            )
        )
        or (state.native_cursor is not None and not isinstance(state.native_cursor, str))
        or cursor_bytes > _LOCAL_NATIVE_CURSOR_MAX_BYTES
        or (
            state.terminal
            and not _terminal_cursor_valid(state.source_kind, state.native_cursor)
        )
        or (
            not state.terminal
            and state.snapshot_phase != "replaying"
            and not state.native_cursor
        )
        or (state.terminal != (state.snapshot_phase == "complete"))
        or not isinstance(state.undated_authority_round, bool)
        or (state.source_kind != "reminder" and state.undated_authority_round)
        or (state.terminal and state.undated_authority_round and not state.replay_active)
        or not isinstance(state.stable_present, bool)
        or not isinstance(state.replay_active, bool)
        or not isinstance(state.replay_cursor_reset, bool)
        or (
            state.replay_active
            and (
                not replay_window_valid
                or (
                    state.stable_present
                    and not state.replay_cursor_reset
                    and state.native_cursor is None
                    and state.source_kind != "calendar"
                )
            )
        )
        or (
            not state.replay_active
            and (
                state.replay_window_start is not None
                or state.replay_window_end is not None
                or state.replay_cursor_reset
            )
        )
        or (
            not state.stable_present
            and (
                not state.replay_active
                or state.snapshot_phase != "replaying"
                or state.terminal
                or state.native_cursor is not None
                or state.initial_snapshot_complete
                or not state.replay_cursor_reset
            )
        )
        or (state.stable_present and state.snapshot_phase == "replaying")
        or (
            state.stable_present
            and state.replay_active
            and state.replay_cursor_reset
            and (
                state.source_kind != "reminder"
                or state.native_cursor is None
            )
        )
    ):
        raise LocalCheckpointInvalid()
    encoded = json.dumps(
        {
            "v": _LOCAL_CHECKPOINT_VERSION,
            "source_kind": state.source_kind,
            "collection_id": state.collection_id,
            "window_start": state.window_start.astimezone(timezone.utc).isoformat(),
            "window_end": state.window_end.astimezone(timezone.utc).isoformat(),
            "native_cursor": state.native_cursor,
            "terminal": state.terminal,
            "snapshot_phase": state.snapshot_phase,
            "initial_snapshot_complete": state.initial_snapshot_complete,
            "last_undated_authority_at": (
                state.last_undated_authority_at.astimezone(timezone.utc).isoformat()
                if state.last_undated_authority_at is not None
                else None
            ),
            "undated_authority_round": state.undated_authority_round,
            "stable_present": state.stable_present,
            "replay_active": state.replay_active,
            "replay_window_start": (
                state.replay_window_start.astimezone(timezone.utc).isoformat()
                if state.replay_window_start is not None
                else None
            ),
            "replay_window_end": (
                state.replay_window_end.astimezone(timezone.utc).isoformat()
                if state.replay_window_end is not None
                else None
            ),
            "replay_cursor_reset": state.replay_cursor_reset,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    if _utf8_size(encoded) > _LOCAL_CHECKPOINT_MAX_BYTES:
        raise LocalCheckpointInvalid()
    return encoded


def decode_local_checkpoint(
    cursor: str,
    *,
    source_kind: str,
    collection_id: str,
) -> LocalCheckpointState:
    if not isinstance(cursor, str) or _utf8_size(cursor) > _LOCAL_CHECKPOINT_MAX_BYTES:
        raise LocalCheckpointInvalid()

    def strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            if key in value:
                raise LocalCheckpointInvalid()
            value[key] = item
        return value

    try:
        payload = json.loads(cursor, object_pairs_hook=strict_object)
    except LocalCheckpointInvalid:
        raise
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise LocalCheckpointInvalid() from exc
    if not isinstance(payload, dict):
        raise LocalCheckpointInvalid()
    version = payload.get("v")
    legacy_v2 = (
        type(version) is int
        and version == 2
        and frozenset(payload) == _LOCAL_CHECKPOINT_V2_KEYS
    )
    if legacy_v2:
        payload = {
            **payload,
            "v": _LOCAL_CHECKPOINT_VERSION,
            "last_undated_authority_at": None,
            "undated_authority_round": False,
            "stable_present": True,
            "replay_active": False,
            "replay_window_start": None,
            "replay_window_end": None,
            "replay_cursor_reset": False,
        }
    if (
        frozenset(payload) != _LOCAL_CHECKPOINT_KEYS
        or type(payload.get("v")) is not int
        or payload.get("v") != _LOCAL_CHECKPOINT_VERSION
        or payload.get("source_kind") != source_kind
        or payload.get("collection_id") != collection_id
        or payload.get("snapshot_phase") not in _LOCAL_SNAPSHOT_PHASES
        or (legacy_v2 and payload.get("snapshot_phase") == "replaying")
        or not isinstance(payload.get("terminal"), bool)
        or not isinstance(payload.get("initial_snapshot_complete"), bool)
        or not isinstance(payload.get("undated_authority_round"), bool)
        or not isinstance(payload.get("stable_present"), bool)
        or not isinstance(payload.get("replay_active"), bool)
        or not isinstance(payload.get("replay_cursor_reset"), bool)
        or (
            payload.get("replay_window_start") is not None
            and not isinstance(payload.get("replay_window_start"), str)
        )
        or (
            payload.get("replay_window_end") is not None
            and not isinstance(payload.get("replay_window_end"), str)
        )
        or (
            source_kind != "reminder"
            and payload.get("undated_authority_round") is not False
        )
        or (
            payload.get("last_undated_authority_at") is not None
            and not isinstance(payload.get("last_undated_authority_at"), str)
        )
        or (
            source_kind != "reminder"
            and payload.get("last_undated_authority_at") is not None
        )
        or (
            payload.get("native_cursor") is not None
            and not isinstance(payload.get("native_cursor"), str)
        )
        or (
            payload.get("terminal")
            and not _terminal_cursor_valid(source_kind, payload.get("native_cursor"))
        )
        or (
            not payload.get("terminal")
            and payload.get("snapshot_phase") != "replaying"
            and not payload.get("native_cursor")
        )
        or (payload.get("terminal") != (payload.get("snapshot_phase") == "complete"))
        or (
            isinstance(payload.get("native_cursor"), str)
            and _utf8_size(payload["native_cursor"]) > _LOCAL_NATIVE_CURSOR_MAX_BYTES
        )
    ):
        raise LocalCheckpointInvalid()
    last_undated_authority_at = (
        _checkpoint_utc(payload.get("last_undated_authority_at"))
        if payload.get("last_undated_authority_at") is not None
        else None
    )
    replay_window_start = (
        _checkpoint_utc(payload.get("replay_window_start"))
        if payload.get("replay_window_start") is not None
        else None
    )
    replay_window_end = (
        _checkpoint_utc(payload.get("replay_window_end"))
        if payload.get("replay_window_end") is not None
        else None
    )
    state = LocalCheckpointState(
        source_kind=source_kind,
        collection_id=collection_id,
        window_start=_checkpoint_utc(payload.get("window_start")),
        window_end=_checkpoint_utc(payload.get("window_end")),
        native_cursor=payload.get("native_cursor"),
        terminal=payload["terminal"],
        snapshot_phase=payload["snapshot_phase"],
        initial_snapshot_complete=payload["initial_snapshot_complete"],
        last_undated_authority_at=last_undated_authority_at,
        undated_authority_round=payload["undated_authority_round"],
        stable_present=payload["stable_present"],
        replay_active=payload["replay_active"],
        replay_window_start=replay_window_start,
        replay_window_end=replay_window_end,
        replay_cursor_reset=payload["replay_cursor_reset"],
    )
    try:
        # Reuse the encoder as the single strict combination validator.
        encode_local_checkpoint(state)
    except LocalCheckpointInvalid:
        raise
    return state


def _adapt_macos_change(
    change: MacOSRemoteChange, *, source_kind: str
) -> LocalProviderChange:
    if source_kind not in SOURCE_MODELS:
        raise ProviderError("provider_invalid_response")
    try:
        envelope_updated_at: datetime | None = _aware_utc(change.updated_at)
    except LocalCheckpointInvalid as exc:
        raise ProviderError("provider_invalid_response") from exc
    if change.record is not None and getattr(change.record, "id", None) != change.provider_identity:
        raise ProviderError("provider_invalid_response")
    change_type = "updated"
    if change.native_change_type == "deleted":
        cancelled = bool(
            source_kind == "calendar"
            and change.record is not None
            and getattr(change.record, "is_cancelled", False)
        )
        change_type = "updated" if cancelled else "deleted"
    elif change.native_change_type == "upsert":
        change_type = "updated"
    elif change.native_change_type != "unavailable":
        raise ProviderError("provider_invalid_response")
    record = change.record
    if (
        source_kind == "reminder"
        and envelope_updated_at == _UNIX_EPOCH
        and (
            record is None
            or (
                isinstance(record, RemoteReminder)
                and all(
                    value is None
                    for value in (
                        record.created_at,
                        record.due_at,
                        record.completed_at,
                        record.last_modified_at,
                    )
                )
            )
        )
    ):
        envelope_updated_at = None
    if isinstance(record, (RemoteEmail, RemoteCalendarEvent, RemoteReminder)):
        if envelope_updated_at is not None:
            record = _record_with_envelope_updated_at(
                record, envelope_updated_at.isoformat()
            )
    return LocalProviderChange(
        native_change_type=change.native_change_type,
        provider_identity=change.provider_identity,
        native_locator=change.locator,
        updated_at=(
            envelope_updated_at.isoformat()
            if envelope_updated_at is not None
            else None
        ),
        remote_change=RemoteChange(
            record=record,
            change_type=change_type,
            locator=change.provider_identity,
            change_version=change.version,
        ),
    )


def _record_with_envelope_updated_at(
    record: RemoteEmail | RemoteCalendarEvent | RemoteReminder,
    envelope_updated_at: str,
) -> RemoteEmail | RemoteCalendarEvent | RemoteReminder:
    envelope = _aware_utc(envelope_updated_at)
    record_updated_at = getattr(record, "last_modified_at", None)
    try:
        parsed_record_updated_at = (
            _aware_utc(record_updated_at) if record_updated_at is not None else None
        )
    except LocalCheckpointInvalid:
        parsed_record_updated_at = None
    if parsed_record_updated_at is None or parsed_record_updated_at < envelope:
        return replace(record, last_modified_at=envelope.isoformat())
    return record


def classify_macos_provider_error(exc: BaseException) -> tuple[str, str]:
    code = str(getattr(exc, "code", "bridge_unavailable"))
    if code in {"permission_denied", "automation_permission_denied", "mail_not_running"}:
        return code, "paused"
    if code in {"bridge_timeout", "bridge_unavailable", "snapshot_changed", "record_unavailable"}:
        return code, "retryable"
    if code in {"provider_invalid_response", "bridge_response_too_large"}:
        return code, "failed"
    return map_continuity_provider_error(exc), "failed"


def _provider_for_sync_account(account: ContinuityAccount):
    return get_continuity_provider(
        account.provider,
        allow_local=account.provider == "macos_local",
    )


async def _sync_access_marker(
    db: AsyncSession, account: ContinuityAccount
) -> str:
    return await provider_access_token(db, account, commit_refresh=False)


def _local_window(
    source: EmailSource | CalendarSource | ReminderSource,
    *,
    claimed_at: datetime,
) -> TimeWindow:
    start = getattr(source, "initial_sync_since", None)
    end = getattr(source, "sync_until", None)
    if start is None:
        start = claimed_at - timedelta(days=90)
    if end is None:
        end = claimed_at
    if (
        not isinstance(start, datetime)
        or not isinstance(end, datetime)
        or start.tzinfo is None
        or end.tzinfo is None
    ):
        raise LocalCheckpointInvalid()
    try:
        return TimeWindow(
            start=start.astimezone(timezone.utc),
            end=end.astimezone(timezone.utc),
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise LocalCheckpointInvalid() from exc


async def _macos_provider_round(
    *,
    checkpoint: ContinuitySyncCheckpoint,
    source: EmailSource | CalendarSource | ReminderSource,
    provider: object,
    access_marker: str,
    claimed_at: datetime,
) -> LocalProviderRound:
    """Read one native page under a window fixed for the whole snapshot."""

    prior: LocalCheckpointState | None = None
    if checkpoint.cursor is not None:
        prior = decode_local_checkpoint(
            checkpoint.cursor,
            source_kind=checkpoint.source_kind,
            collection_id=checkpoint.collection_id,
        )
    if prior is not None and prior.replay_active:
        window = TimeWindow(
            start=prior.replay_window_start,
            end=prior.replay_window_end,
        )
        native_cursor = None if prior.replay_cursor_reset else prior.native_cursor
        undated_authority_round = prior.undated_authority_round
    elif prior is None or prior.terminal:
        window = _local_window(source, claimed_at=claimed_at)
        if checkpoint.source_kind == "reminder" and prior is not None:
            full_undated_due = (
                prior.last_undated_authority_at is None
                or claimed_at
                >= prior.last_undated_authority_at + LOCAL_UNDATED_AUTHORITY_INTERVAL
            )
            native_cursor = None if full_undated_due else prior.native_cursor
            undated_authority_round = full_undated_due
        elif checkpoint.source_kind == "reminder":
            native_cursor = None
            undated_authority_round = True
        else:
            native_cursor = (
                prior.native_cursor
                if prior is not None and checkpoint.source_kind == "email"
                else None
            )
            undated_authority_round = False
    else:
        window = TimeWindow(start=prior.window_start, end=prior.window_end)
        native_cursor = prior.native_cursor
        undated_authority_round = prior.undated_authority_round

    method_name = PROVIDER_CHANGE_METHODS.get(checkpoint.source_kind)
    if method_name is None:
        raise ProviderError("provider_invalid_response")
    method = getattr(provider, method_name, None)
    if not callable(method):
        raise ProviderError("provider_invalid_response")
    if checkpoint.source_kind == "email":
        page = await method(
            access_marker,
            checkpoint.collection_id,
            native_cursor,
            initial_sync_since=window.start,
            window=window,
        )
    else:
        page = await method(
            access_marker,
            checkpoint.collection_id,
            native_cursor,
            window,
        )
    if not isinstance(page, MacOSRemoteChangePage):
        raise ProviderError("provider_invalid_response")
    if page.cursor is not None:
        try:
            invalid_cursor = (
                not isinstance(page.cursor, str)
                or not page.cursor
                or _utf8_size(page.cursor) > _LOCAL_NATIVE_CURSOR_MAX_BYTES
            )
        except LocalCheckpointInvalid as exc:
            raise ProviderError("provider_invalid_response") from exc
        if invalid_cursor:
            raise ProviderError("provider_invalid_response")
    if not isinstance(page.snapshot_complete, bool):
        raise ProviderError("provider_invalid_response")
    terminal = page.snapshot_complete
    if (
        (terminal and not _terminal_cursor_valid(checkpoint.source_kind, page.cursor))
        or (not terminal and page.cursor is None)
        or not isinstance(page.initial_snapshot_complete, (bool, type(None)))
    ):
        raise ProviderError("provider_invalid_response")
    last_undated_authority_at = (
        prior.last_undated_authority_at
        if prior is not None and checkpoint.source_kind == "reminder"
        else None
    )
    if (
        checkpoint.source_kind == "reminder"
        and undated_authority_round
        and terminal
        and page.initial_snapshot_complete is True
    ):
        last_undated_authority_at = claimed_at
    state = LocalCheckpointState(
        source_kind=checkpoint.source_kind,
        collection_id=checkpoint.collection_id,
        window_start=window.start,
        window_end=window.end,
        native_cursor=page.cursor,
        terminal=terminal,
        snapshot_phase="complete" if terminal else "scanning",
        initial_snapshot_complete=bool(page.initial_snapshot_complete),
        last_undated_authority_at=last_undated_authority_at,
        undated_authority_round=(
            undated_authority_round if not terminal else False
        ),
    )
    return LocalProviderRound(
        page=page,
        state=state,
        window=window,
        page_input_cursor=native_cursor,
        undated_authority_round=undated_authority_round,
    )


def _local_retry_checkpoint_state(
    *,
    original_cursor: str | None,
    source_kind: str,
    collection_id: str,
    window: TimeWindow,
    native_cursor: str | None,
    undated_authority_round: bool,
) -> LocalCheckpointState:
    """Persist the exact failed page input without advancing stable authority."""

    prior = (
        decode_local_checkpoint(
            original_cursor,
            source_kind=source_kind,
            collection_id=collection_id,
        )
        if original_cursor is not None
        else None
    )
    if prior is not None and prior.replay_active:
        return prior
    if prior is not None:
        if native_cursor not in {None, prior.native_cursor}:
            raise LocalCheckpointInvalid()
        return replace(
            prior,
            undated_authority_round=undated_authority_round,
            replay_active=True,
            replay_window_start=window.start,
            replay_window_end=window.end,
            replay_cursor_reset=(native_cursor is None and prior.native_cursor is not None),
        )
    return LocalCheckpointState(
        source_kind=source_kind,
        collection_id=collection_id,
        window_start=window.start,
        window_end=window.end,
        native_cursor=None,
        terminal=False,
        snapshot_phase="replaying",
        initial_snapshot_complete=False,
        last_undated_authority_at=None,
        undated_authority_round=undated_authority_round,
        stable_present=False,
        replay_active=True,
        replay_window_start=window.start,
        replay_window_end=window.end,
        replay_cursor_reset=True,
    )


def reset_local_checkpoint_after_snapshot_change(
    cursor: str | None,
    *,
    source_kind: str,
    collection_id: str,
) -> str | None:
    if cursor is None:
        return None
    state = decode_local_checkpoint(
        cursor,
        source_kind=source_kind,
        collection_id=collection_id,
    )
    if state.replay_active:
        if not state.stable_present or not state.terminal:
            return None
        return encode_local_checkpoint(
            replace(
                state,
                undated_authority_round=False,
                replay_active=False,
                replay_window_start=None,
                replay_window_end=None,
                replay_cursor_reset=False,
            )
        )
    return cursor if state.terminal else None


def _discard_local_snapshot_items_statement(*, job_id: UUID):
    return delete(ContinuitySyncJobItem).where(
        ContinuitySyncJobItem.job_id == job_id
    )


def _missing_snapshot_changes(
    *,
    source_kind: str,
    rows: tuple[object, ...] | list[object],
    seen_provider_identities: set[str],
    window: TimeWindow,
    initial_snapshot_complete: bool,
) -> tuple[LocalProviderChange, ...]:
    fields = {
        "email": ("provider_message_id", None, ("change_key", "provider_etag")),
        "calendar": ("external_id", None, ("provider_etag",)),
        "reminder": (
            "provider_item_id",
            "provider_locator",
            ("provider_version",),
        ),
    }.get(source_kind)
    if fields is None:
        raise ProviderError("provider_invalid_response")
    identity_field, locator_field, version_fields = fields
    missing: list[LocalProviderChange] = []
    for row in rows:
        if not _row_in_local_authority(
            source_kind=source_kind,
            row=row,
            window=window,
            initial_snapshot_complete=initial_snapshot_complete,
        ):
            continue
        identity = getattr(row, identity_field, None)
        if not isinstance(identity, str) or not identity or identity in seen_provider_identities:
            continue
        if bool(getattr(row, "is_deleted", False)) or getattr(row, "content_status", None) == "deleted":
            continue
        locator = getattr(row, locator_field, None) if locator_field else identity
        if not isinstance(locator, str) or not locator:
            locator = identity
        version = next(
            (
                value
                for field in version_fields
                if isinstance((value := getattr(row, field, None)), str) and value
            ),
            None,
        )
        missing.append(
            LocalProviderChange(
                native_change_type="deleted",
                provider_identity=identity,
                native_locator=locator,
                # Snapshot absence is an observation, not a provider-authored
                # modification time. Never fabricate provider chronology.
                updated_at=None,
                remote_change=RemoteChange(
                    None,
                    "deleted",
                    identity,
                    version,
                ),
            )
        )
    return tuple(missing)


def _datetime_in_window(value: object, window: TimeWindow) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and (
        window.start <= value.astimezone(timezone.utc) < window.end
    )


def _row_in_local_authority(
    *,
    source_kind: str,
    row: object,
    window: TimeWindow,
    initial_snapshot_complete: bool,
) -> bool:
    if source_kind == "email":
        return _datetime_in_window(getattr(row, "received_at", None), window)
    if source_kind == "calendar":
        start = getattr(row, "start_time", None)
        return bool(
            isinstance(start, datetime)
            and start.tzinfo is not None
            and window.start <= start.astimezone(timezone.utc) < window.end
        )
    if source_kind == "reminder":
        values = [
            getattr(row, "provider_created_at", None),
            getattr(row, "provider_updated_at", None),
            getattr(row, "due_at", None),
            getattr(row, "completed_at", None),
        ]
        if (
            isinstance(values[1], datetime)
            and values[1].tzinfo is not None
            and values[1].astimezone(timezone.utc) == _UNIX_EPOCH
        ):
            values[1] = None
        return any(_datetime_in_window(value, window) for value in values) or (
            initial_snapshot_complete and all(value is None for value in values)
        )
    raise ProviderError("provider_invalid_response")


def _local_authority_predicate(
    *, source_kind: str, window: TimeWindow, initial_snapshot_complete: bool
):
    if source_kind == "email":
        return and_(
            EmailMessage.received_at.is_not(None),
            EmailMessage.received_at >= window.start,
            EmailMessage.received_at < window.end,
        )
    if source_kind == "calendar":
        return and_(
            CalendarEvent.start_time >= window.start,
            CalendarEvent.start_time < window.end,
        )
    if source_kind == "reminder":
        dated = or_(
            and_(
                ReminderItem.provider_created_at >= window.start,
                ReminderItem.provider_created_at < window.end,
            ),
            and_(
                ReminderItem.provider_updated_at != _UNIX_EPOCH,
                ReminderItem.provider_updated_at >= window.start,
                ReminderItem.provider_updated_at < window.end,
            ),
            and_(
                ReminderItem.due_at >= window.start,
                ReminderItem.due_at < window.end,
            ),
            and_(
                ReminderItem.completed_at >= window.start,
                ReminderItem.completed_at < window.end,
            ),
        )
        if not initial_snapshot_complete:
            return dated
        return or_(
            dated,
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
    raise ProviderError("provider_invalid_response")


async def _reconcile_macos_snapshot(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    source: EmailSource | CalendarSource | ReminderSource,
    window: TimeWindow,
    initial_snapshot_complete: bool,
) -> tuple[LocalProviderChange, ...]:
    seen_items = list(
        (
            await db.execute(
                select(ContinuitySyncJobItem).where(
                    ContinuitySyncJobItem.job_id == job.id,
                    ContinuitySyncJobItem.status.in_(("succeeded", "failed", "skipped")),
                )
            )
        ).scalars().all()
    )
    seen = {item.provider_locator for item in seen_items}
    record_model, source_field = {
        "email": (EmailMessage, EmailMessage.email_source_id),
        "calendar": (CalendarEvent, CalendarEvent.calendar_source_id),
        "reminder": (ReminderItem, ReminderItem.reminder_source_id),
    }[checkpoint.source_kind]
    rows = list(
        (
            await db.execute(
                select(record_model).where(
                    source_field == source.id,
                    _local_authority_predicate(
                        source_kind=checkpoint.source_kind,
                        window=window,
                        initial_snapshot_complete=initial_snapshot_complete,
                    ),
                )
            )
        ).scalars().all()
    )
    return _missing_snapshot_changes(
        source_kind=checkpoint.source_kind,
        rows=rows,
        seen_provider_identities=seen,
        window=window,
        initial_snapshot_complete=initial_snapshot_complete,
    )


async def _unavailable_dispatcher(**_kwargs: object) -> str | None:
    raise ContinuityDispatchError("continuity_dispatcher_unavailable", retryable=False)


async def dispatch_continuity_change(**kwargs: object) -> str | None:
    """Narrow the durable job channel before calling its persistence handler."""

    job = kwargs.get("job")
    source = kwargs.get("source")
    account = kwargs.get("account")
    change = kwargs.get("change")
    db = kwargs.get("db")
    if not (
        isinstance(account, ContinuityAccount)
        and isinstance(change, RemoteChange)
        and db is not None
    ):
        raise ContinuityDispatchError(
            "continuity_dispatcher_unavailable", retryable=False
        )
    before_commit = kwargs.get("before_commit")
    if before_commit is not None and not callable(before_commit):
        raise ContinuityDispatchError("record_invalid", retryable=False)
    scope_excluded = kwargs.get("scope_excluded") is True
    if getattr(job, "source_kind", None) == "email" and isinstance(source, EmailSource):
        if change.change_type != "deleted" and not isinstance(change.record, RemoteEmail):
            raise ContinuityDispatchError("record_invalid", retryable=False)
        from app.services.continuity_email_service import (
            EmailChangeContext,
            apply_email_change,
            exclude_email_change,
        )

        provider = kwargs.get("provider")
        access_token = kwargs.get("access_token")
        attachment_loader = None
        if not scope_excluded and provider is not None and isinstance(access_token, str):
            async def load_attachment(message_id: str, attachment_id: str):
                return await provider.attachment_content(
                    access_token, message_id, attachment_id
                )
            attachment_loader = load_attachment
        handler = exclude_email_change if scope_excluded else apply_email_change
        handler_kwargs = {
            "change": change,
            "context": EmailChangeContext(
                account=account,
                source=source,
                job=job,
                owner_id=account.created_by,
                attachment_loader=attachment_loader,
                before_commit=before_commit,
            ),
        }
        if not scope_excluded and isinstance(kwargs.get("provider_updated_at"), datetime):
            handler_kwargs["provider_updated_at"] = kwargs["provider_updated_at"]
        result = await handler(
            db,
            **handler_kwargs,
        )
        return result.status

    if getattr(job, "source_kind", None) == "calendar" and isinstance(source, CalendarSource):
        window = kwargs.get("window")
        if not isinstance(window, TimeWindow):
            raise ContinuityDispatchError("record_invalid", retryable=False)
        if change.change_type != "deleted" and not isinstance(
            change.record, RemoteCalendarEvent
        ):
            raise ContinuityDispatchError("record_invalid", retryable=False)
        from app.services.continuity_calendar_service import (
            CalendarChangeContext,
            CalendarTimezoneInvalid,
            apply_calendar_change,
            exclude_calendar_change,
        )

        handler = exclude_calendar_change if scope_excluded else apply_calendar_change
        try:
            handler_kwargs = {
                "change": change,
                "context": CalendarChangeContext(
                    account=account,
                    source=source,
                    job=job,
                    owner_id=account.created_by,
                    window=window,
                    before_commit=before_commit,
                ),
            }
            if not scope_excluded and isinstance(kwargs.get("provider_updated_at"), datetime):
                handler_kwargs["provider_updated_at"] = kwargs["provider_updated_at"]
            result = await handler(
                db,
                **handler_kwargs,
            )
        except CalendarTimezoneInvalid as exc:
            raise ContinuityDispatchError(exc.code, retryable=False) from exc
        return result.status

    raise ContinuityDispatchError("continuity_dispatcher_unavailable", retryable=False)


async def dispatch_macos_continuity_change(
    *,
    db: AsyncSession,
    account: ContinuityAccount,
    source: EmailSource | CalendarSource | ReminderSource,
    job: ContinuitySyncJob,
    change: LocalProviderChange,
    before_commit: Callable[[], Awaitable[None]] | None,
    window: TimeWindow,
    provider: object | None = None,
    access_marker: str | None = None,
    scope_excluded: bool = False,
) -> str | None:
    """Persist one local change without collapsing provider identity into locator."""

    remote_change = change.remote_change
    provider_updated_at: datetime | None = None
    if change.updated_at is not None:
        try:
            provider_updated_at = _aware_utc(change.updated_at)
        except LocalCheckpointInvalid as exc:
            raise ContinuityDispatchError("record_invalid", retryable=False) from exc
    if (
        job.source_kind == "calendar"
        and change.native_change_type == "upsert"
        and isinstance(remote_change.record, RemoteCalendarEvent)
    ):
        try:
            event_start = _aware_utc(remote_change.record.start.value)
        except LocalCheckpointInvalid as exc:
            raise ContinuityDispatchError("record_invalid", retryable=False) from exc
        scope_excluded = scope_excluded or not (
            window.start <= event_start < window.end
        )
    if job.source_kind == "reminder" and isinstance(source, ReminderSource):
        from app.services.continuity_reminder_service import (
            ReminderChangeContext,
            exclude_reminder,
            mark_reminder_inaccessible,
            upsert_reminder,
        )

        context = ReminderChangeContext(
            account=account,
            source=source,
            job=job,
            owner_id=account.created_by,
            before_commit=before_commit,
        )
        if scope_excluded:
            result = await exclude_reminder(
                db,
                provider_item_id=change.provider_identity,
                locator=change.native_locator,
                provider_version=remote_change.change_version,
                context=context,
            )
        elif change.native_change_type in {"deleted", "unavailable"}:
            result = await mark_reminder_inaccessible(
                db,
                provider_item_id=change.provider_identity,
                locator=change.native_locator,
                provider_version=remote_change.change_version,
                provider_updated_at=provider_updated_at,
                reason=change.native_change_type,
                context=context,
            )
        else:
            if not isinstance(remote_change.record, RemoteReminder):
                raise ContinuityDispatchError("record_invalid", retryable=False)
            result = await upsert_reminder(
                db,
                remote=remote_change.record,
                locator=change.native_locator,
                provider_version=remote_change.change_version,
                context=context,
            )
        return result.status

    if change.native_change_type == "unavailable":
        if job.source_kind == "email" and isinstance(source, EmailSource):
            from app.services.continuity_email_service import (
                EmailChangeContext,
                mark_email_inaccessible,
            )

            result = await mark_email_inaccessible(
                db,
                provider_message_id=change.provider_identity,
                provider_locator=change.native_locator,
                provider_version=remote_change.change_version,
                provider_updated_at=provider_updated_at,
                context=EmailChangeContext(
                    account=account,
                    source=source,
                    job=job,
                    owner_id=account.created_by,
                    before_commit=before_commit,
                ),
            )
            return result.status
        if job.source_kind == "calendar" and isinstance(source, CalendarSource):
            from app.services.continuity_calendar_service import (
                CalendarChangeContext,
                mark_calendar_inaccessible,
            )

            result = await mark_calendar_inaccessible(
                db,
                provider_event_id=change.provider_identity,
                provider_locator=change.native_locator,
                provider_version=remote_change.change_version,
                provider_updated_at=provider_updated_at,
                context=CalendarChangeContext(
                    account=account,
                    source=source,
                    job=job,
                    owner_id=account.created_by,
                    window=window,
                    before_commit=before_commit,
                ),
            )
            return result.status

    if scope_excluded and isinstance(remote_change.record, RemoteEmail):
        remote_change = replace(
            remote_change,
            record=replace(
                remote_change.record,
                body_content=None,
                body_content_type=None,
                attachments=(),
            ),
        )
    elif scope_excluded and isinstance(remote_change.record, RemoteCalendarEvent):
        remote_change = replace(
            remote_change,
            record=replace(
                remote_change.record,
                body_content=None,
                body_content_type=None,
            ),
        )
    return await dispatch_continuity_change(
        db=db,
        account=account,
        source=source,
        job=job,
        change=remote_change,
        provider=provider,
        access_token=access_marker,
        before_commit=before_commit,
        window=window,
        scope_excluded=scope_excluded,
        provider_updated_at=provider_updated_at,
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _lock_commit_fence(
    db: AsyncSession,
    *,
    job_id: UUID,
    worker_id: str,
    fence: int,
    now: datetime,
) -> ContinuitySyncJob:
    """Lock the owned, unexpired job row until the caller's immediate commit."""

    owned = (
        await db.execute(
            select(ContinuitySyncJob)
            .where(
                ContinuitySyncJob.id == job_id,
                ContinuitySyncJob.status == "running",
                ContinuitySyncJob.lease_owner == worker_id,
                ContinuitySyncJob.lease_fence == fence,
                ContinuitySyncJob.lease_expires_at > now,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not (
        owned is not None
        and owned.id == job_id
        and owned.status == "running"
        and owned.lease_owner == worker_id
        and int(owned.lease_fence or 0) == fence
        and owned.lease_expires_at is not None
        and owned.lease_expires_at > now
    ):
        await db.rollback()
        raise ContinuityLeaseLost()
    return owned


async def _lock_local_scope_fence_rows(
    db: AsyncSession,
    *,
    account_id: UUID,
    checkpoint_id: UUID,
) -> None:
    """Match scope rebuild's account -> checkpoint -> job -> record lock order."""

    await db.execute(
        select(ContinuityAccount.id)
        .where(ContinuityAccount.id == account_id)
        .with_for_update()
    )
    await db.execute(
        select(ContinuitySyncCheckpoint.id)
        .where(
            ContinuitySyncCheckpoint.id == checkpoint_id,
            ContinuitySyncCheckpoint.account_id == account_id,
        )
        .with_for_update()
    )


def _lease_seconds(value: int) -> int:
    return min(MAX_LEASE_SECONDS, max(1, int(value)))


async def _active_job(
    db: AsyncSession,
    *,
    checkpoint_id: UUID,
) -> ContinuitySyncJob | None:
    result = await db.execute(
        select(ContinuitySyncJob).where(
            ContinuitySyncJob.checkpoint_id == checkpoint_id,
            ContinuitySyncJob.status.in_(("queued", "running", "partial")),
        )
    )
    job = result.scalar_one_or_none()
    if job is not None and job.checkpoint_id != checkpoint_id:
        return None
    return job


async def enqueue_continuity_sync(
    db: AsyncSession,
    *,
    requested_by: UUID,
    checkpoint: ContinuitySyncCheckpoint | None = None,
    account: ContinuityAccount | None = None,
    account_id: UUID | None = None,
    organization_id: UUID | None = None,
    source_ids: tuple[UUID, ...] = (),
) -> ContinuitySyncJob:
    """Return the sole active job for one checkpoint, creating it if absent."""

    if account is not None and account.status != "connected":
        raise ValueError("continuity_account_disconnected")
    resolved_account_id = account.id if account is not None else account_id
    resolved_organization_id = account.organization_id if account is not None else organization_id
    if checkpoint is None:
        if resolved_account_id is None:
            raise ValueError("account_id_required")
        statement = select(ContinuitySyncCheckpoint).where(
            ContinuitySyncCheckpoint.account_id == resolved_account_id,
        )
        if source_ids:
            statement = statement.where(ContinuitySyncCheckpoint.source_id.in_(source_ids))
        rows = list((await db.execute(statement)).scalars().all())
        if len(rows) != 1:
            raise ValueError("one_checkpoint_required")
        checkpoint = rows[0]
    if resolved_account_id is None:
        resolved_account_id = checkpoint.account_id
    if resolved_organization_id is None:
        raise ValueError("organization_id_required")
    if checkpoint.account_id != resolved_account_id:
        raise ValueError("checkpoint_account_mismatch")

    existing = await _active_job(db, checkpoint_id=checkpoint.id)
    if existing is not None:
        return existing

    job = ContinuitySyncJob(
        organization_id=resolved_organization_id,
        account_id=resolved_account_id,
        checkpoint_id=checkpoint.id,
        source_kind=checkpoint.source_kind,
        source_id=checkpoint.source_id,
        requested_by=requested_by,
        status="queued",
        discovered_count=0,
        created_count=0,
        updated_count=0,
        deleted_count=0,
        skipped_count=0,
        failed_count=0,
        retry_count=0,
    )
    db.add(job)
    try:
        await db.flush()
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _active_job(db, checkpoint_id=checkpoint.id)
        if existing is None:
            raise
        return existing
    return job


async def _checkpoint_for_source(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    source: EmailSource | CalendarSource | ReminderSource,
    source_kind: str,
) -> ContinuitySyncCheckpoint:
    await db.execute(
        _checkpoint_insert_statement(
            account_id=account.id,
            source_kind=source_kind,
            source_id=source.id,
            collection_id=source.provider_collection_id,
        )
    )
    result = await db.execute(
        select(ContinuitySyncCheckpoint).where(
            ContinuitySyncCheckpoint.account_id == account.id,
            ContinuitySyncCheckpoint.source_kind == source_kind,
            ContinuitySyncCheckpoint.collection_id == source.provider_collection_id,
        )
    )
    checkpoint = result.scalar_one_or_none()
    if checkpoint is None:
        raise RuntimeError("checkpoint_conflict_reload_failed")
    return checkpoint


def _checkpoint_insert_statement(
    *, account_id: UUID, source_kind: str, source_id: UUID, collection_id: str
):
    return (
        insert(ContinuitySyncCheckpoint)
        .values(
            id=uuid4(), account_id=account_id, source_kind=source_kind,
            source_id=source_id, collection_id=collection_id, cursor=None, cursor_version=0,
        )
        .on_conflict_do_nothing(
            index_elements=[
                ContinuitySyncCheckpoint.account_id,
                ContinuitySyncCheckpoint.source_kind,
                ContinuitySyncCheckpoint.collection_id,
            ]
        )
    )


async def enqueue_account_continuity_syncs(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    requested_by: UUID,
    source_ids: tuple[UUID, ...] = (),
) -> tuple[ContinuitySyncJob, ...]:
    """Enqueue each selected collection independently under its checkpoint."""

    async def lock_connected_account() -> ContinuityAccount:
        locked = (
            await db.execute(
                select(ContinuityAccount)
                .where(
                    ContinuityAccount.id == account.id,
                    ContinuityAccount.organization_id == account.organization_id,
                    ContinuityAccount.created_by == account.created_by,
                    ContinuityAccount.status == "connected",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if locked is None or locked.status != "connected":
            raise ValueError("continuity_account_disconnected")
        return locked

    async def lock_current_source(
        source_kind: str,
        source: EmailSource | CalendarSource | ReminderSource,
    ) -> EmailSource | CalendarSource | ReminderSource | None:
        model = SOURCE_MODELS[source_kind]
        current = (
            await db.execute(
                select(model)
                .where(
                    model.id == source.id,
                    model.continuity_account_id == account.id,
                    model.organization_id == account.organization_id,
                    model.created_by == account.created_by,
                    model.sync_enabled.is_(True),
                    model.provider_collection_id.is_not(None),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if (
            current is None
            or current.id != source.id
            or current.continuity_account_id != account.id
            or current.organization_id != account.organization_id
            or current.created_by != account.created_by
            or not bool(current.sync_enabled)
            or current.provider_collection_id is None
        ):
            return None
        return current

    account = await lock_connected_account()
    if account.status != "connected":
        raise ValueError("continuity_account_disconnected")
    selected_ids = set(source_ids)
    sources: list[
        tuple[str, EmailSource | CalendarSource | ReminderSource]
    ] = []
    for source_kind, model in SOURCE_MODELS.items():
        statement = select(model).where(
            model.continuity_account_id == account.id,
            model.organization_id == account.organization_id,
            model.created_by == account.created_by,
            model.sync_enabled.is_(True),
            model.provider_collection_id.is_not(None),
        )
        if selected_ids:
            statement = statement.where(model.id.in_(selected_ids))
        sources.extend((source_kind, source) for source in (await db.execute(statement)).scalars().all())

    jobs: list[ContinuitySyncJob] = []
    for source_kind, source in sources:
        # enqueue_continuity_sync commits one checkpoint job. Re-lock the
        # account before every subsequent job so a concurrent disconnect can
        # never be followed by a late queued job from a stale account object.
        account = await lock_connected_account()
        source = await lock_current_source(source_kind, source)
        if source is None:
            continue
        checkpoint = await _checkpoint_for_source(
            db,
            account=account,
            source=source,
            source_kind=source_kind,
        )
        jobs.append(
            await enqueue_continuity_sync(
                db,
                account=account,
                checkpoint=checkpoint,
                requested_by=requested_by,
            )
        )
    return tuple(jobs)


async def claim_continuity_job(
    db: AsyncSession,
    *,
    worker_id: str,
    now: datetime,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> ContinuitySyncJob | None:
    """Claim queued or expired work without blocking another worker."""

    statement = (
        select(ContinuitySyncJob)
        .where(
            or_(
                (
                    (ContinuitySyncJob.status.in_(("queued", "partial")))
                    & or_(
                        ContinuitySyncJob.lease_expires_at.is_(None),
                        ContinuitySyncJob.lease_expires_at <= now,
                    )
                ),
                (
                    (ContinuitySyncJob.status == "running")
                    & (ContinuitySyncJob.lease_expires_at <= now)
                ),
            )
        )
        .order_by(ContinuitySyncJob.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await db.execute(statement)).scalar_one_or_none()
    if job is None:
        return None
    job.status = "running"
    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=_lease_seconds(lease_seconds))
    job.started_at = job.started_at or now
    job.lease_fence = int(job.lease_fence or 0) + 1
    await db.commit()
    return job


async def renew_continuity_lease(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    worker_id: str,
    now: datetime,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    fence = int(job.lease_fence or 0)
    expires_at = now + timedelta(seconds=_lease_seconds(lease_seconds))
    result = await db.execute(
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.id == job.id,
            ContinuitySyncJob.status == "running",
            ContinuitySyncJob.lease_owner == worker_id,
            ContinuitySyncJob.lease_fence == fence,
            ContinuitySyncJob.lease_expires_at > now,
        )
        .values(lease_expires_at=expires_at)
    )
    if result.rowcount != 1:
        await db.rollback()
        return False
    job.lease_expires_at = expires_at
    await db.commit()
    return True


async def _renew_continuity_lease_in_transaction(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    worker_id: str,
    now: datetime,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    """Renew while preserving account/checkpoint/job locks for the next write."""

    fence = int(job.lease_fence or 0)
    expires_at = now + timedelta(seconds=_lease_seconds(lease_seconds))
    result = await db.execute(
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.id == job.id,
            ContinuitySyncJob.status == "running",
            ContinuitySyncJob.lease_owner == worker_id,
            ContinuitySyncJob.lease_fence == fence,
            ContinuitySyncJob.lease_expires_at > now,
        )
        .values(lease_expires_at=expires_at)
    )
    if result.rowcount != 1:
        await db.rollback()
        return False
    job.lease_expires_at = expires_at
    return True


def map_continuity_provider_error(exc: BaseException) -> str:
    code = getattr(exc, "code", "provider_unavailable")
    return {
        "authentication_required": "reauthorization_required",
        "consent_scope_missing": "scope_insufficient",
        "permission_denied": "scope_insufficient",
        "resource_not_found": "checkpoint_rebuild_required",
        "cursor_invalid": "checkpoint_rebuild_required",
        "rate_limited": "provider_rate_limited",
        "provider_unavailable": "provider_temporarily_unavailable",
        "provider_timeout": "provider_temporarily_unavailable",
        "provider_invalid_response": "record_invalid",
    }.get(code, "provider_temporarily_unavailable")


def _calendar_state(
    cursor: str | None, window: TimeWindow, collection_id: str | None = None
) -> tuple[str | None, str]:
    start = window.start.isoformat()
    end = window.end.isoformat()
    if cursor is None:
        return None, json.dumps(
            {"v": 1, "collection_id": collection_id, "start": start, "end": end},
            separators=(",", ":"),
        )
    try:
        payload = json.loads(cursor)
    except (TypeError, ValueError):
        raise CalendarWindowMismatch() from None
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise CalendarWindowMismatch()
    if payload.get("start") != start or payload.get("end") != end:
        raise CalendarWindowMismatch()
    if collection_id is not None and payload.get("collection_id") != collection_id:
        raise CalendarWindowMismatch()
    provider_cursor = payload.get("cursor")
    if not isinstance(provider_cursor, str):
        raise CalendarWindowMismatch()
    return provider_cursor, json.dumps({"v": 1, "start": start, "end": end}, separators=(",", ":"))


def _calendar_cursor(
    cursor: str, window: TimeWindow, collection_id: str | None = None
) -> str:
    return json.dumps(
        {
            "v": 1,
            "collection_id": collection_id,
            "start": window.start.isoformat(),
            "end": window.end.isoformat(),
            "cursor": cursor,
        },
        separators=(",", ":"),
    )


async def _existing_item(
    db: AsyncSession,
    *,
    job_id: UUID,
    locator: str,
) -> ContinuitySyncJobItem | None:
    result = await db.execute(
        select(ContinuitySyncJobItem).where(
            ContinuitySyncJobItem.job_id == job_id,
            ContinuitySyncJobItem.provider_locator == locator,
        )
    )
    item = result.scalar_one_or_none()
    if item is not None and (item.job_id != job_id or item.provider_locator != locator):
        return None
    return item


async def _refresh_access_token(
    db: AsyncSession,
    account: ContinuityAccount,
    refresher: TokenRefresher | None,
) -> str:
    if refresher is not None:
        refreshed = await refresher(db, account)
    else:
        refreshed = await refresh_account_tokens(db, account=account, commit=False)
    if isinstance(refreshed, str):
        return refreshed
    refreshed_account = refreshed if isinstance(refreshed, ContinuityAccount) else account
    return str(credential_payload(refreshed_account)["access_token"])


async def _provider_round(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    checkpoint: ContinuitySyncCheckpoint,
    source: EmailSource | CalendarSource,
    provider: object,
    access_token: str,
    token_refresher: TokenRefresher | None,
) -> tuple[RemoteChangeSet, TimeWindow | None, str]:
    async def invoke(token: str) -> tuple[RemoteChangeSet, TimeWindow | None, str]:
        if checkpoint.source_kind == "email":
            return (
                await provider.email_changes(
                    token,
                    checkpoint.collection_id,
                    checkpoint.cursor,
                    initial_sync_since=getattr(source, "initial_sync_since", None),
                ),
                None,
                token,
            )
        if checkpoint.source_kind != "calendar":
            raise ProviderError("provider_invalid_response")
        start = source.initial_sync_since
        end = source.sync_until
        if start is None or end is None:
            raise CalendarWindowMismatch()
        window = TimeWindow(start=start, end=end)
        provider_cursor, _identity = _calendar_state(
            checkpoint.cursor, window, checkpoint.collection_id
        )
        return (
            await provider.calendar_changes(token, checkpoint.collection_id, provider_cursor, window),
            window,
            token,
        )

    try:
        return await invoke(access_token)
    except ProviderError as exc:
        if getattr(exc, "code", None) != "authentication_required":
            raise
        refreshed_token = await _refresh_access_token(db, account, token_refresher)
        return await invoke(refreshed_token)


async def _full_change(provider: object, token: str, checkpoint: ContinuitySyncCheckpoint, change: RemoteChange) -> RemoteChange:
    if change.change_type == "deleted":
        return RemoteChange(None, "deleted", change.locator, change.change_version)
    method_name = PROVIDER_RECORD_METHODS.get(checkpoint.source_kind)
    method = getattr(provider, method_name, None) if method_name else None
    if not callable(method):
        raise ProviderError("provider_invalid_response")
    record = await method(token, checkpoint.collection_id, change.locator)
    return RemoteChange(record, change.change_type, change.locator, change.change_version)


async def _metadata_change(
    provider: object, token: str, checkpoint: ContinuitySyncCheckpoint, change: RemoteChange
) -> RemoteChange:
    if change.change_type == "deleted":
        return RemoteChange(None, "deleted", change.locator, change.change_version)
    method_name = PROVIDER_METADATA_METHODS.get(checkpoint.source_kind)
    method = getattr(provider, method_name, None) if method_name else None
    if not callable(method):
        raise ProviderError("provider_invalid_response")
    record = await method(token, checkpoint.collection_id, change.locator)
    return RemoteChange(record, change.change_type, change.locator, change.change_version)


async def _fence_valid(
    db: AsyncSession, *, job: ContinuitySyncJob, worker_id: str, fence: int, now: datetime
) -> bool:
    result = await db.execute(
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.id == job.id,
            ContinuitySyncJob.status == "running",
            ContinuitySyncJob.lease_owner == worker_id,
            ContinuitySyncJob.lease_fence == fence,
            ContinuitySyncJob.lease_expires_at > now,
        )
        .values(lease_expires_at=job.lease_expires_at)
    )
    return result.rowcount == 1


def _scope_allows(source: object, change: RemoteChange) -> bool:
    if change.record is None or change.change_type == "deleted":
        return True
    if isinstance(change.record, RemoteReminder):
        # Reminder scope is collection/time based; it has no participant ACL
        # fields and must never be routed through email/calendar participants.
        return True
    if isinstance(change.record, RemoteEmail):
        received_raw = change.record.received_at
        if not received_raw:
            return False
        try:
            received_at = datetime.fromisoformat(
                received_raw[:-1] + "+00:00"
                if received_raw.endswith("Z")
                else received_raw
            )
            if received_at.tzinfo is None:
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        initial_sync_since = getattr(source, "initial_sync_since", None)
        if initial_sync_since is not None:
            try:
                boundary = initial_sync_since
                if boundary.tzinfo is None:
                    boundary = boundary.replace(tzinfo=timezone.utc)
                if received_at.astimezone(timezone.utc) < boundary.astimezone(
                    timezone.utc
                ):
                    return False
            except (TypeError, ValueError, OverflowError):
                return False
    return participant_scope_allows(
        change.record,
        include_contacts=getattr(source, "include_contacts", ()) or (),
        exclude_contacts=getattr(source, "exclude_contacts", ()) or (),
        include_domains=getattr(source, "include_domains", ()) or (),
        exclude_domains=getattr(source, "exclude_domains", ()) or (),
    )


def _macos_scope_excluded(
    *,
    source: object,
    change: LocalProviderChange,
    window: TimeWindow,
) -> bool:
    excluded = not _scope_allows(source, change.remote_change)
    record = change.remote_change.record
    if (
        change.native_change_type == "upsert"
        and isinstance(record, RemoteCalendarEvent)
    ):
        try:
            event_start = _aware_utc(record.start.value)
        except LocalCheckpointInvalid as exc:
            raise ContinuityDispatchError("record_invalid", retryable=False) from exc
        excluded = excluded or not (window.start <= event_start < window.end)
    return excluded


def _scope_exclusion_change(change: RemoteChange) -> RemoteChange:
    """Strip content-bearing fields before the persistence callback."""

    record = change.record
    if isinstance(record, RemoteEmail):
        record = replace(
            record,
            body_content=None,
            body_content_type=None,
            attachments=(),
        )
    elif isinstance(record, RemoteCalendarEvent):
        record = replace(record, body_content=None, body_content_type=None)
    return RemoteChange(
        record=record,
        change_type=change.change_type,
        locator=change.locator,
        change_version=change.change_version,
    )


def _increment(job: ContinuitySyncJob, field: str) -> None:
    setattr(job, field, int(getattr(job, field, 0) or 0) + 1)


_MACOS_ITEM_MAX_RETRIES = 3


def _record_macos_item_retry(
    *,
    item: ContinuitySyncJobItem,
    job: ContinuitySyncJob,
    error_code: str,
    current_time: datetime,
) -> bool:
    """Record a bounded retry and return whether the page must be replayed."""

    item.last_error_code = error_code
    item.retry_count = int(item.retry_count or 0) + 1
    _increment(job, "retry_count")
    if item.retry_count < _MACOS_ITEM_MAX_RETRIES:
        item.status = "retry"
        return True
    item.status = "failed"
    item.processed_at = current_time
    _increment(job, "failed_count")
    job.error_summary = error_code
    return False


def _record_macos_page_retry(
    *,
    item: ContinuitySyncJobItem,
    job: ContinuitySyncJob,
    error_code: str,
    current_time: datetime,
) -> bool:
    """Bound native page retries so one unreadable page cannot loop forever."""

    should_retry = _record_macos_item_retry(
        item=item,
        job=job,
        error_code=error_code,
        current_time=current_time,
    )
    job.error_summary = error_code
    job.lease_owner = None
    if should_retry:
        job.status = "queued"
        job.lease_expires_at = current_time + timedelta(seconds=30)
        job.completed_at = None
    else:
        job.status = _macos_terminal_job_status(job)
        job.lease_expires_at = None
        job.completed_at = current_time
    return should_retry


def _macos_page_retry_locator(
    *, checkpoint_id: UUID, cursor: str | None
) -> str:
    cursor_digest = hashlib.sha256((cursor or "<root>").encode("utf-8")).hexdigest()
    return f"__mdos_page__:{checkpoint_id}:{cursor_digest}"


def _macos_terminal_job_status(job: ContinuitySyncJob) -> str:
    return "partial" if int(getattr(job, "failed_count", 0) or 0) > 0 else "succeeded"


async def _mark_provider_failure(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    account: ContinuityAccount,
    exc: BaseException,
    now: datetime,
) -> None:
    code = map_continuity_provider_error(exc)
    checkpoint.last_error_code = code
    job.error_summary = code
    job.lease_owner = None
    retry_after = getattr(exc, "retry_after", None)
    if code == "provider_rate_limited":
        try:
            delay = min(MAX_RETRY_AFTER_SECONDS, max(0.0, float(retry_after)))
        except (TypeError, ValueError):
            delay = 1.0
        job.status = "queued"
        job.lease_expires_at = now + timedelta(seconds=delay)
    elif code == "provider_temporarily_unavailable":
        job.status = "queued"
        job.lease_expires_at = now + timedelta(seconds=30)
    else:
        job.status = "failed"
        job.lease_expires_at = None
        job.completed_at = now
    if code == "reauthorization_required":
        account.status = "error"
        account.last_error_code = code
    await db.commit()


def _bounded_retry_after(exc: BaseException) -> float | None:
    if getattr(exc, "code", None) != "rate_limited":
        return None
    try:
        value = float(getattr(exc, "retry_after", None))
    except (TypeError, ValueError):
        return None
    return min(MAX_RETRY_AFTER_SECONDS, max(0.0, value))


async def _mark_durable_failure_if_owned(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    job_id: UUID,
    checkpoint_id: UUID,
    worker_id: str,
    fence: int,
    now: datetime,
    original_cursor: str | None,
    original_cursor_version: int,
) -> bool:
    """Persist an unexpected failure only if no worker has taken over.

    An expired lease is accepted while the original owner/fence still match;
    atomic claim/reclaim changes the fence first and therefore wins the CAS.
    """

    retry_item = (
        await db.execute(
            select(ContinuitySyncJobItem)
            .where(
                ContinuitySyncJobItem.job_id == job_id,
                ContinuitySyncJobItem.status == "retry",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    persisted_checkpoint = (
        await db.execute(
            select(ContinuitySyncCheckpoint).where(ContinuitySyncCheckpoint.id == checkpoint_id)
        )
    ).scalar_one_or_none()
    durable_replay = bool(
        retry_item is not None
        and persisted_checkpoint is not None
        and persisted_checkpoint.cursor is not None
        and int(persisted_checkpoint.cursor_version or 0) > 0
    )

    code = "durable_item_write_failed"
    recovery_values = (
        {
            "status": "partial",
            "error_summary": code,
            "lease_owner": None,
            "lease_expires_at": now + timedelta(seconds=30),
            "completed_at": None,
        }
        if durable_replay
        else {
            "status": "failed",
            "error_summary": code,
            "lease_owner": None,
            "lease_expires_at": None,
            "completed_at": now,
        }
    )
    result = await db.execute(
        update(ContinuitySyncJob)
        .where(
            ContinuitySyncJob.id == job_id,
            ContinuitySyncJob.status == "running",
            ContinuitySyncJob.lease_owner == worker_id,
            ContinuitySyncJob.lease_fence == fence,
        )
        .values(**recovery_values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await db.rollback()
        return False
    if durable_replay:
        checkpoint.cursor = persisted_checkpoint.cursor
        checkpoint.cursor_version = persisted_checkpoint.cursor_version
    else:
        checkpoint.cursor = original_cursor
        checkpoint.cursor_version = original_cursor_version
        checkpoint.last_error_code = code
    job.status = recovery_values["status"]
    job.error_summary = code
    job.lease_owner = None
    job.lease_expires_at = recovery_values["lease_expires_at"]
    job.completed_at = recovery_values["completed_at"]
    await db.commit()
    return True


async def _complete_macos_change(
    *,
    provider: object,
    access_marker: str,
    checkpoint: ContinuitySyncCheckpoint,
    change: LocalProviderChange,
) -> LocalProviderChange:
    """Fetch Mail body only when the native page intentionally omitted it."""

    if change.native_change_type != "upsert":
        return change
    record = change.remote_change.record
    if checkpoint.source_kind == "email" and (
        not isinstance(record, RemoteEmail) or record.body_content is None
    ):
        fetched = await provider.email_record(
            access_marker,
            checkpoint.collection_id,
            change.native_locator,
        )
        if not isinstance(fetched, RemoteEmail) or fetched.id != change.provider_identity:
            raise ProviderError("provider_invalid_response")
        if change.updated_at is None:
            raise ProviderError("provider_invalid_response")
        fetched = _record_with_envelope_updated_at(fetched, change.updated_at)
        return replace(
            change,
            remote_change=replace(change.remote_change, record=fetched),
        )
    expected = {
        "email": RemoteEmail,
        "calendar": RemoteCalendarEvent,
        "reminder": RemoteReminder,
    }.get(checkpoint.source_kind)
    if expected is None or not isinstance(record, expected):
        raise ProviderError("provider_invalid_response")
    return change


async def _process_macos_job_item(
    db: AsyncSession,
    *,
    account: ContinuityAccount,
    source: EmailSource | CalendarSource | ReminderSource,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    change: LocalProviderChange,
    provider: object,
    access_marker: str,
    dispatcher: Dispatcher,
    before_commit: Callable[[], Awaitable[None]],
    window: TimeWindow,
    worker_id: str,
    fence_clock: Clock,
    current_time: datetime,
) -> tuple[bool, str | None]:
    """Apply one native or synthesized change through durable item bookkeeping."""

    item = await _existing_item(
        db,
        job_id=job.id,
        locator=change.provider_identity,
    )
    if (
        item is not None
        and item.change_version == change.remote_change.change_version
        and item.status in {"succeeded", "failed", "skipped"}
    ):
        return False, None
    if item is None:
        item = ContinuitySyncJobItem(
            job_id=job.id,
            provider_locator=change.provider_identity,
            change_type=change.remote_change.change_type,
            status="pending",
            retry_count=0,
        )
        db.add(item)
        job.discovered_count = int(job.discovered_count or 0) + 1
    item.change_version = change.remote_change.change_version
    item.change_type = change.remote_change.change_type
    item.status = "processing"
    item.last_error_code = None
    await db.flush()
    try:
        change = await _complete_macos_change(
            provider=provider,
            access_marker=access_marker,
            checkpoint=checkpoint,
            change=change,
        )
        await _lock_local_scope_fence_rows(
            db,
            account_id=checkpoint.account_id,
            checkpoint_id=checkpoint.id,
        )
        if not await _renew_continuity_lease_in_transaction(
            db,
            job=job,
            worker_id=worker_id,
            now=fence_clock(),
        ):
            raise ContinuityLeaseLost()
        scope_excluded = _macos_scope_excluded(
            source=source,
            change=change,
            window=window,
        )
        outcome = await dispatcher(
            db=db,
            account=account,
            source=source,
            job=job,
            change=change,
            provider=provider,
            access_marker=access_marker,
            before_commit=before_commit,
            window=window,
            scope_excluded=scope_excluded,
        )
    except ContinuityLeaseLost:
        raise
    except ProviderError as exc:
        code, disposition = classify_macos_provider_error(exc)
        if disposition == "paused":
            raise
        if disposition == "retryable":
            should_retry = _record_macos_item_retry(
                item=item,
                job=job,
                error_code=code,
                current_time=current_time,
            )
            if should_retry:
                await db.flush()
                return True, item.last_error_code
        else:
            item.last_error_code = code
            item.status = "failed"
            item.processed_at = current_time
            _increment(job, "failed_count")
    except ContinuityDispatchError as exc:
        if exc.retryable:
            should_retry = _record_macos_item_retry(
                item=item,
                job=job,
                error_code=exc.code,
                current_time=current_time,
            )
            if should_retry:
                await db.flush()
                return True, item.last_error_code
        else:
            item.last_error_code = exc.code
            item.status = "failed"
            item.processed_at = current_time
            _increment(job, "failed_count")
    except Exception:
        should_retry = _record_macos_item_retry(
            item=item,
            job=job,
            error_code="item_processing_failed",
            current_time=current_time,
        )
        if should_retry:
            await db.flush()
            return True, item.last_error_code
    else:
        item.status = "skipped" if scope_excluded else "succeeded"
        item.last_error_code = "skipped_filtered" if scope_excluded else None
        item.processed_at = current_time
        if scope_excluded:
            _increment(job, "skipped_count")
        else:
            counter = {
                "created": "created_count",
                "updated": "updated_count",
                "deleted": "deleted_count",
                "unavailable": "updated_count",
                "cancelled": "updated_count",
            }.get(outcome or change.remote_change.change_type)
            if counter:
                _increment(job, counter)
    await db.flush()
    return False, None


async def _run_macos_continuity_job(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    account: ContinuityAccount,
    source: EmailSource | CalendarSource | ReminderSource,
    worker_id: str,
    provider: object,
    access_marker: str,
    dispatcher: Dispatcher | None,
    current_time: datetime,
    fence_clock: Clock,
) -> ContinuitySyncJob:
    job_id = job.id
    checkpoint_id = checkpoint.id
    account_id = checkpoint.account_id
    source_id = checkpoint.source_id
    source_kind = checkpoint.source_kind
    collection_id = checkpoint.collection_id
    original_cursor = checkpoint.cursor
    original_cursor_version = int(checkpoint.cursor_version or 0)
    fence = int(job.lease_fence or 0)
    checkpoint.last_started_at = current_time
    local_dispatcher = dispatcher or dispatch_macos_continuity_change

    async def before_commit() -> None:
        await _lock_commit_fence(
            db,
            job_id=job.id,
            worker_id=worker_id,
            fence=fence,
            now=fence_clock(),
        )

    try:
        # The claimed lease is checked again immediately after the native read.
        # Validate the whole provider page (including cursor size/shape) before
        # this runner writes or commits any database state.
        provider_round = await _macos_provider_round(
            checkpoint=checkpoint,
            source=source,
            provider=provider,
            access_marker=access_marker,
            claimed_at=current_time,
        )
        page, next_state, window = provider_round
        page_input_cursor = provider_round.page_input_cursor
        undated_authority_round = provider_round.undated_authority_round
        if not await renew_continuity_lease(
            db,
            job=job,
            worker_id=worker_id,
            now=fence_clock(),
        ):
            raise ContinuityLeaseLost()
        source.status = "connected"
        source.last_error = None
        retryable_item = False
        retry_error_code: str | None = None
        for native_change in page.changes:
            change = _adapt_macos_change(
                native_change,
                source_kind=checkpoint.source_kind,
            )
            retryable, error_code = await _process_macos_job_item(
                db,
                account=account,
                source=source,
                job=job,
                checkpoint=checkpoint,
                change=change,
                provider=provider,
                access_marker=access_marker,
                dispatcher=local_dispatcher,
                before_commit=before_commit,
                window=window,
                worker_id=worker_id,
                fence_clock=fence_clock,
                current_time=current_time,
            )
            if retryable:
                retryable_item = True
                retry_error_code = retry_error_code or error_code

        await _lock_local_scope_fence_rows(
            db,
            account_id=account_id,
            checkpoint_id=checkpoint_id,
        )
        if not await _fence_valid(
            db,
            job=job,
            worker_id=worker_id,
            fence=fence,
            now=fence_clock(),
        ):
            raise ContinuityLeaseLost()
        if retryable_item:
            checkpoint.cursor = encode_local_checkpoint(
                _local_retry_checkpoint_state(
                    original_cursor=original_cursor,
                    source_kind=source_kind,
                    collection_id=collection_id,
                    window=window,
                    native_cursor=page_input_cursor,
                    undated_authority_round=undated_authority_round,
                )
            )
            checkpoint.cursor_version = original_cursor_version + 1
            checkpoint.last_error_code = retry_error_code or "item_processing_failed"
            job.status = "partial"
            job.error_summary = checkpoint.last_error_code
            job.lease_owner = None
            job.lease_expires_at = current_time + timedelta(seconds=30)
            job.completed_at = None
            await db.commit()
            return job

        if next_state.terminal:
            authority_complete = next_state.initial_snapshot_complete and (
                source_kind != "reminder" or undated_authority_round
            )
            missing_changes = await _reconcile_macos_snapshot(
                db,
                job=job,
                checkpoint=checkpoint,
                source=source,
                window=window,
                initial_snapshot_complete=authority_complete,
            )
            for missing_change in missing_changes:
                retryable, error_code = await _process_macos_job_item(
                    db,
                    account=account,
                    source=source,
                    job=job,
                    checkpoint=checkpoint,
                    change=missing_change,
                    provider=provider,
                    access_marker=access_marker,
                    dispatcher=local_dispatcher,
                    before_commit=before_commit,
                    window=window,
                    worker_id=worker_id,
                    fence_clock=fence_clock,
                    current_time=current_time,
                )
                if retryable:
                    retryable_item = True
                    retry_error_code = retry_error_code or error_code
            await _lock_local_scope_fence_rows(
                db,
                account_id=account_id,
                checkpoint_id=checkpoint_id,
            )
            if not await _fence_valid(
                db,
                job=job,
                worker_id=worker_id,
                fence=fence,
                now=fence_clock(),
            ):
                raise ContinuityLeaseLost()
            if retryable_item:
                checkpoint.cursor = encode_local_checkpoint(
                    _local_retry_checkpoint_state(
                        original_cursor=original_cursor,
                        source_kind=source_kind,
                        collection_id=collection_id,
                        window=window,
                        native_cursor=page_input_cursor,
                        undated_authority_round=undated_authority_round,
                    )
                )
                checkpoint.cursor_version = original_cursor_version + 1
                checkpoint.last_error_code = (
                    retry_error_code or "item_processing_failed"
                )
                job.status = "partial"
                job.error_summary = checkpoint.last_error_code
                job.lease_owner = None
                job.lease_expires_at = current_time + timedelta(seconds=30)
                job.completed_at = None
                await db.commit()
                return job

        checkpoint.cursor = encode_local_checkpoint(next_state)
        checkpoint.cursor_version = original_cursor_version + 1
        checkpoint.last_succeeded_at = current_time
        checkpoint.last_error_code = None
        source.last_sync_at = current_time
        job.lease_owner = None
        job.lease_expires_at = None
        if next_state.terminal:
            job.status = _macos_terminal_job_status(job)
            if job.status == "succeeded":
                job.error_summary = None
            elif job.error_summary is None:
                job.error_summary = "item_processing_failed"
            job.completed_at = current_time
        else:
            # Keep this job active across native pages so its durable item set
            # is the complete stable-snapshot seen set.
            job.status = "queued"
            job.completed_at = None
        await db.commit()
    except ContinuityLeaseLost:
        await db.rollback()
        checkpoint.cursor = original_cursor
        checkpoint.cursor_version = original_cursor_version
    except (ProviderError, LocalCheckpointInvalid) as exc:
        await db.rollback()
        if isinstance(exc, LocalCheckpointInvalid):
            code, disposition = exc.code, "failed"
        else:
            code, disposition = classify_macos_provider_error(exc)
        try:
            job = await _lock_commit_fence(
                db,
                job_id=job_id,
                worker_id=worker_id,
                fence=fence,
                now=fence_clock(),
            )
            checkpoint = (
                await db.execute(
                    select(ContinuitySyncCheckpoint)
                    .where(
                        ContinuitySyncCheckpoint.id == checkpoint_id,
                        ContinuitySyncCheckpoint.account_id == account_id,
                        ContinuitySyncCheckpoint.source_kind == source_kind,
                        ContinuitySyncCheckpoint.collection_id == collection_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if checkpoint is None:
                raise ContinuityLeaseLost()
        except ContinuityLeaseLost:
            await db.rollback()
            return job
        page_retry_item = None
        if disposition == "retryable" and code != "snapshot_changed":
            page_retry_locator = _macos_page_retry_locator(
                checkpoint_id=checkpoint_id,
                cursor=original_cursor,
            )
            page_retry_item = await _existing_item(
                db,
                job_id=job_id,
                locator=page_retry_locator,
            )
            if page_retry_item is None:
                page_retry_item = ContinuitySyncJobItem(
                    job_id=job_id,
                    provider_locator=page_retry_locator,
                    change_version=None,
                    change_type="updated",
                    status="processing",
                    retry_count=0,
                )
                db.add(page_retry_item)
        if code == "snapshot_changed":
            await db.execute(
                _discard_local_snapshot_items_statement(job_id=job_id)
            )
            checkpoint.cursor = reset_local_checkpoint_after_snapshot_change(
                original_cursor,
                source_kind=source_kind,
                collection_id=collection_id,
            )
            checkpoint.cursor_version = original_cursor_version + 1
        else:
            checkpoint.cursor = original_cursor
            checkpoint.cursor_version = original_cursor_version
        checkpoint.last_error_code = code
        job.error_summary = code
        job.lease_owner = None
        if disposition == "retryable":
            if page_retry_item is None:
                job.status = "queued"
                job.lease_expires_at = current_time + timedelta(seconds=30)
                job.completed_at = None
            else:
                _record_macos_page_retry(
                    item=page_retry_item,
                    job=job,
                    error_code=code,
                    current_time=current_time,
                )
        else:
            job.status = "failed"
            job.lease_expires_at = None
            job.completed_at = current_time
            if disposition == "paused":
                source_model = SOURCE_MODELS[source_kind]
                await db.execute(
                    update(source_model)
                    .where(source_model.id == source_id)
                    .values(status="error", last_error=code)
                )
        await db.commit()
    except Exception:
        # Cursor encoding and commit failures must not escape as an untracked
        # running lease. Recover only while the same lease generation is owned.
        await db.rollback()
        try:
            job = await _lock_commit_fence(
                db,
                job_id=job_id,
                worker_id=worker_id,
                fence=fence,
                now=fence_clock(),
            )
            checkpoint = (
                await db.execute(
                    select(ContinuitySyncCheckpoint)
                    .where(
                        ContinuitySyncCheckpoint.id == checkpoint_id,
                        ContinuitySyncCheckpoint.account_id == account_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if checkpoint is None:
                raise ContinuityLeaseLost()
            checkpoint.cursor = original_cursor
            checkpoint.cursor_version = original_cursor_version
            checkpoint.last_error_code = "local_sync_persistence_failed"
            job.error_summary = "local_sync_persistence_failed"
            job.status = "queued"
            job.lease_owner = None
            job.lease_expires_at = current_time + timedelta(seconds=30)
            job.completed_at = None
            await db.commit()
        except Exception:
            await db.rollback()
            logger.error(
                "local_sync_recovery_failed",
                extra={"job_id": str(job_id), "lease_fence": fence},
            )
            raise ContinuityDispatchError(
                "local_sync_recovery_failed", retryable=True
            ) from None
    return job


async def run_continuity_job(
    db: AsyncSession,
    *,
    job: ContinuitySyncJob,
    checkpoint: ContinuitySyncCheckpoint,
    account: ContinuityAccount,
    source: EmailSource | CalendarSource | ReminderSource,
    worker_id: str,
    provider: object | None = None,
    access_token: str | None = None,
    dispatcher: Dispatcher | None = None,
    token_refresher: TokenRefresher | None = None,
    now: datetime | None = None,
    clock: Clock | None = None,
) -> ContinuitySyncJob:
    """Process metadata or replay durable items under a fenced lease."""

    run_clock = clock or _now
    current_time = now or run_clock()
    # A supplied ``now`` is the deterministic lease snapshot for tests and
    # explicit callers, while provider retry deadlines still use the run
    # clock. Production workers supply neither and therefore use live UTC for
    # both concerns.
    fence_clock = clock or ((lambda: now) if now is not None else run_clock)
    job_id = job.id
    checkpoint_id = checkpoint.id
    original_cursor = checkpoint.cursor
    original_cursor_version = int(checkpoint.cursor_version or 0)
    fence = int(job.lease_fence or 0)
    if job.status != "running" or job.lease_owner != worker_id:
        raise RuntimeError("continuity_lease_not_owned")
    provider = provider or _provider_for_sync_account(account)
    dispatcher_available = dispatcher is not None
    dispatcher = dispatcher or _unavailable_dispatcher
    checkpoint.last_started_at = current_time

    async def before_commit() -> None:
        await _lock_commit_fence(
            db,
            job_id=job_id,
            worker_id=worker_id,
            fence=fence,
            now=fence_clock(),
        )

    if account.provider == "macos_local":
        if access_token is None:
            access_token = await _sync_access_marker(db, account)
        return await _run_macos_continuity_job(
            db,
            job=job,
            checkpoint=checkpoint,
            account=account,
            source=source,
            worker_id=worker_id,
            provider=provider,
            access_marker=access_token,
            dispatcher=(dispatcher if dispatcher_available else None),
            current_time=current_time,
            fence_clock=fence_clock,
        )

    try:
        if not await renew_continuity_lease(db, job=job, worker_id=worker_id, now=current_time):
            raise ContinuityLeaseLost()

        persisted_items = list((await db.execute(
            select(ContinuitySyncJobItem).where(ContinuitySyncJobItem.job_id == job.id)
        )).scalars().all())
        retry_items = [item for item in persisted_items if item.status == "retry"]
        replay_only = bool(retry_items) and all(
            item.status in {"succeeded", "skipped", "retry"} for item in persisted_items
        )
        if replay_only and not dispatcher_available:
            if not await _fence_valid(
                db, job=job, worker_id=worker_id, fence=fence, now=current_time,
            ):
                raise ContinuityLeaseLost()
            job.status = "partial"
            job.lease_owner = None
            job.completed_at = None
            await db.commit()
            return job
        if access_token is None:
            access_token = await _sync_access_marker(db, account)
        if replay_only:
            changes = RemoteChangeSet(
                changes=tuple(
                    RemoteChange(None, item.change_type, item.provider_locator, item.change_version)
                    for item in retry_items
                ),
                cursor=checkpoint.cursor or "",
            )
            if checkpoint.source_kind == "calendar":
                start = source.initial_sync_since
                end = source.sync_until
                if start is None or end is None:
                    raise CalendarWindowMismatch()
                calendar_window = TimeWindow(start=start, end=end)
            else:
                calendar_window = None
        else:
            changes, calendar_window, access_token = await _provider_round(
                db, account=account, checkpoint=checkpoint, source=source,
                provider=provider, access_token=access_token, token_refresher=token_refresher,
            )
            if not await renew_continuity_lease(db, job=job, worker_id=worker_id, now=fence_clock()):
                raise ContinuityLeaseLost()
            job.discovered_count = len(changes.changes)

        round_items: list[ContinuitySyncJobItem] = []
        non_durable = False
        provider_retry_deadline: datetime | None = None
        for change in changes.changes:
            existing = await _existing_item(db, job_id=job.id, locator=change.locator)
            if existing is not None and existing.change_version == change.change_version and existing.status in {"succeeded", "skipped"}:
                round_items.append(existing)
                continue
            if not change.locator:
                raise ProviderError("provider_invalid_response")
            item = existing or ContinuitySyncJobItem(
                job_id=job.id, provider_locator=change.locator, change_type=change.change_type,
                retry_count=0,
            )
            if existing is None:
                db.add(item)
            item.change_version = change.change_version

            scoped_change = change
            if replay_only and change.change_type != "deleted":
                try:
                    scoped_change = await _metadata_change(provider, access_token, checkpoint, change)
                    if not await renew_continuity_lease(
                        db, job=job, worker_id=worker_id, now=fence_clock(),
                    ):
                        raise ContinuityLeaseLost()
                except ContinuityLeaseLost:
                    raise
                except ProviderError as exc:
                    if exc.code == "resource_not_found":
                        scoped_change = RemoteChange(None, "deleted", change.locator, change.change_version)
                    elif exc.code == "cursor_invalid":
                        raise
                    else:
                        item.status = "retry"
                        item.last_error_code = map_continuity_provider_error(exc)
                        item.retry_count = int(item.retry_count or 0) + 1
                        _increment(job, "retry_count")
                        retry_after = _bounded_retry_after(exc)
                        if retry_after is not None:
                            deadline = run_clock() + timedelta(seconds=retry_after)
                            provider_retry_deadline = max(provider_retry_deadline or deadline, deadline)
                        await db.flush()
                        round_items.append(item)
                        continue

            # A filtered Graph delta may still emit sparse read-state changes
            # without ``receivedDateTime``. Resolve only bounded metadata so an
            # existing in-range identity can converge without treating the
            # sparse row as out of range or fetching private body content.
            if (
                checkpoint.source_kind == "email"
                and scoped_change.change_type != "deleted"
                and isinstance(scoped_change.record, RemoteEmail)
                and not scoped_change.record.received_at
            ):
                try:
                    scoped_change = await _metadata_change(
                        provider, access_token, checkpoint, scoped_change
                    )
                    if not await renew_continuity_lease(
                        db, job=job, worker_id=worker_id, now=fence_clock()
                    ):
                        raise ContinuityLeaseLost()
                except ContinuityLeaseLost:
                    raise
                except ProviderError as exc:
                    if exc.code == "resource_not_found":
                        scoped_change = RemoteChange(
                            None,
                            "deleted",
                            change.locator,
                            change.change_version,
                        )
                    elif exc.code == "cursor_invalid":
                        raise
                    else:
                        item.status = "retry"
                        item.last_error_code = map_continuity_provider_error(exc)
                        item.retry_count = int(item.retry_count or 0) + 1
                        _increment(job, "retry_count")
                        retry_after = _bounded_retry_after(exc)
                        if retry_after is not None:
                            deadline = run_clock() + timedelta(seconds=retry_after)
                            provider_retry_deadline = max(
                                provider_retry_deadline or deadline, deadline
                            )
                        await db.flush()
                        round_items.append(item)
                        continue

            if not _scope_allows(source, scoped_change):
                item.change_type = scoped_change.change_type
                if dispatcher_available:
                    item.status = "processing"
                    item.last_error_code = None
                    await db.flush()
                    try:
                        if not await renew_continuity_lease(
                            db,
                            job=job,
                            worker_id=worker_id,
                            now=fence_clock(),
                        ):
                            raise ContinuityLeaseLost()
                        await dispatcher(
                            db=db,
                            account=account,
                            source=source,
                            job=job,
                            item=item,
                            change=_scope_exclusion_change(scoped_change),
                            provider=provider,
                            access_token=access_token,
                            before_commit=before_commit,
                            window=calendar_window,
                            scope_excluded=True,
                        )
                    except ContinuityLeaseLost:
                        raise
                    except ContinuityDispatchError as exc:
                        item.last_error_code = exc.code
                        if exc.retryable:
                            item.status = "retry"
                            item.retry_count = int(item.retry_count or 0) + 1
                            _increment(job, "retry_count")
                        elif exc.code == "continuity_dispatcher_unavailable":
                            item.status = "pending"
                            non_durable = True
                        else:
                            item.status = "skipped"
                            item.processed_at = current_time
                            _increment(job, "skipped_count")
                        await db.flush()
                        round_items.append(item)
                        continue
                    except ProviderError as exc:
                        item.status = "retry"
                        item.last_error_code = map_continuity_provider_error(exc)
                        item.retry_count = int(item.retry_count or 0) + 1
                        _increment(job, "retry_count")
                        await db.flush()
                        round_items.append(item)
                        continue
                    except Exception:
                        item.status = "retry"
                        item.last_error_code = "item_processing_failed"
                        item.retry_count = int(item.retry_count or 0) + 1
                        _increment(job, "retry_count")
                        await db.flush()
                        round_items.append(item)
                        continue
                item.status = "skipped"
                item.last_error_code = "skipped_filtered"
                item.processed_at = current_time
                _increment(job, "skipped_count")
                await db.flush()
                round_items.append(item)
                continue

            item.change_type = scoped_change.change_type
            item.status = "processing"
            item.last_error_code = None
            await db.flush()
            full_scope_excluded = False
            try:
                try:
                    full_change = await _full_change(provider, access_token, checkpoint, scoped_change)
                except ProviderError as exc:
                    if replay_only and exc.code == "resource_not_found":
                        full_change = RemoteChange(None, "deleted", change.locator, change.change_version)
                        item.change_type = "deleted"
                    elif replay_only and exc.code == "cursor_invalid":
                        item.status = "retry"
                        item.last_error_code = map_continuity_provider_error(exc)
                        raise
                    else:
                        raise
                if not await renew_continuity_lease(db, job=job, worker_id=worker_id, now=fence_clock()):
                    raise ContinuityLeaseLost()
                full_scope_excluded = not _scope_allows(source, full_change)
                if full_scope_excluded:
                    full_change = _scope_exclusion_change(full_change)
                outcome = await dispatcher(
                    db=db,
                    account=account,
                    source=source,
                    job=job,
                    item=item,
                    change=full_change,
                    provider=provider,
                    access_token=access_token,
                    before_commit=before_commit,
                    window=calendar_window,
                    **({"scope_excluded": True} if full_scope_excluded else {}),
                )
            except ContinuityLeaseLost:
                raise
            except ContinuityDispatchError as exc:
                item.last_error_code = exc.code
                if exc.retryable:
                    item.retry_count = int(item.retry_count or 0) + 1
                    item.status = "retry"
                    _increment(job, "retry_count")
                elif exc.code == "continuity_dispatcher_unavailable":
                    item.status = "pending"
                    non_durable = True
                else:
                    item.status = "skipped"
                    item.processed_at = current_time
                    _increment(job, "skipped_count")
            except ProviderError as exc:
                if replay_only and exc.code == "cursor_invalid":
                    raise
                item.status = "retry"
                item.last_error_code = map_continuity_provider_error(exc)
                item.retry_count = int(item.retry_count or 0) + 1
                _increment(job, "retry_count")
                retry_after = _bounded_retry_after(exc)
                if retry_after is not None:
                    deadline = run_clock() + timedelta(seconds=retry_after)
                    provider_retry_deadline = max(provider_retry_deadline or deadline, deadline)
            except Exception:
                item.status = "retry"
                item.last_error_code = "item_processing_failed"
                item.retry_count = int(item.retry_count or 0) + 1
                _increment(job, "retry_count")
            else:
                item.processed_at = current_time
                if full_scope_excluded:
                    item.status = "skipped"
                    item.last_error_code = "skipped_filtered"
                    _increment(job, "skipped_count")
                else:
                    item.status = "succeeded"
                    counter = {"created": "created_count", "updated": "updated_count", "deleted": "deleted_count"}.get(outcome or full_change.change_type)
                    if counter:
                        _increment(job, counter)
            await db.flush()
            round_items.append(item)

        if not await _fence_valid(db, job=job, worker_id=worker_id, fence=fence, now=fence_clock()):
            raise ContinuityLeaseLost()
        if non_durable:
            job.status = "queued"
            job.error_summary = "continuity_dispatcher_unavailable"
            job.lease_expires_at = current_time + timedelta(seconds=30)
            job.lease_owner = None
            await db.commit()
            return job

        if not replay_only:
            checkpoint.cursor = (
                _calendar_cursor(
                    changes.cursor, calendar_window, checkpoint.collection_id
                )
                if calendar_window
                else changes.cursor
            )
            checkpoint.cursor_version = original_cursor_version + 1
            checkpoint.last_succeeded_at = current_time
            checkpoint.last_error_code = None
        has_retry = any(item.status == "retry" for item in round_items)
        job.status = "partial" if has_retry else "succeeded"
        job.error_summary = None
        job.lease_owner = None
        retry_deadline = current_time + timedelta(seconds=30)
        if provider_retry_deadline is not None:
            retry_deadline = max(retry_deadline, provider_retry_deadline)
        job.lease_expires_at = retry_deadline if has_retry else None
        job.completed_at = None if has_retry else current_time
        await db.commit()
    except ContinuityLeaseLost:
        await db.rollback()
        checkpoint.cursor = original_cursor
        checkpoint.cursor_version = original_cursor_version
        return job
    except CalendarWindowMismatch as exc:
        if await _fence_valid(db, job=job, worker_id=worker_id, fence=fence, now=fence_clock()):
            checkpoint.last_error_code = exc.code
            job.status = "failed"
            job.error_summary = exc.code
            job.lease_owner = None
            job.lease_expires_at = None
            job.completed_at = current_time
            await db.commit()
        return job
    except (ProviderError, ContinuityOAuthError, ValueError, KeyError, TypeError) as exc:
        if not isinstance(exc, (ProviderError, ContinuityOAuthError)):
            exc = ContinuityOAuthError("authentication_required")
        if await _fence_valid(db, job=job, worker_id=worker_id, fence=fence, now=fence_clock()):
            await _mark_provider_failure(
                db, job=job, checkpoint=checkpoint, account=account, exc=exc, now=current_time,
            )
        return job
    except Exception:
        await db.rollback()
        await _mark_durable_failure_if_owned(
            db, job=job, checkpoint=checkpoint, job_id=job_id, checkpoint_id=checkpoint_id,
            worker_id=worker_id, fence=fence,
            now=current_time, original_cursor=original_cursor,
            original_cursor_version=original_cursor_version,
        )
    return job


async def _load_job_context(
    db: AsyncSession,
    job: ContinuitySyncJob,
) -> tuple[
    ContinuitySyncCheckpoint,
    ContinuityAccount,
    EmailSource | CalendarSource | ReminderSource,
]:
    checkpoint = (
        await db.execute(
            select(ContinuitySyncCheckpoint)
            .where(ContinuitySyncCheckpoint.id == job.checkpoint_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    account = (
        await db.execute(
            select(ContinuityAccount).where(
                ContinuityAccount.id == job.account_id,
                ContinuityAccount.organization_id == job.organization_id,
            )
        )
    ).scalar_one_or_none()
    model = SOURCE_MODELS.get(job.source_kind)
    if model is None:
        raise RuntimeError("continuity_job_source_kind_invalid")
    source = (
        await db.execute(
            select(model).where(
                model.id == job.source_id,
                model.organization_id == job.organization_id,
                model.continuity_account_id == job.account_id,
            )
        )
    ).scalar_one_or_none()
    if checkpoint is None or account is None or source is None:
        raise RuntimeError("continuity_job_context_missing")
    return checkpoint, account, source


async def resume_continuity_jobs(
    *,
    worker_id: str = "continuity-resume",
    max_jobs: int = 100,
    dispatcher: Dispatcher | None = None,
    session_factory=async_session,
) -> int:
    """Reclaim bounded queued/expired jobs after process restart."""

    resumed = 0
    for _ in range(max(0, max_jobs)):
        async with session_factory() as db:
            job = await claim_continuity_job(db, worker_id=worker_id, now=_now())
            if job is None:
                break
            try:
                checkpoint, account, source = await _load_job_context(db, job)
                await run_continuity_job(
                    db,
                    job=job,
                    checkpoint=checkpoint,
                    account=account,
                    source=source,
                    worker_id=worker_id,
                    dispatcher=(
                        dispatcher
                        if dispatcher is not None
                        else (
                            None
                            if account.provider == "macos_local"
                            else dispatch_continuity_change
                        )
                    ),
                )
            except Exception:
                await db.rollback()
                logger.info("continuity_resume_job_failed job_id=%s", job.id)
                continue
            resumed += 1
    return resumed


def _next_sync_update_statement(
    model: type[EmailSource] | type[CalendarSource] | type[ReminderSource],
    *,
    source: EmailSource | CalendarSource | ReminderSource,
    now: datetime,
):
    """Advance only a source that a concurrent disconnect has not disabled."""

    next_sync_at = now + timedelta(
        minutes=max(15, int(source.sync_interval_minutes or 60))
    )
    return (
        update(model)
        .where(
            model.id == source.id,
            model.organization_id == source.organization_id,
            model.continuity_account_id == source.continuity_account_id,
            model.sync_enabled.is_(True),
            model.auto_sync.is_(True),
        )
        .values(next_sync_at=next_sync_at)
        .execution_options(synchronize_session=False)
    )


async def _schedule_due_sources(db: AsyncSession, *, now: datetime) -> int:
    local_enabled = _local_macos_scheduler_enabled(
        enabled=settings.ENABLE_MACOS_CONTINUITY_SOURCES,
        deployment_profile=settings.DEPLOYMENT_PROFILE,
    )
    scheduled = 0
    for model in SOURCE_MODELS.values():
        result = await db.execute(
            select(model)
            .where(
                model.continuity_account_id.is_not(None),
                model.status == "connected",
                model.sync_enabled.is_(True),
                model.auto_sync.is_(True),
                or_(model.next_sync_at.is_(None), model.next_sync_at <= now),
            )
            .limit(20)
        )
        for source in result.scalars().all():
            account = (
                await db.execute(
                    select(ContinuityAccount).where(
                        ContinuityAccount.id == source.continuity_account_id,
                        ContinuityAccount.organization_id == source.organization_id,
                        ContinuityAccount.created_by == source.created_by,
                        ContinuityAccount.status == "connected",
                    )
                )
            ).scalar_one_or_none()
            if account is None:
                continue
            if account.provider == "macos_local" and not local_enabled:
                continue
            await enqueue_account_continuity_syncs(
                db,
                account=account,
                requested_by=source.created_by,
                source_ids=(source.id,),
            )
            # A disconnect may complete after enqueue releases the account lock.
            # The conditional write cannot restore scheduler state after that
            # disconnect has disabled the source.
            await db.execute(
                _next_sync_update_statement(model, source=source, now=now)
            )
            scheduled += 1
    await db.commit()
    return scheduled


def _local_macos_scheduler_enabled(
    *, enabled: bool, deployment_profile: object
) -> bool:
    profile = getattr(deployment_profile, "value", deployment_profile)
    return bool(enabled and profile in {"development", "desktop"})


async def continuity_sync_scheduler_loop(
    *,
    poll_seconds: float = 60.0,
    session_factory=async_session,
) -> None:
    """Enqueue opt-in due sources; workers and dispatchers remain separate."""

    while True:
        try:
            async with session_factory() as db:
                await _schedule_due_sources(db, now=_now())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("continuity_sync_scheduler_failed")
        await asyncio.sleep(max(1.0, poll_seconds))


async def continuity_sync_worker_loop(
    *,
    poll_seconds: float = 2.0,
    session_factory=async_session,
) -> None:
    """Process manual or scheduled durable jobs without owning enqueue policy."""

    while True:
        try:
            resumed = await resume_continuity_jobs(
                max_jobs=1,
                session_factory=session_factory,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("continuity_sync_worker_failed")
            resumed = 0
        if resumed == 0:
            await asyncio.sleep(max(0.1, poll_seconds))
        else:
            await asyncio.sleep(0)
