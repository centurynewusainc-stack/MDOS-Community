"""Read-only reminder source and item persistence for local continuity."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.database import Base


class ReminderSource(Base):
    """A user-selected reminder list owned by one continuity account."""

    __tablename__ = "reminder_sources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )
    continuity_account_id = Column(
        UUID(as_uuid=True),
        nullable=False,
    )

    name = Column(String(255), nullable=False)
    provider_kind = Column(
        String(40),
        nullable=False,
        default="macos_eventkit",
        server_default="macos_eventkit",
    )
    provider_collection_id = Column(String(500), nullable=False)
    source_read_only = Column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    sync_enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    initial_sync_since = Column(DateTime(timezone=True), nullable=True)
    sync_until = Column(DateTime(timezone=True), nullable=True)
    analysis_enabled = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    auto_sync = Column(Boolean, nullable=False, default=False, server_default="false")
    sync_interval_minutes = Column(
        Integer, nullable=False, default=60, server_default="60"
    )
    next_sync_at = Column(DateTime(timezone=True), nullable=True)
    visibility = Column(
        String(20), nullable=False, default="private", server_default="private"
    )
    allowed_user_ids = Column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::json"),
    )

    status = Column(
        String(20), nullable=False, default="connected", server_default="connected"
    )
    last_error = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    items = relationship(
        "ReminderItem",
        back_populates="source",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint(
            "continuity_account_id",
            "provider_collection_id",
            name="uq_reminder_sources_continuity_collection",
        ),
        ForeignKeyConstraint(
            ["continuity_account_id", "organization_id", "created_by"],
            [
                "continuity_accounts.id",
                "continuity_accounts.organization_id",
                "continuity_accounts.created_by",
            ],
            name="fk_reminder_sources_account_owner",
            ondelete="CASCADE",
        ),
        Index("ix_reminder_sources_org", "organization_id"),
        Index("ix_reminder_sources_created_by", "created_by"),
        CheckConstraint(
            "sync_interval_minutes >= 15",
            name="ck_reminder_sources_sync_interval",
        ),
        CheckConstraint(
            "source_read_only IS TRUE",
            name="ck_reminder_sources_read_only",
        ),
    )


class ReminderItem(Base):
    """A provider reminder fact; it never owns an internal action state."""

    __tablename__ = "reminder_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reminder_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("reminder_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    provider_item_id = Column(String(500), nullable=False)
    provider_version = Column(String(500), nullable=True)
    provider_locator = Column(String(1000), nullable=False)
    title = Column(String(1000), nullable=True)
    notes = Column(Text, nullable=True)
    provider_created_at = Column(DateTime(timezone=True), nullable=True)
    due_at = Column(DateTime(timezone=True), nullable=True)
    due_date_components = Column(JSONB, nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    priority = Column(Integer, nullable=True)
    is_completed = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    source_read_only = Column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    content_status = Column(
        String(32), nullable=False, default="available", server_default="available"
    )
    scope_excluded_at = Column(DateTime(timezone=True), nullable=True)
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    content_hash = Column(String(64), nullable=True)
    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    generation = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    source = relationship("ReminderSource", back_populates="items")
    document = relationship("Document", lazy="select")

    __table_args__ = (
        UniqueConstraint(
            "reminder_source_id",
            "provider_item_id",
            name="uq_reminder_items_provider_identity",
        ),
        Index("ix_reminder_items_provider_item", "provider_item_id"),
        Index("ix_reminder_items_due", "due_at"),
        Index("ix_reminder_items_document", "document_id"),
        Index("ix_reminder_items_content_hash", "content_hash"),
        CheckConstraint(
            "content_status IN ('available', 'scope_excluded', 'completed', 'deleted', 'unavailable')",
            name="ck_reminder_items_content_status",
        ),
        CheckConstraint("generation >= 0", name="ck_reminder_items_generation"),
        CheckConstraint(
            "source_read_only IS TRUE",
            name="ck_reminder_items_read_only",
        ),
    )
