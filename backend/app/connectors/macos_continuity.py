"""Credential-free read-only continuity adapter for the local macOS bridge."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr
from typing import Literal, Protocol
from urllib.parse import unquote, urlparse

from app.connectors.continuity_base import (
    Channel,
    ProviderError,
    ProviderRevokeResult,
    RemoteAccount,
    RemoteAttachment,
    RemoteBlob,
    RemoteCalendarEvent,
    RemoteCollection,
    RemoteDateTime,
    RemoteEmail,
    RemoteParticipant,
    RemoteReminder,
    RemoteReminderDueDateComponents,
    TimeWindow,
)


@dataclass(frozen=True)
class MacOSRemoteChange:
    """One lossless native change; Task 9 decides persistence semantics."""

    native_change_type: Literal["upsert", "deleted", "unavailable"]
    provider_identity: str
    locator: str
    version: str
    updated_at: str
    record: RemoteEmail | RemoteCalendarEvent | RemoteReminder | None


@dataclass(frozen=True)
class MacOSRemoteChangePage:
    """Native pagination and snapshot truth, separate from shared Graph DTOs."""

    changes: tuple[MacOSRemoteChange, ...]
    cursor: str | None
    snapshot_complete: bool
    initial_snapshot_complete: bool | None


class MacOSContinuityProviderProtocol(Protocol):
    """Typing boundary for Task 9's explicit local-page adaptation."""

    provider: str

    async def account_identity(self, access_token: str) -> RemoteAccount: ...

    async def list_mail_folders(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]: ...

    async def list_calendars(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]: ...

    async def list_reminder_lists(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]: ...

    async def email_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        *,
        initial_sync_since: datetime | None = None,
        window: TimeWindow | None = None,
    ) -> MacOSRemoteChangePage: ...

    async def calendar_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> MacOSRemoteChangePage: ...

    async def reminder_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> MacOSRemoteChangePage: ...

    async def email_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteEmail: ...

    async def calendar_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteCalendarEvent: ...

    async def reminder_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteReminder: ...


