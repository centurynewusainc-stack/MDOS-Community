"""Closed API contracts for Stage E continuity account management."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


OAuthChannel = Literal["email", "calendar"]
Channel = Literal["email", "calendar", "reminder"]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthorizationStart(ClosedModel):
    authorization_url: str
    expires_in: int
    state_id: UUID


class ContinuityAuthorizeRequest(ClosedModel):
    channels: tuple[OAuthChannel, ...] = Field(min_length=1, max_length=2)


class ContinuityProviderResponse(ClosedModel):
    provider: Literal["microsoft_graph"] = "microsoft_graph"
    channels: tuple[OAuthChannel, ...] = ("email", "calendar")
    authorization_code_pkce: bool = True
    availability: Literal["available", "needs_configuration", "unavailable"]
    configured: bool


class ContinuityAccountResponse(ClosedModel):
    id: UUID
    provider: str
    primary_email: str | None
    display_name: str | None
    channels: tuple[Channel, ...]
    status: str
    connected_at: datetime | None
    disconnect_policy: Literal["keep_imported", "delete_imported"] | None = None
    disconnect_cleanup_status: Literal["pending", "running", "completed", "failed"] | None = None
    disconnect_cleanup_started_at: datetime | None = None
    disconnect_cleanup_completed_at: datetime | None = None
    disconnect_cleanup_error_code: str | None = None
    disconnect_cleanup_retryable: bool = False
    provider_revoke_status: Literal[
        "pending", "completed", "unsupported", "failed", "needs_user_action"
    ] | None = None
    provider_revoke_attempted_at: datetime | None = None
    provider_revoke_completed_at: datetime | None = None
    provider_revoke_error_code: str | None = None
    provider_authorization_management_url: str | None = None


class ContinuityCollectionResponse(ClosedModel):
    account_id: UUID
    id: str
    name: str
    channel: Channel
    web_url: str | None
    local_source_id: UUID | None = None


class ContinuityEvidenceMetadata(ClosedModel):
    """Provider-neutral identity carried by every read-only source document."""

    source_kind: Literal["document", "email", "calendar", "reminder"]
    source_id: str
    source_item_id: str
    source_thread_id: str | None = None
    occurred_at: str | None = None
    source_location: str | None = None
    read_only: bool = True
    content_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class ContinuityLinkCandidateResponse(ClosedModel):
    source_kind: Literal["document", "email", "calendar", "reminder"]
    source_record_id: UUID
    document_id: UUID
    label: str
    occurred_at: datetime | None
    current_status: Literal["available"] = "available"


class ContinuityLinkCandidatePageResponse(ClosedModel):
    items: tuple[ContinuityLinkCandidateResponse, ...]
    next_cursor: str | None


class ContinuityScopeUpdate(ClosedModel):
    expected_scope_version: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    email_collection_ids: tuple[str, ...] = ()
    calendar_collection_ids: tuple[str, ...] = ()
    reminder_collection_ids: tuple[str, ...] = ()
    initial_sync_since: datetime
    sync_until: datetime | None = None
    include_contacts: tuple[str, ...] = ()
    exclude_contacts: tuple[str, ...] = ()
    include_domains: tuple[str, ...] = ()
    exclude_domains: tuple[str, ...] = ()
    analysis_enabled: bool = False
    auto_sync: bool = False
    sync_interval_minutes: int = Field(default=60, ge=15, le=1440)
    confirm_rebuild: bool = False

    @model_validator(mode="after")
    def validate_time_window(self):
        if self.sync_until is not None:
            initial_is_aware = (
                self.initial_sync_since.tzinfo is not None
                and self.initial_sync_since.utcoffset() is not None
            )
            until_is_aware = (
                self.sync_until.tzinfo is not None
                and self.sync_until.utcoffset() is not None
            )
            # Provider-aware service validation owns mixed-awareness handling.
            # Keep the legacy Microsoft contract accepting naive pairs.
            if (
                initial_is_aware == until_is_aware
                and self.initial_sync_since >= self.sync_until
            ):
                raise ValueError("invalid_sync_window")
        if len(set(self.email_collection_ids)) != len(self.email_collection_ids):
            raise ValueError("duplicate_email_collection")
        if len(set(self.calendar_collection_ids)) != len(self.calendar_collection_ids):
            raise ValueError("duplicate_calendar_collection")
        if len(set(self.reminder_collection_ids)) != len(self.reminder_collection_ids):
            raise ValueError("duplicate_reminder_collection")
        return self


class ContinuityScopeResult(ClosedModel):
    reauthorization_required: bool = False
    requested_channels: tuple[Channel, ...] = ()
    checkpoint_reset_required: bool = False
    affected_checkpoint_ids: tuple[UUID, ...] = ()
    remote_grant_unchanged: bool = True
    scope_version: str


class ContinuityScopeResponse(ClosedModel):
    email_collection_ids: tuple[str, ...] = ()
    calendar_collection_ids: tuple[str, ...] = ()
    reminder_collection_ids: tuple[str, ...] = ()
    initial_sync_since: datetime | None = None
    sync_until: datetime | None = None
    include_contacts: tuple[str, ...] = ()
    exclude_contacts: tuple[str, ...] = ()
    include_domains: tuple[str, ...] = ()
    exclude_domains: tuple[str, ...] = ()
    analysis_enabled: bool = False
    auto_sync: bool = False
    sync_interval_minutes: int = Field(default=60, ge=15, le=1440)
    scope_version: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )


class ContinuitySyncJobResponse(ClosedModel):
    id: UUID
    status: Literal["queued", "running", "succeeded", "partial", "failed", "cancelled"]
    source_kind: Channel
    discovered_count: int = 0
    created_count: int = 0
    updated_count: int = 0
    deleted_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    retry_count: int = 0
    error_code: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class MemoryPipelineStatus(ClosedModel):
    source_count: int = Field(ge=0)
    parse_pending_count: int = Field(ge=0)
    index_pending_count: int = Field(ge=0)
    analysis_pending_count: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    confirmed_count: int = Field(ge=0)
    parse_failed_count: int = Field(ge=0)
    index_failed_count: int = Field(ge=0)
    analysis_failed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    blocking_reason: str | None
    recovery_action: str | None
    ai_reason: str
    checked_at: datetime
    last_activity_at: datetime | None = None


class ContinuityDisconnectPreviewResponse(ClosedModel):
    source_documents: int = Field(ge=0)
    candidate_memories: int = Field(ge=0)
    confirmed_memories: int = Field(ge=0)
    actions: int = Field(ge=0)
    decisions: int = Field(ge=0)
    continuity_items: int = Field(ge=0)
    active_jobs: int = Field(ge=0)
    retention_policies: tuple[Literal["keep_imported", "delete_imported"], ...] = (
        "keep_imported",
        "delete_imported",
    )


class ContinuityDisconnectRequest(ClosedModel):
    policy: Literal["keep_imported", "delete_imported"]


class ContinuityDisconnectResponse(ClosedModel):
    status: Literal["disconnected"]
    policy: Literal["keep_imported", "delete_imported"]
    cleanup_status: Literal["pending", "running", "completed", "failed"]
    cleanup_error_code: str | None
    provider_revoke_status: Literal[
        "pending", "completed", "unsupported", "failed", "needs_user_action"
    ]
    provider_revoke_error_code: str | None
    provider_authorization_management_url: str | None = None
