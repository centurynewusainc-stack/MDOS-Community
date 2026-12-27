"""日历数据源与日历事件模型

calendar_sources: 日历账号配置（CalDAV/OAuth 凭据、同步设置）
calendar_events: 日历事件（关联项目/人物记忆）
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    CheckConstraint,
    text,
    func,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from app.database import Base
from app.core.encrypted_type import EncryptedString


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return uuid.uuid4()


class CalendarSource(Base):
    """日历数据源

    支持 CalDAV 和 OAuth（Google/Microsoft）两种连接方式。
    """

    __tablename__ = "calendar_sources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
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

    name = Column(String(255), nullable=False)
    source_type = Column(String(30), nullable=False)  # caldav/google_oauth/microsoft_oauth

    # CalDAV
    caldav_url = Column(String(1000), nullable=True)
    caldav_credential = Column(EncryptedString(1200), nullable=True)

    # OAuth
    oauth_provider = Column(String(50), nullable=True)
    oauth_token = Column(EncryptedString(1200), nullable=True)
    oauth_refresh_token = Column(EncryptedString(1200), nullable=True)
    oauth_expires_at = Column(DateTime(timezone=True), nullable=True)

    sync_enabled = Column(Boolean, default=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)

    status = Column(String(20), default="connected")  # connected/disconnected/error
    last_error = Column(Text, nullable=True)

    continuity_account_id = Column(
        UUID(as_uuid=True), ForeignKey("continuity_accounts.id", ondelete="SET NULL"), nullable=True
    )
    provider_kind = Column(String(40), nullable=False, default="legacy_caldav", server_default="legacy_caldav")
    provider_collection_id = Column(String(500), nullable=True)
    initial_sync_since = Column(DateTime(timezone=True), nullable=True)
    sync_until = Column(DateTime(timezone=True), nullable=True)
    include_contacts = Column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    exclude_contacts = Column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    include_domains = Column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    exclude_domains = Column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    analysis_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    auto_sync = Column(Boolean, nullable=False, default=False, server_default="false")
    sync_interval_minutes = Column(Integer, nullable=False, default=60, server_default="60")
    next_sync_at = Column(DateTime(timezone=True), nullable=True)
    visibility = Column(String(20), nullable=False, default="private", server_default="private")
    allowed_user_ids = Column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_calendar_sources_org", "organization_id"),
        Index(
            "uq_calendar_sources_continuity_collection",
            "continuity_account_id",
            "provider_collection_id",
            unique=True,
            postgresql_where=text(
                "continuity_account_id IS NOT NULL AND provider_collection_id IS NOT NULL"
            ),
        ),
        CheckConstraint("sync_interval_minutes >= 15", name="ck_calendar_sources_sync_interval"),
    )


class CalendarEvent(Base):
    """日历事件

    存储从 CalDAV/OAuth 同步的日历事件。
    支持关联项目、人物记忆和会前资料。
    """

    __tablename__ = "calendar_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    calendar_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("calendar_sources.id", ondelete="CASCADE"),
        nullable=False,
    )

    external_id = Column(String(500), nullable=False)  # CalDAV ETag / Google event ID
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    provider_etag = Column(String(500), nullable=True)
    web_url = Column(String(2000), nullable=True)
    organizer = Column(JSON, nullable=True)
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    content_status = Column(String(32), nullable=False, default="available", server_default="available")
    scope_excluded_at = Column(DateTime(timezone=True), nullable=True)
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    recurrence_master_id = Column(String(500), nullable=True)
    original_start_time = Column(DateTime(timezone=True), nullable=True)
    start_time_zone = Column(String(255), nullable=True)
    end_time_zone = Column(String(255), nullable=True)
    original_start_time_zone = Column(String(255), nullable=True)
    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)

    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    all_day = Column(Boolean, default=False)

    location = Column(String(500), nullable=True)
    attendees = Column(JSON, nullable=True)  # [{name, email, status}]

    # 关联
    related_project = Column(String(255), nullable=True)
    related_persons = Column(JSON, nullable=True)

    # AI
    ai_summary = Column(Text, nullable=True)
    pre_meeting_docs = Column(JSON, nullable=True)  # 会前资料文档 ID 列表
    analysis_status = Column(
        String(32), nullable=False, default="not_requested", server_default="not_requested"
    )
    analysis_error_code = Column(String(80), nullable=True)
    analyzed_at = Column(DateTime(timezone=True), nullable=True)

    status = Column(String(20), default="confirmed")  # confirmed/cancelled/tentative

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("calendar_source_id", "external_id", name="uq_calendar_events_provider_identity"),
        Index("ix_calendar_events_source", "calendar_source_id"),
        Index("ix_calendar_events_external_id", "external_id"),
        Index("ix_calendar_events_time", "start_time", "end_time"),
        CheckConstraint(
            "content_status IN ('available', 'scope_excluded', 'cancelled', 'deleted')",
            name="ck_calendar_events_content_status",
        ),
        CheckConstraint(
            "analysis_status IN ('not_requested', 'ai_disabled', 'content_policy_blocked', 'completed', 'failed')",
            name="ck_calendar_events_analysis_status",
        ),
    )
