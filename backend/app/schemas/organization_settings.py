from pydantic import BaseModel
from uuid import UUID
from datetime import datetime



class AICapabilitySnapshot(BaseModel):
    mode: str
    executable: bool
    reason: str
    recovery_action: str | None
    checked_at: datetime


class OrganizationSettingsResponse(BaseModel):
    id: UUID
    organization_id: UUID
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    deepseek_api_key: str | None = None
    ai_mode: str = "disabled"
    local_ai_base_url: str | None = None
    local_ai_model: str | None = None
    local_ai_api_key_configured: bool = False
    openai_api_key_configured: bool = False
    anthropic_api_key_configured: bool = False
    deepseek_api_key_configured: bool = False
    ai_calls_used: int = 0
    notifications_email: bool = True
    notifications_ai: bool = True
    notifications_comments: bool = True
    notifications_tasks: bool = True
    notifications_updates: bool = False
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_password_configured: bool = False
    smtp_from: str | None = None
    smtp_tls: bool = True
    digest_enabled: bool = False
    digest_hour: int = 8
    slack_webhook: str | None = None
    feishu_webhook: str | None = None
    github_token: str | None = None
    notion_webhook: str | None = None
    slack_webhook_configured: bool = False
    feishu_webhook_configured: bool = False
    github_token_configured: bool = False
    notion_webhook_configured: bool = False
    theme_mode: str = "light"
    accent_color: str = "bg-gold"
    auto_confirm_threshold: float = 0.8
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class OrganizationSettingsUpdate(BaseModel):
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    deepseek_api_key: str | None = None
    ai_mode: str | None = None
    local_ai_base_url: str | None = None
    local_ai_model: str | None = None
    local_ai_api_key: str | None = None
    ai_calls_used: int | None = None
    notifications_email: bool | None = None
    notifications_ai: bool | None = None
    notifications_comments: bool | None = None
    notifications_tasks: bool | None = None
    notifications_updates: bool | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_tls: bool | None = None
    digest_enabled: bool | None = None
    digest_hour: int | None = None
    slack_webhook: str | None = None
    feishu_webhook: str | None = None
    github_token: str | None = None
    notion_webhook: str | None = None
    theme_mode: str | None = None
    accent_color: str | None = None
    auto_confirm_threshold: float | None = None