class MacOSContinuityProvider:
    """Map the native bridge protocol without retaining OAuth-like markers."""

    provider = "macos_local"

    def __init__(self, *, bridge: object, device_id: str):
        normalized_device_id = device_id.strip()
        if not normalized_device_id:
            raise ValueError("invalid_local_device_id")
        self._bridge = bridge
        self._device_id = normalized_device_id

    @staticmethod
    def _invalid() -> None:
        raise ProviderError("provider_invalid_response")

    @classmethod
    def _required_string(
        cls, payload: Mapping[str, object], name: str, *, nonempty: bool = True
    ) -> str:
        value = payload.get(name)
        if not isinstance(value, str) or (nonempty and not value):
            cls._invalid()
        return value

    @classmethod
    def _optional_string(
        cls, payload: Mapping[str, object], name: str
    ) -> str | None:
        if name not in payload or payload[name] is None:
            return None
        value = payload[name]
        if not isinstance(value, str):
            cls._invalid()
        return value

    @classmethod
    def _required_bool(cls, payload: Mapping[str, object], name: str) -> bool:
        value = payload.get(name)
        if not isinstance(value, bool):
            cls._invalid()
        return value

    @classmethod
    def _optional_bool(
        cls, payload: Mapping[str, object], name: str
    ) -> bool | None:
        if name not in payload or payload[name] is None:
            return None
        value = payload[name]
        if not isinstance(value, bool):
            cls._invalid()
        return value

    @classmethod
    def _required_integer(cls, payload: Mapping[str, object], name: str) -> int:
        value = payload.get(name)
        if not isinstance(value, int) or isinstance(value, bool):
            cls._invalid()
        return value

    @classmethod
    def _optional_integer(
        cls, payload: Mapping[str, object], name: str
    ) -> int | None:
        if name not in payload or payload[name] is None:
            return None
        value = payload[name]
        if not isinstance(value, int) or isinstance(value, bool):
            cls._invalid()
        return value

    @classmethod
    def _required_strings(
        cls,
        payload: Mapping[str, object],
        name: str,
        *,
        nonempty_items: bool = False,
    ) -> tuple[str, ...]:
        value = payload.get(name)
        if not isinstance(value, list) or not all(
            isinstance(item, str) and (not nonempty_items or bool(item))
            for item in value
        ):
            cls._invalid()
        return tuple(value)

    @classmethod
    def _optional_strings(
        cls, payload: Mapping[str, object], name: str
    ) -> tuple[str, ...] | None:
        if name not in payload or payload[name] is None:
            return None
        return cls._required_strings(payload, name)

    @classmethod
    def _timestamp_value(cls, value: object) -> str:
        if not isinstance(value, str):
            cls._invalid()
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            cls._invalid()
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            cls._invalid()
        return value

    @classmethod
    def _required_timestamp(
        cls, payload: Mapping[str, object], name: str
    ) -> str:
        if name not in payload or payload[name] is None:
            cls._invalid()
        return cls._timestamp_value(payload[name])

    @classmethod
    def _optional_timestamp(
        cls, payload: Mapping[str, object], name: str
    ) -> str | None:
        if name not in payload or payload[name] is None:
            return None
        return cls._timestamp_value(payload[name])

    @classmethod
    def _known_keys(cls, payload: Mapping[str, object], allowed: set[str]) -> None:
        if not all(isinstance(key, str) for key in payload) or not set(
            payload
        ).issubset(allowed):
            cls._invalid()

    @classmethod
    def _participant(cls, value: object) -> RemoteParticipant | None:
        if value is None:
            return None
        if not isinstance(value, str):
            cls._invalid()
        normalized = value.strip()
        if normalized.lower().startswith("mailto:"):
            address = unquote(urlparse(normalized).path)
            return RemoteParticipant(email=address or None, name=None)
        name, address = parseaddr(normalized)
        if address and "@" in address:
            return RemoteParticipant(email=address, name=name or None)
        return RemoteParticipant(email=None, name=normalized)

    @classmethod
    def _participants(
        cls, payload: Mapping[str, object], name: str
    ) -> tuple[RemoteParticipant, ...]:
        values = cls._required_strings(payload, name)
        return tuple(cls._participant(item) for item in values)

    @classmethod
    def _due_date_components(
        cls, value: object
    ) -> RemoteReminderDueDateComponents | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            cls._invalid()
        cls._known_keys(
            value,
            {
                "calendar_identifier", "time_zone_identifier", "era", "year",
                "month", "day", "hour", "minute", "second", "nanosecond",
                "weekday", "weekday_ordinal", "quarter", "week_of_month",
                "week_of_year", "year_for_week_of_year", "is_leap_month",
            },
        )
        return RemoteReminderDueDateComponents(
            calendar_identifier=cls._optional_string(
                value, "calendar_identifier"
            ),
            time_zone_identifier=cls._optional_string(
                value, "time_zone_identifier"
            ),
            era=cls._optional_integer(value, "era"),
            year=cls._optional_integer(value, "year"),
            month=cls._optional_integer(value, "month"),
            day=cls._optional_integer(value, "day"),
            hour=cls._optional_integer(value, "hour"),
            minute=cls._optional_integer(value, "minute"),
            second=cls._optional_integer(value, "second"),
            nanosecond=cls._optional_integer(value, "nanosecond"),
            weekday=cls._optional_integer(value, "weekday"),
            weekday_ordinal=cls._optional_integer(value, "weekday_ordinal"),
            quarter=cls._optional_integer(value, "quarter"),
            week_of_month=cls._optional_integer(value, "week_of_month"),
            week_of_year=cls._optional_integer(value, "week_of_year"),
            year_for_week_of_year=cls._optional_integer(
                value, "year_for_week_of_year"
            ),
            is_leap_month=cls._optional_bool(value, "is_leap_month"),
        )

    @classmethod
    def _email(
        cls,
        payload: Mapping[str, object],
        *,
        version: str | None = None,
        updated_at: str | None = None,
    ) -> RemoteEmail:
        cls._known_keys(payload, {
            "id", "title", "occurred_at", "locator", "mail_account_identifier",
            "mailbox_path", "mail_local_message_identifier", "message_identifier",
            "in_reply_to", "references", "sender", "to_recipients",
            "cc_recipients", "sent_at", "received_at", "modified_at", "body",
            "body_content_type", "mail_original_content_type",
        })
        record_id = cls._required_string(payload, "id")
        cls._required_timestamp(payload, "occurred_at")
        cls._required_string(payload, "locator")
        account_id = cls._required_string(payload, "mail_account_identifier")
        mailbox_path = cls._required_strings(payload, "mailbox_path", nonempty_items=True)
        if not mailbox_path:
            cls._invalid()
        local_message_id = cls._required_integer(payload, "mail_local_message_identifier")
        if local_message_id <= 0:
            cls._invalid()
        references = cls._required_strings(payload, "references")
        to_recipients = cls._participants(payload, "to_recipients")
        cc_recipients = cls._participants(payload, "cc_recipients")
        received_at = cls._required_timestamp(payload, "received_at")
        original_content_type = cls._required_string(payload, "mail_original_content_type")
        body = cls._optional_string(payload, "body")
        body_content_type = cls._optional_string(payload, "body_content_type")
        if (body is None and body_content_type is not None) or (
            body is not None and body_content_type != "text/plain"
        ):
            cls._invalid()
        sender = cls._participant(payload.get("sender"))
        return RemoteEmail(
            id=record_id,
            conversation_id=None,
            internet_message_id=cls._optional_string(payload, "message_identifier"),
            subject=cls._optional_string(payload, "title"),
            body_content=body,
            body_content_type=body_content_type,
            sender=sender,
            from_recipient=sender,
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            received_at=received_at,
            sent_at=cls._optional_timestamp(payload, "sent_at"),
            last_modified_at=cls._optional_timestamp(payload, "modified_at"),
            web_url=None,
            change_version=version,
            attachments=(),
            in_reply_to=cls._optional_string(payload, "in_reply_to"),
            references=references,
            mail_account_identifier=account_id,
            mailbox_path=mailbox_path,
            mail_local_message_identifier=local_message_id,
            mail_original_content_type=original_content_type,
        )

    @classmethod
    def _calendar(
        cls,
        payload: Mapping[str, object],
        *,
        version: str | None = None,
        updated_at: str | None = None,
    ) -> RemoteCalendarEvent:
        cls._known_keys(payload, {
            "id", "title", "occurred_at", "locator", "calendar_item_identifier",
            "calendar_item_external_identifier", "series_identifier",
            "instance_start_at", "end_at", "is_all_day", "time_zone_identifier",
            "attendees", "organizer", "location", "url", "recurrence_rules",
            "status", "notes", "last_modified_at",
        })
        record_id = cls._required_string(payload, "id")
        start_at = cls._required_timestamp(payload, "occurred_at")
        cls._required_string(payload, "locator")
        calendar_item_id = cls._required_string(payload, "calendar_item_identifier")
        instance_start = cls._required_timestamp(payload, "instance_start_at")
        end_at = cls._required_timestamp(payload, "end_at")
        parsed_start = datetime.fromisoformat(start_at.replace("Z", "+00:00"))
        parsed_end = datetime.fromisoformat(end_at.replace("Z", "+00:00"))
        if parsed_end < parsed_start:
            cls._invalid()
        is_all_day = cls._required_bool(payload, "is_all_day")
        attendees = cls._participants(payload, "attendees")
        recurrence_rules = cls._required_strings(payload, "recurrence_rules")
        status = cls._required_string(payload, "status")
        if status not in {"confirmed", "cancelled"}:
            cls._invalid()
        last_modified_at = cls._required_timestamp(payload, "last_modified_at")
        time_zone = cls._optional_string(payload, "time_zone_identifier")
        notes = cls._optional_string(payload, "notes")
        return RemoteCalendarEvent(
            id=record_id,
            subject=cls._optional_string(payload, "title"),
            body_content=notes,
            body_content_type="text" if notes is not None else None,
            start=RemoteDateTime(value=start_at, time_zone=time_zone),
            end=RemoteDateTime(value=end_at, time_zone=time_zone),
            location=cls._optional_string(payload, "location"),
            organizer=cls._participant(payload.get("organizer")),
            attendees=attendees,
            is_all_day=is_all_day,
            is_cancelled=status == "cancelled",
            series_master_id=cls._optional_string(payload, "series_identifier"),
            original_start=RemoteDateTime(value=instance_start, time_zone=time_zone),
            last_modified_at=last_modified_at,
            web_url=cls._optional_string(payload, "url"),
            change_version=version,
            calendar_item_identifier=calendar_item_id,
            calendar_item_external_identifier=cls._optional_string(
                payload, "calendar_item_external_identifier"
            ),
            recurrence_rules=recurrence_rules,
            status=status,
        )

    @classmethod
    def _reminder(
        cls,
        payload: Mapping[str, object],
        *,
        version: str | None = None,
        updated_at: str | None = None,
    ) -> RemoteReminder:
        cls._known_keys(payload, {
            "id", "title", "occurred_at", "locator", "calendar_item_identifier",
            "notes", "reminder_list_identifier", "creation_at", "due_at",
            "due_date_components", "completion_at", "last_modified_at",
            "priority", "is_completed",
        })
        record_id = cls._required_string(payload, "id")
        cls._required_string(payload, "locator")
        calendar_item_id = cls._required_string(payload, "calendar_item_identifier")
        reminder_list_id = cls._required_string(payload, "reminder_list_identifier")
        priority = cls._required_integer(payload, "priority")
        is_completed = cls._required_bool(payload, "is_completed")
        cls._optional_timestamp(payload, "occurred_at")
        return RemoteReminder(
            id=record_id,
            title=cls._optional_string(payload, "title"),
            notes=cls._optional_string(payload, "notes"),
            created_at=cls._optional_timestamp(payload, "creation_at"),
            due_at=cls._optional_timestamp(payload, "due_at"),
            completed_at=cls._optional_timestamp(payload, "completion_at"),
            priority=priority,
            is_completed=is_completed,
            last_modified_at=cls._optional_timestamp(payload, "last_modified_at"),
            web_url=None,
            change_version=version,
            calendar_item_identifier=calendar_item_id,
            reminder_list_identifier=reminder_list_id,
            due_date_components=cls._due_date_components(
                payload.get("due_date_components")
            ),
        )

    async def _collections(
        self, source_kind: str, channel: Channel
    ) -> tuple[RemoteCollection, ...]:
        payload = await self._bridge.call(
            method="list_collections", source_kind=source_kind
        )
        rows = payload.get("collections") if isinstance(payload, Mapping) else None
        if not isinstance(rows, list):
            raise ProviderError("provider_invalid_response")
        collections: list[RemoteCollection] = []
        for row in rows:
            if not isinstance(row, Mapping):
                raise ProviderError("provider_invalid_response")
            self._known_keys(row, {"id", "title"})
            collection_id = self._required_string(row, "id")
            title = self._required_string(row, "title", nonempty=False)
            collections.append(
                RemoteCollection(
                    id=collection_id, name=title, channel=channel, web_url=None
                )
            )
        return tuple(collections)

    @classmethod
    def _decode_change_page(
        cls, page: object, *, record_mapper
    ) -> MacOSRemoteChangePage:
        if not isinstance(page, Mapping) or not isinstance(page.get("changes"), list):
            cls._invalid()
        cls._known_keys(
            page,
            {"changes", "cursor", "snapshot_complete", "initial_snapshot_complete"},
        )
        next_cursor = page.get("cursor")
        if next_cursor is not None and not isinstance(next_cursor, str):
            cls._invalid()
        snapshot_complete = page.get("snapshot_complete")
        initial_snapshot_complete = page.get("initial_snapshot_complete")
        if not isinstance(snapshot_complete, bool) or (
            initial_snapshot_complete is not None
            and not isinstance(initial_snapshot_complete, bool)
        ):
            cls._invalid()
        changes: list[MacOSRemoteChange] = []
        for row in page["changes"]:
            if not isinstance(row, Mapping):
                cls._invalid()
            cls._known_keys(
                row,
                {
                    "change_type", "locator", "provider_identity", "version",
                    "updated_at", "record",
                },
            )
            change_type = cls._required_string(row, "change_type")
            if change_type not in {"upsert", "deleted", "unavailable"}:
                cls._invalid()
            locator = cls._required_string(row, "locator")
            version = cls._required_string(row, "version")
            provider_identity = cls._required_string(row, "provider_identity")
            updated_at = cls._required_timestamp(row, "updated_at")
            raw_record = row.get("record")
            if change_type == "upsert":
                if not isinstance(raw_record, Mapping):
                    cls._invalid()
                record = record_mapper(
                    raw_record, version=version, updated_at=updated_at
                )
            elif change_type == "unavailable":
                if raw_record is not None:
                    cls._invalid()
                record = None
            else:
                if raw_record is not None and not isinstance(raw_record, Mapping):
                    cls._invalid()
                record = (
                    record_mapper(raw_record, version=version, updated_at=updated_at)
                    if isinstance(raw_record, Mapping)
                    else None
                )
            if record is not None and (
                record.id != provider_identity
                or cls._required_string(raw_record, "locator") != locator
            ):
                cls._invalid()
            changes.append(
                MacOSRemoteChange(
                    native_change_type=change_type,
                    provider_identity=provider_identity,
                    locator=locator,
                    version=version,
                    updated_at=updated_at,
                    record=record,
                )
            )
        return MacOSRemoteChangePage(
            changes=tuple(changes),
            cursor=next_cursor,
            snapshot_complete=snapshot_complete,
            initial_snapshot_complete=initial_snapshot_complete,
        )

    async def _changes(
        self,
        *,
        source_kind: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
        record_mapper,
    ) -> MacOSRemoteChangePage:
        payload = await self._bridge.call(
            method="changes",
            source_kind=source_kind,
            collection_id=collection_id,
            cursor=cursor,
            start_at=window.start,
            end_at=window.end,
        )
        if not isinstance(payload, Mapping):
            self._invalid()
        self._known_keys(payload, {"changes"})
        return self._decode_change_page(
            payload.get("changes"), record_mapper=record_mapper
        )

    async def _record(
        self,
        *,
        source_kind: str,
        collection_id: str,
        locator: str,
        record_mapper,
    ):
        payload = await self._bridge.call(
            method="record",
            source_kind=source_kind,
            collection_id=collection_id,
            locator=locator,
        )
        if not isinstance(payload, Mapping):
            raise ProviderError("provider_invalid_response")
        if "records" in payload:
            self._known_keys(payload, {"records"})
            records = payload.get("records")
            if not (
                isinstance(records, list)
                and len(records) == 1
                and isinstance(records[0], Mapping)
            ):
                self._invalid()
            if source_kind == "apple_mail" and (
                not isinstance(records[0].get("body"), str)
                or records[0].get("body_content_type") != "text/plain"
            ):
                self._invalid()
            record = record_mapper(records[0])
            if self._required_string(records[0], "locator") != locator:
                self._invalid()
            return record
        self._known_keys(payload, {"changes"})
        page = self._decode_change_page(
            payload.get("changes"), record_mapper=record_mapper
        )
        if (
            len(page.changes) != 1
            or page.cursor is not None
            or page.snapshot_complete is not True
            or page.initial_snapshot_complete is not None
        ):
            self._invalid()
        change = page.changes[0]
        if change.locator != locator:
            self._invalid()
        if change.native_change_type in {"deleted", "unavailable"}:
            raise ProviderError("record_unavailable")
        self._invalid()

    def authorization_url(
        self,
        *,
        state: str,
        code_challenge: str,
        channels: tuple[Channel, ...],
    ) -> str:
        raise ProviderError("oauth_not_supported")

    async def exchange_code(
        self, code: str, code_verifier: str, channels: tuple[Channel, ...]
    ):
        raise ProviderError("oauth_not_supported")

    async def refresh_tokens(
        self, refresh_token: str, channels: tuple[Channel, ...]
    ):
        raise ProviderError("oauth_not_supported")

    async def account_identity(self, access_token: str) -> RemoteAccount:
        # access_token is a process-local orchestration marker for signature
        # compatibility only. It is neither inspected nor retained.
        return RemoteAccount(
            provider_account_id=self._device_id,
            email=None,
            display_name="Local Mac",
        )

    async def list_mail_folders(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]:
        return await self._collections("apple_mail", "email")

    async def list_calendars(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]:
        return await self._collections("macos_calendar", "calendar")

    async def list_reminder_lists(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]:
        return await self._collections("macos_reminder", "reminder")

    async def email_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        *,
        initial_sync_since: datetime | None = None,
        window: TimeWindow | None = None,
    ) -> MacOSRemoteChangePage:
        if window is None:
            raise ProviderError("invalid_time_window")
        # Cursor bytes are owned by durable backend state and passed through
        # unchanged. This provider never decodes user-supplied cursor input.
        return await self._changes(
            source_kind="apple_mail",
            collection_id=collection_id,
            cursor=cursor,
            window=window,
            record_mapper=self._email,
        )

    async def calendar_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> MacOSRemoteChangePage:
        return await self._changes(
            source_kind="macos_calendar",
            collection_id=collection_id,
            cursor=cursor,
            window=window,
            record_mapper=self._calendar,
        )

    async def reminder_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> MacOSRemoteChangePage:
        return await self._changes(
            source_kind="macos_reminder",
            collection_id=collection_id,
            cursor=cursor,
            window=window,
            record_mapper=self._reminder,
        )

    async def email_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteEmail:
        return await self._record(
            source_kind="apple_mail",
            collection_id=collection_id,
            locator=locator,
            record_mapper=self._email,
        )

    async def calendar_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteCalendarEvent:
        return await self._record(
            source_kind="macos_calendar",
            collection_id=collection_id,
            locator=locator,
            record_mapper=self._calendar,
        )

    async def reminder_record(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteReminder:
        return await self._record(
            source_kind="macos_reminder",
            collection_id=collection_id,
            locator=locator,
            record_mapper=self._reminder,
        )

    async def email_metadata(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteEmail:
        record = await self.email_record(access_token, collection_id, locator)
        return RemoteEmail(
            **{
                **record.__dict__,
                "body_content": None,
                "body_content_type": None,
                "attachments": (),
            }
        )

    async def calendar_metadata(
        self, access_token: str, collection_id: str, locator: str
    ) -> RemoteCalendarEvent:
        record = await self.calendar_record(access_token, collection_id, locator)
        return RemoteCalendarEvent(
            **{
                **record.__dict__,
                "body_content": None,
                "body_content_type": None,
            }
        )

    async def email_attachments(
        self, access_token: str, message_id: str
    ) -> tuple[RemoteAttachment, ...]:
        return ()

    async def attachment_content(
        self, access_token: str, message_id: str, attachment_id: str
    ) -> RemoteBlob:
        raise ProviderError("attachments_disabled")

    async def revoke_if_supported(
        self, refresh_token: str | None
    ) -> ProviderRevokeResult:
        return ProviderRevokeResult(supported=False, revoked=False)
