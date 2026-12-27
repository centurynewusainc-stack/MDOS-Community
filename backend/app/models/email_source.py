"""邮件数据源与邮件消息模型

email_sources: 邮件账号配置（IMAP/SMTP 凭据、同步设置）
email_messages: 邮件元数据（正文进入 Document 摄取管道）
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
    func,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import relationship
from app.database import Base
from app.core.encrypted_type import EncryptedString


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return uuid.uuid4()


class EmailSource(Base):
    """邮件数据源

    存储 IMAP/SMTP 连接配置和同步状态。
    凭据加密存储（EncryptedString），API 不返回明文。
    """

    __tablename__ = "email_sources"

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
    email_address = Column(String(255), nullable=False)

    # IMAP
    imap_host = Column(String(255), nullable=True)
    imap_port = Column(Integer, default=993)
    imap_ssl = Column(Boolean, default=True)
    imap_credential = Column(EncryptedString(1200), nullable=True)

    # SMTP
    smtp_host = Column(String(255), nullable=True)
    smtp_port = Column(Integer, default=587)
    smtp_ssl = Column(Boolean, default=True)
    smtp_credential = Column(EncryptedString(1200), nullable=True)

    # 同步配置
    sync_folders = Column(JSON, default=["INBOX"])
    sync_enabled = Column(Boolean, default=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    sync_cursor = Column(String(500), nullable=True)  # IMAP UIDVALIDITY + last UID

    # Stage E keeps the legacy IMAP rows and adds an OAuth-compatible source shape.
    continuity_account_id = Column(
        UUID(as_uuid=True), ForeignKey("continuity_accounts.id", ondelete="SET NULL"), nullable=True
    )
    provider_kind = Column(String(40), nullable=False, default="legacy_imap", server_default="legacy_imap")
    provider_collection_id = Column(String(500), nullable=True)
    initial_sync_since = Column(DateTime(timezone=True), nullable=True)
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

    status = Column(String(20), default="connected")  # connected/disconnected/error
    last_error = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_email_sources_org", "organization_id"),
        Index(
            "uq_email_sources_continuity_collection",
            "continuity_account_id",
            "provider_collection_id",
            unique=True,
            postgresql_where=text(
                "continuity_account_id IS NOT NULL AND provider_collection_id IS NOT NULL"
            ),
        ),
        CheckConstraint("sync_interval_minutes >= 15", name="ck_email_sources_sync_interval"),
    )


class EmailMessage(Base):
    """邮件消息

    存储邮件元数据。正文解析后创建 Document 进入摄取管道。
    """

    __tablename__ = "email_messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    email_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("email_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey("documents.id"),
        nullable=True,
    )

    message_id = Column(String(500), nullable=False)  # RFC 2822 Message-ID
    provider_message_id = Column(String(500), nullable=False)
    internet_message_id = Column(String(500), nullable=True)
    conversation_id = Column(String(500), nullable=True)
    change_key = Column(String(500), nullable=True)
    provider_etag = Column(String(500), nullable=True)
    web_url = Column(String(2000), nullable=True)
    direction = Column(String(20), nullable=True)
    actionable_signal = Column(String(20), nullable=False, default="uncertain", server_default="uncertain")
    body_hash = Column(String(64), nullable=True)
    content_status = Column(String(32), nullable=False, default="content_unavailable", server_default="content_unavailable")
    scope_excluded_at = Column(DateTime(timezone=True), nullable=True)
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    subject = Column(String(1000), nullable=True)
    from_address = Column(String(500), nullable=True)
    to_addresses = Column(JSON, nullable=True)
    cc_addresses = Column(JSON, nullable=True)

    sent_at = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=True)

    # 线程
    thread_id = Column(String(500), nullable=True)  # In-Reply-To / References
    in_reply_to = Column(String(500), nullable=True)

    # AI 分类
    ai_category = Column(String(30), nullable=True)  # urgent/normal/newsletter/spam
    ai_summary = Column(Text, nullable=True)
    analysis_status = Column(
        String(32), nullable=False, default="not_requested", server_default="not_requested"
    )
    analysis_error_code = Column(String(80), nullable=True)
    analyzed_at = Column(DateTime(timezone=True), nullable=True)

    # 关联
    related_persons = Column(JSON, nullable=True)
    related_project = Column(String(255), nullable=True)

    has_attachments = Column(Boolean, default=False)
    attachment_count = Column(Integer, default=0)

    folder = Column(String(100), default="INBOX")
    status = Column(String(20), default="synced")  # synced/processed/error

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("email_source_id", "provider_message_id", name="uq_email_messages_provider_identity"),
        Index("ix_email_messages_source", "email_source_id"),
        Index("ix_email_messages_message_id", "message_id"),
        Index("ix_email_messages_thread", "thread_id"),
        Index("ix_email_messages_folder", "folder"),
        CheckConstraint(
            "actionable_signal IN ('request', 'commitment', 'none', 'uncertain')",
            name="ck_email_messages_actionable_signal",
        ),
        CheckConstraint(
            "content_status IN ('available', 'content_unavailable', 'scope_excluded', 'deleted')",
            name="ck_email_messages_content_status",
        ),
        CheckConstraint(
            "analysis_status IN ('not_requested', 'ai_disabled', 'content_policy_blocked', 'completed', 'failed')",
            name="ck_email_messages_analysis_status",
        ),
    )
