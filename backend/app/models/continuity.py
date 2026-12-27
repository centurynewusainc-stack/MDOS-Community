"""Persistence for the Stage E read-only email, calendar, and reminder flow."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_type import EncryptedString
from app.database import Base


ACCOUNT_STATUSES = ("pending", "connected", "error", "disconnected")
JOB_STATUSES = ("queued", "running", "succeeded", "partial", "failed", "cancelled")
JOB_ITEM_STATUSES = ("pending", "processing", "succeeded", "retry", "failed", "skipped")
THREAD_STATUSES = ("candidate", "confirmed", "archived")
AWAITING_PARTIES = ("self", "other", "none", "uncertain")


class ContinuityAccount(Base):
    __tablename__ = "continuity_accounts"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "provider",
            "external_account_id",
            "created_by",
            name="uq_continuity_accounts_owner_provider_account",
        ),
        UniqueConstraint(
            "id",
            "organization_id",
            "created_by",
            name="uq_continuity_accounts_owner_identity",
        ),
        CheckConstraint(
            "status IN ('pending', 'connected', 'error', 'disconnected')",
            name="ck_continuity_accounts_status",
        ),
        CheckConstraint(
            "disconnect_policy IS NULL OR disconnect_policy IN ('keep_imported', 'delete_imported')",
            name="ck_continuity_accounts_disconnect_policy",
        ),
        CheckConstraint(
            "(disconnect_policy IS NULL) = (disconnect_requested_by IS NULL)",
            name="ck_continuity_accounts_disconnect_requester_pair",
        ),
        CheckConstraint(
            "disconnect_cleanup_status IS NULL OR disconnect_cleanup_status IN "
            "('pending', 'running', 'completed', 'failed')",
            name="ck_continuity_accounts_disconnect_cleanup_status",
        ),
        CheckConstraint(
            "provider_revoke_status IS NULL OR provider_revoke_status IN "
            "('pending', 'completed', 'unsupported', 'failed', 'needs_user_action')",
            name="ck_continuity_accounts_provider_revoke_status",
        ),
        CheckConstraint(
            "disconnect_cleanup_fence >= 0",
            name="ck_continuity_accounts_disconnect_cleanup_fence",
        ),
        CheckConstraint(
            "(disconnect_cleanup_lease_owner IS NULL) = "
            "(disconnect_cleanup_lease_expires_at IS NULL)",
            name="ck_continuity_accounts_disconnect_cleanup_lease_pair",
        ),
        CheckConstraint(
            "disconnect_cleanup_lease_owner IS NULL OR disconnect_cleanup_status = 'running'",
            name="ck_continuity_accounts_disconnect_cleanup_lease_running",
        ),
        Index(
            "ix_continuity_accounts_disconnect_cleanup_claim",
            "disconnect_cleanup_status",
            "disconnect_cleanup_lease_expires_at",
            "id",
            postgresql_where=text(
                "status = 'disconnected' AND disconnect_policy = 'delete_imported' "
                "AND disconnect_cleanup_status IN ('pending', 'running', 'failed')"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(500), nullable=False)
    primary_email: Mapped[str | None] = mapped_column(String(500), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    channels: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    granted_scopes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    credential: Mapped[str | None] = mapped_column(EncryptedString(16000), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", server_default="pending")
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnect_policy: Mapped[str | None] = mapped_column(String(20), nullable=True)
    disconnect_requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    disconnect_cleanup_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    disconnect_cleanup_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    disconnect_cleanup_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    disconnect_cleanup_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    disconnect_cleanup_lease_owner: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    disconnect_cleanup_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    disconnect_cleanup_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    disconnect_cleanup_fence: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    provider_revoke_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    provider_revoke_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_revoke_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_revoke_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ContinuityOAuthState(Base):
    __tablename__ = "continuity_oauth_states"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    state: Mapped[str] = mapped_column(EncryptedString(1000), nullable=False)
    code_verifier: Mapped[str] = mapped_column(EncryptedString(1000), nullable=False)
    requested_channels: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    requested_scopes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ContinuitySyncCheckpoint(Base):
    __tablename__ = "continuity_sync_checkpoints"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "source_kind", "collection_id", name="uq_continuity_checkpoints_collection"
        ),
        CheckConstraint(
            "source_kind IN ('email', 'calendar', 'reminder')",
            name="ck_continuity_checkpoints_source_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("continuity_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    collection_id: Mapped[str] = mapped_column(String(500), nullable=False)
    cursor: Mapped[str | None] = mapped_column(EncryptedString(16000), nullable=True)
    cursor_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ContinuitySyncJob(Base):
    __tablename__ = "continuity_sync_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')",
            name="ck_continuity_sync_jobs_status",
        ),
        CheckConstraint(
            "source_kind IN ('email', 'calendar', 'reminder')",
            name="ck_continuity_sync_jobs_source_kind",
        ),
        Index(
            "uq_continuity_sync_jobs_active_checkpoint",
            "checkpoint_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'partial')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("continuity_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    checkpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("continuity_sync_checkpoints.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", server_default="queued")
    discovered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    deleted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    lease_fence: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ContinuitySyncJobItem(Base):
    __tablename__ = "continuity_sync_job_items"
    __table_args__ = (
        UniqueConstraint("job_id", "provider_locator", name="uq_continuity_sync_job_items_locator"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'retry', 'failed', 'skipped')",
            name="ck_continuity_sync_job_items_status",
        ),
        CheckConstraint(
            "change_type IN ('created', 'updated', 'deleted')",
            name="ck_continuity_sync_job_items_change_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("continuity_sync_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider_locator: Mapped[str] = mapped_column(String(1000), nullable=False)
    change_version: Mapped[str | None] = mapped_column(String(500), nullable=True)
    change_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", server_default="pending")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EmailAttachment(Base):
    __tablename__ = "email_attachments"
    __table_args__ = (
        UniqueConstraint("email_message_id", "provider_attachment_id", name="uq_email_attachments_provider"),
        CheckConstraint(
            "status IN ('pending', 'completed', 'unsupported', 'oversized', 'encrypted', 'parse_failed', 'removed')",
            name="ck_email_attachments_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email_message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider_attachment_id: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_inline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", server_default="pending")
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EmailThreadState(Base):
    __tablename__ = "email_thread_states"
    __table_args__ = (
        UniqueConstraint("email_source_id", "conversation_id", name="uq_email_thread_states_conversation"),
        CheckConstraint(
            "awaiting_party IN ('self', 'other', 'none', 'uncertain')",
            name="ck_email_thread_states_awaiting_party",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("email_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str] = mapped_column(String(500), nullable=False)
    latest_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("email_messages.id", ondelete="SET NULL"), nullable=True
    )
    latest_evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    awaiting_party: Mapped[str] = mapped_column(String(20), nullable=False, default="uncertain", server_default="uncertain")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ContinuityThread(Base):
    __tablename__ = "continuity_threads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('candidate', 'confirmed', 'archived')",
            name="ck_continuity_threads_status",
        ),
        Index(
            "uq_continuity_threads_candidate_identity",
            "organization_id",
            "canonical_key",
            unique=True,
            postgresql_where=text("canonical_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    canonical_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="candidate", server_default="candidate")
    visibility: Mapped[str] = mapped_column(String(20), nullable=False, default="private", server_default="private")
    allowed_user_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ContinuityThreadItem(Base):
    __tablename__ = "continuity_thread_items"
    __table_args__ = (
        UniqueConstraint(
            "thread_id", "source_kind", "source_record_id", name="uq_continuity_thread_items_source"
        ),
        CheckConstraint(
            "source_kind IN ('document', 'email', 'calendar', 'reminder', 'memory', 'action', 'decision')",
            name="ck_continuity_thread_items_source_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("continuity_threads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_record_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    document_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    document_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    index_generation: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
