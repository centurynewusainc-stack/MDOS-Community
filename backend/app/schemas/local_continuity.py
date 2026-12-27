"""Closed contracts for the credential-free local macOS continuity API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


LocalSourceKind = Literal["apple_mail", "macos_calendar", "macos_reminder"]
LocalChannel = Literal["email", "calendar", "reminder"]
PermissionState = Literal["not_determined", "denied", "authorized"]
LocalPermissionAction = Literal["open_mail_and_retry"]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LocalContinuityConnectRequest(ClosedModel):
    pass


class LocalPermissionStatus(ClosedModel):
    source_kind: LocalSourceKind
    channel: LocalChannel
    permission: PermissionState
    available: bool


class LocalContinuityStatusResponse(ClosedModel):
    bridge_available: bool
    sources: tuple[LocalPermissionStatus, ...]
    error_code: Literal["bridge_unavailable"] | None = None


class LocalPermissionRequestResponse(ClosedModel):
    source_kind: LocalSourceKind
    channel: LocalChannel
    request_supported: bool
    prompt_attempted: bool
    permission: PermissionState | None
    available: bool
    action_required: LocalPermissionAction | None = None
    error_code: Literal["bridge_unavailable", "mail_not_running"] | None = None


class LocalContinuityAccountResponse(ClosedModel):
    id: UUID
    provider: Literal["macos_local"] = "macos_local"
    device_id: str
    display_name: str | None
    channels: tuple[LocalChannel, ...]
    status: str
    connected_at: datetime | None


class LocalContinuityPreviewRequest(ClosedModel):
    account_id: UUID
    initial_sync_since: datetime | None = None


class LocalCollectionPreview(ClosedModel):
    id: str
    name: str
    channel: LocalChannel
    estimated_count: int | None = None


class LocalContinuityPreviewResponse(ClosedModel):
    account_id: UUID
    initial_sync_since: datetime
    collections: tuple[LocalCollectionPreview, ...]


class LocalChannelToggleRequest(ClosedModel):
    sync_enabled: bool


class LocalChannelJobStatus(ClosedModel):
    id: UUID
    status: Literal[
        "queued", "running", "succeeded", "partial", "failed", "cancelled"
    ]
    failed_count: int
    created_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None


class LocalChannelStatus(ClosedModel):
    source_kind: LocalSourceKind
    channel: LocalChannel
    source_ids: tuple[UUID, ...]
    sync_enabled: bool | None
    last_sync_at: datetime | None
    record_count: int | None
    latest_job: LocalChannelJobStatus | None


class LocalChannelRescanResponse(LocalChannelStatus):
    job_ids: tuple[UUID, ...]


class LocalChannelAccountStatusResponse(ClosedModel):
    account_id: UUID
    provider: Literal["macos_local"] = "macos_local"
    status: str
    cleanup_status: Literal["pending", "running", "completed", "failed"] | None
    cleanup_error_code: str | None
    cleanup_retryable: bool
    channels: tuple[LocalChannelStatus, ...]
