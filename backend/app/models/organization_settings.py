import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, DateTime, ForeignKey, Boolean, Integer, Float
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import Base
from app.core.encrypted_type import EncryptedString


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return uuid.uuid4()


class OrganizationSettings(Base):
    __tablename__ = "organization_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True)

    openai_api_key = Column(EncryptedString(1200), nullable=True)
    anthropic_api_key = Column(EncryptedString(1200), nullable=True)
    deepseek_api_key = Column(EncryptedString(1200), nullable=True)
    ai_mode = Column(String(20), nullable=False, default="disabled", server_default="disabled")
    local_ai_base_url = Column(String(500), nullable=True)
    local_ai_model = Column(String(255), nullable=True)
    local_ai_api_key = Column(EncryptedString(1200), nullable=True)
    ai_calls_used = Column(Integer, default=0)

    notifications_email = Column(Boolean, default=True)
    notifications_ai = Column(Boolean, default=True)
    notifications_comments = Column(Boolean, default=True)
    notifications_tasks = Column(Boolean, default=True)
    notifications_updates = Column(Boolean, default=False)

    smtp_host = Column(String(255), nullable=True)
    smtp_port = Column(Integer, default=587)
    smtp_user = Column(String(255), nullable=True)
    smtp_password = Column(EncryptedString(1200), nullable=True)
    smtp_from = Column(String(255), nullable=True)
    smtp_tls = Column(Boolean, default=True)
    digest_enabled = Column(Boolean, default=False)
    digest_hour = Column(Integer, default=8)

    slack_webhook = Column(EncryptedString(2000), nullable=True)
    feishu_webhook = Column(EncryptedString(2000), nullable=True)
    github_token = Column(EncryptedString(1200), nullable=True)
    notion_webhook = Column(EncryptedString(2000), nullable=True)

    theme_mode = Column(String(20), default="light")
    accent_color = Column(String(50), default="bg-gold")

    # 连续记忆：高置信度自动确认阈值（0.0 - 1.0），默认 0.8
    auto_confirm_threshold = Column(
        Float, nullable=False, default=0.8, server_default="0.8"
    )

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    organization = relationship("Organization", backref="settings")
