"""聊天与会议模型

chat_sources: 聊天平台数据源配置（Slack/Teams/Webhook）
chat_messages: 聊天消息（AI 分类 + 记忆提取）
meeting_notes: 会议纪要（AI 提取行动项/决策/承诺）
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
    func,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from app.database import Base
from app.core.encrypted_type import EncryptedString


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return uuid.uuid4()


class ChatSource(Base):
    """聊天数据源

    支持 Slack、Teams、自定义 Webhook 等平台。
    """

    __tablename__ = "chat_sources"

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
    platform = Column(String(30), nullable=False)  # slack/teams/webhook/import
    webhook_url = Column(EncryptedString(1200), nullable=True)
    api_token = Column(EncryptedString(1200), nullable=True)

    sync_enabled = Column(Boolean, default=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)

    status = Column(String(20), default="connected")  # connected/disconnected/error

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_chat_sources_org", "organization_id"),
    )


class ChatMessage(Base):
    """聊天消息

    存储从各平台同步的聊天消息。
    AI 自动分类为 discussion/proposal/promise/decision/action。
    """

    __tablename__ = "chat_messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    chat_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("chat_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey("documents.id"),
        nullable=True,
    )

    external_id = Column(String(500), nullable=True)
    channel = Column(String(255), nullable=True)
    thread_id = Column(String(500), nullable=True)

    sender_name = Column(String(255), nullable=True)
    sender_email = Column(String(255), nullable=True)
    content = Column(Text, nullable=False)

    sent_at = Column(DateTime(timezone=True), nullable=False)

    # AI 分类
    ai_category = Column(String(30), nullable=True)  # discussion/proposal/promise/decision/action
    ai_summary = Column(Text, nullable=True)

    # 关联
    related_persons = Column(JSON, nullable=True)
    related_project = Column(String(255), nullable=True)

    status = Column(String(20), default="synced")  # synced/processed/error

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_chat_messages_source", "chat_source_id"),
        Index("ix_chat_messages_external_id", "external_id"),
        Index("ix_chat_messages_thread", "thread_id"),
        Index("ix_chat_messages_sent_at", "sent_at"),
    )


class MeetingNote(Base):
    """会议纪要

    支持手动创建或从日历事件关联。
    AI 提取行动项、决策、承诺，批量创建候选记忆。
    """

    __tablename__ = "meeting_notes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    calendar_event_id = Column(
        UUID(as_uuid=True),
        ForeignKey("calendar_events.id"),
        nullable=True,
    )
    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey("documents.id"),
        nullable=True,
    )

    title = Column(String(500), nullable=False)
    meeting_date = Column(DateTime(timezone=True), nullable=False)
    duration_minutes = Column(Integer, nullable=True)

    attendees = Column(JSON, nullable=True)  # [{name, email, role}]
    agenda = Column(JSON, nullable=True)  # 议题列表

    # AI 提取
    ai_summary = Column(Text, nullable=True)
    ai_action_items = Column(JSON, nullable=True)  # 行动项列表
    ai_decisions = Column(JSON, nullable=True)  # 决策列表
    ai_promises = Column(JSON, nullable=True)  # 承诺列表

    status = Column(String(20), default="draft")  # draft/final

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_meeting_notes_org", "organization_id"),
        Index("ix_meeting_notes_date", "meeting_date"),
    )
