from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from app.connectors.base import OAuthTokens


Channel = Literal["email", "calendar", "reminder"]
ChangeType = Literal["created", "updated", "deleted"]


class ProviderError(RuntimeError):
    """A provider failure safe to surface beyond the provider boundary."""

    def __init__(self, code: str, *, retry_after: float | None = None):
        self.code = code
        self.retry_after = retry_after
        super().__init__(code)


@dataclass(frozen=True)
class RemoteAccount:
    provider_account_id: str
    email: str | None
    display_name: str | None


@dataclass(frozen=True)
class RemoteCollection:
    id: str
    name: str
    channel: Channel
    web_url: str | None


@dataclass(frozen=True)
class RemoteParticipant:
    email: str | None
    name: str | None
    response_status: str | None = None


@dataclass(frozen=True)
class RemoteAttachment:
    id: str
    name: str | None
    content_type: str | None
    size_bytes: int | None
    is_inline: bool
    content_id: str | None


@dataclass(frozen=True)
class RemoteEmail:
    id: str
    conversation_id: str | None
    internet_message_id: str | None
    subject: str | None
    body_content: str | None
    body_content_type: str | None
    sender: RemoteParticipant | None
    from_recipient: RemoteParticipant | None
    to_recipients: tuple[RemoteParticipant, ...]
    cc_recipients: tuple[RemoteParticipant, ...]
    received_at: str | None
    sent_at: str | None
    last_modified_at: str | None
    web_url: str | None
    change_version: str | None
    attachments: tuple[RemoteAttachment, ...]
    in_reply_to: str | None = None
    references: tuple[str, ...] = ()
    mail_account_identifier: str | None = None
    mailbox_path: tuple[str, ...] = ()
    mail_local_message_identifier: int | None = None
    mail_original_content_type: str | None = None


@dataclass(frozen=True)
class RemoteDateTime:
    value: str | None
    time_zone: str | None


@dataclass(frozen=True)
class RemoteCalendarEvent:
    id: str
    subject: str | None
    body_content: str | None
    body_content_type: str | None
    start: RemoteDateTime
    end: RemoteDateTime
    location: str | None
    organizer: RemoteParticipant | None
    attendees: tuple[RemoteParticipant, ...]
    is_all_day: bool
    is_cancelled: bool
    series_master_id: str | None
    original_start: RemoteDateTime | None
    last_modified_at: str | None
    web_url: str | None
    change_version: str | None
    calendar_item_identifier: str | None = None
    calendar_item_external_identifier: str | None = None
    recurrence_rules: tuple[str, ...] = ()
    status: str | None = None


@dataclass(frozen=True)
class RemoteReminderDueDateComponents:
    calendar_identifier: str | None = None
    time_zone_identifier: str | None = None
    era: int | None = None
    year: int | None = None
    month: int | None = None
    day: int | None = None
    hour: int | None = None
    minute: int | None = None
    second: int | None = None
    nanosecond: int | None = None
    weekday: int | None = None
    weekday_ordinal: int | None = None
    quarter: int | None = None
    week_of_month: int | None = None
    week_of_year: int | None = None
    year_for_week_of_year: int | None = None
    is_leap_month: bool | None = None


@dataclass(frozen=True)
class RemoteReminder:
    id: str
    title: str | None
    notes: str | None
    created_at: str | None
    due_at: str | None
    completed_at: str | None
    priority: int | None
    is_completed: bool
    last_modified_at: str | None
    web_url: str | None
    change_version: str | None
    calendar_item_identifier: str | None = None
    reminder_list_identifier: str | None = None
    due_date_components: RemoteReminderDueDateComponents | None = None


@dataclass(frozen=True)
class RemoteChange:
    record: RemoteEmail | RemoteCalendarEvent | RemoteReminder | None
    change_type: ChangeType
    locator: str
    change_version: str | None


@dataclass(frozen=True)
class RemoteChangeSet:
    changes: tuple[RemoteChange, ...]
    cursor: str


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start >= self.end:
            raise ValueError("invalid_time_window")


@dataclass(frozen=True)
class RemoteBlob:
    content: bytes
    content_type: str | None


@dataclass(frozen=True)
class ProviderRevokeResult:
    supported: bool
    revoked: bool


class ContinuityProvider(Protocol):
    provider: str

    def authorization_url(
        self,
        *,
        state: str,
        code_challenge: str,
        channels: tuple[Channel, ...],
    ) -> str: ...

    async def exchange_code(
        self,
        code: str,
        code_verifier: str,
        channels: tuple[Channel, ...],
    ) -> OAuthTokens: ...

    async def refresh_tokens(
        self,
        refresh_token: str,
        channels: tuple[Channel, ...],
    ) -> OAuthTokens: ...

    async def account_identity(self, access_token: str) -> RemoteAccount: ...

    async def list_mail_folders(self, access_token: str) -> tuple[RemoteCollection, ...]: ...

    async def list_calendars(self, access_token: str) -> tuple[RemoteCollection, ...]: ...

    async def email_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
    ) -> RemoteChangeSet: ...

    async def calendar_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> RemoteChangeSet: ...

    async def email_record(self, access_token: str, collection_id: str, locator: str) -> RemoteEmail: ...

    async def email_attachments(
        self, access_token: str, message_id: str
    ) -> tuple[RemoteAttachment, ...]: ...

    async def calendar_record(self, access_token: str, collection_id: str, locator: str) -> RemoteCalendarEvent: ...

    async def email_metadata(self, access_token: str, collection_id: str, locator: str) -> RemoteEmail: ...

    async def calendar_metadata(self, access_token: str, collection_id: str, locator: str) -> RemoteCalendarEvent: ...

    async def attachment_content(
        self,
        access_token: str,
        message_id: str,
        attachment_id: str,
    ) -> RemoteBlob: ...

    async def revoke_if_supported(self, refresh_token: str | None) -> ProviderRevokeResult: ...


class ReminderContinuityProvider(Protocol):
    """Read-only reminder operations kept separate from Microsoft Graph v1."""

    async def list_reminder_lists(
        self, access_token: str
    ) -> tuple[RemoteCollection, ...]: ...

    async def reminder_changes(
        self,
        access_token: str,
        collection_id: str,
        cursor: str | None,
        window: TimeWindow,
    ) -> RemoteChangeSet: ...

    async def reminder_record(
        self,
        access_token: str,
        collection_id: str,
        locator: str,
    ) -> RemoteReminder: ...
