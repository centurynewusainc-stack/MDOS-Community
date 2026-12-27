from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from types import SimpleNamespace
from app.database import get_db
from app.models.organization import Organization, OrganizationMember
from app.models.organization_settings import OrganizationSettings
from app.models.user import User
from app.schemas.organization_settings import (
    AICapabilitySnapshot,
    OrganizationSettingsResponse,
    OrganizationSettingsUpdate,
)
from app.core.deps import get_current_user, get_current_membership, require_admin
from app.core.secret_store import masked_secret
from app.services.ai_policy import (
    CloudSubscriptionRequired,
    InvalidAIExecutionPolicy,
    require_mdos_cloud_entitlement,
    resolve_ai_execution_policy,
)
from app.services.ai_capability_service import load_ai_capability_snapshot

router = APIRouter(prefix="/organizations", tags=["organization-settings"])

SENSITIVE_FIELDS = {
    "openai_api_key", "anthropic_api_key", "deepseek_api_key", "local_ai_api_key", "smtp_password",
    "slack_webhook", "feishu_webhook", "github_token", "notion_webhook",
}
AI_POLICY_FIELDS = {
    "ai_mode",
    "local_ai_base_url",
    "local_ai_model",
    "local_ai_api_key",
}


def _settings_response(settings: OrganizationSettings) -> OrganizationSettingsResponse:
    response = OrganizationSettingsResponse.model_validate(settings).model_dump()
    for field in SENSITIVE_FIELDS:
        configured = bool(getattr(settings, field, None))
        response[field] = masked_secret(getattr(settings, field, None))
        response[f"{field}_configured"] = configured
    return OrganizationSettingsResponse.model_validate(response)


@router.get("/{org_id}/settings", response_model=OrganizationSettingsResponse)
async def get_organization_settings(
    org_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership: OrganizationMember = Depends(get_current_membership),
):
    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    settings = result.scalar_one_or_none()

    if not settings:
        settings = OrganizationSettings(organization_id=org_id)
        db.add(settings)
        await db.flush()
        await db.refresh(settings)

    return _settings_response(settings)


@router.get("/{org_id}/settings/ai-capability", response_model=AICapabilitySnapshot)
async def get_ai_capability(
    org_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership: OrganizationMember = Depends(get_current_membership),
):
    return await load_ai_capability_snapshot(db, org_id)


@router.put("/{org_id}/settings", response_model=OrganizationSettingsResponse)
async def update_organization_settings(
    org_id: UUID,
    data: OrganizationSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    payload = data.model_dump(exclude_unset=True)
    payload.pop("ai_calls_used", None)
    for field in SENSITIVE_FIELDS:
        if payload.get(field) == "••••••••":
            payload.pop(field)

    # API key fields are sensitive: OWNER/ADMIN only
    if any(f in SENSITIVE_FIELDS or f in AI_POLICY_FIELDS for f in payload):
        if membership.role.value not in ("owner", "admin"):
            raise HTTPException(status_code=403, detail="Insufficient permissions")

    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    settings = result.scalar_one_or_none()

    if not settings:
        settings = OrganizationSettings(organization_id=org_id)
        db.add(settings)
        await db.flush()

    if any(field in AI_POLICY_FIELDS for field in payload):
        organization_result = await db.execute(
            select(Organization).where(Organization.id == org_id)
        )
        organization = organization_result.scalar_one_or_none()
        if organization is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        candidate = SimpleNamespace(**{
            field: payload.get(field, getattr(settings, field, None))
            for field in AI_POLICY_FIELDS
        })
        try:
            require_mdos_cloud_entitlement(organization, candidate.ai_mode)
            resolve_ai_execution_policy(candidate)
        except CloudSubscriptionRequired as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except InvalidAIExecutionPolicy as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 验证 auto_confirm_threshold 范围
    if "auto_confirm_threshold" in payload:
        threshold = payload["auto_confirm_threshold"]
        if threshold is not None and (threshold < 0.0 or threshold > 1.0):
            raise HTTPException(status_code=400, detail="auto_confirm_threshold 必须在 0.0 - 1.0 之间")

    for field, value in payload.items():
        setattr(settings, field, value)

    await db.flush()
    await db.refresh(settings)
    return _settings_response(settings)


@router.post("/{org_id}/settings/test-email")
async def test_smtp_email(
    org_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Send a test email through the org's configured SMTP to the current user."""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    s = result.scalar_one_or_none()
    host = s.smtp_host if s and s.smtp_host else None
    if not host:
        raise HTTPException(status_code=400, detail="未配置 SMTP 服务器")

    from app.services.digest_service import _smtp_config
    from email.message import EmailMessage
    from email.utils import formataddr
    import smtplib

    cfg = await _smtp_config(db, org_id)
    msg = EmailMessage()
    msg["Subject"] = "MDOS 测试邮件"
    msg["From"] = formataddr(("MDOS", cfg["from"]))
    msg["To"] = current_user.email
    msg.set_content("这是一封 MDOS 测试邮件，你的 SMTP 配置工作正常。")

    try:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=10) as server:
            if cfg["tls"]:
                server.starttls()
            if cfg["user"]:
                server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
        return {"success": True, "message": f"测试邮件已发送至 {current_user.email}"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SMTP 连接失败: {e}")


@router.post("/{org_id}/settings/test-integration")
async def test_integration_webhook(
    org_id: UUID,
    integration: str = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Send a test message to a configured integration webhook (slack/feishu/notion)."""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    result = await db.execute(
        select(OrganizationSettings).where(OrganizationSettings.organization_id == org_id)
    )
    s = result.scalar_one_or_none()
    field = {
        "slack": "slack_webhook",
        "feishu": "feishu_webhook",
        "notion": "notion_webhook",
    }.get(integration)
    if not field:
        raise HTTPException(status_code=400, detail=f"Unknown integration: {integration}")
    webhook = getattr(s, field) if s else None
    if not webhook:
        raise HTTPException(status_code=400, detail=f"未配置 {integration} Webhook")

    import httpx
    payload = {"text": "MDOS 集成测试：连接成功 ✅"} if integration == "slack" else {"msg_type": "text", "content": {"text": "MDOS 集成测试：连接成功"}} if integration == "feishu" else {"content": "MDOS 集成测试：连接成功"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(webhook, json=payload)
        if resp.status_code >= 300:
            return {"success": False, "message": f"Webhook 返回 {resp.status_code}"}
        return {"success": True, "message": f"{integration} 测试消息已发送"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"{integration} 连接失败: {e}")
