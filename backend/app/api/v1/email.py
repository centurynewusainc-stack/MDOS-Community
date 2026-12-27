"""邮件 API 端点

- POST /sources/email — 创建邮件源
- GET /sources/email — 列出邮件源
- DELETE /sources/email/{id} — 删除邮件源
- POST /sources/email/{id}/sync — 同步邮件
- GET /sources/email/{id}/status — 邮件源状态
- GET /email/messages — 列出邮件
- GET /email/messages/{id} — 邮件详情
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.email_source import EmailMessage, EmailSource
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.email import EmailMessageDetail, EmailMessagePage, EmailThreadDetail
from app.services.continuity_analysis_service import (
    ContinuityAnalysisConflict,
    ContinuityAnalysisNotFound,
    analyze_email_message,
)
from app.services.continuity_email_service import (
    EmailEvidenceNotFound,
    get_visible_email_message,
    get_visible_email_thread,
    list_visible_email_messages,
)
from app.services.email_service import sync_email_source

legacy_email_sources_router = APIRouter(prefix="/sources", tags=["email-sources"])
# Compatibility alias for legacy development-only source tests and callers.
router = legacy_email_sources_router


# ── Schema ──────────────────────────────────────────────────────────


class EmailSourceCreate(BaseModel):
    name: str
    email_address: str
    imap_host: str
    imap_port: int = 993
    imap_ssl: bool = True
    imap_username: str | None = None
    imap_password: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_ssl: bool = True
    smtp_username: str | None = None
    smtp_password: str | None = None
    sync_folders: list[str] = ["INBOX"]


class EmailSendRequest(BaseModel):
    to: list[str]
    subject: str
    body: str
    cc: list[str] | None = None
    draft: bool = True


class EmailAnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    memory_ids: tuple[UUID, ...] = ()
    continuity_thread_id: UUID | None = None
    error_code: str | None = None


# ── 邮件源管理 ─────────────────────────────────────────────────────


@legacy_email_sources_router.post("/email")
async def create_email_source(
    data: EmailSourceCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """创建邮件数据源。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可创建邮件源")

    # 凭据加密（TODO: 使用 EncryptedString）
    imap_credential = None
    if data.imap_username and data.imap_password:
        imap_credential = f"{data.imap_username}:{data.imap_password}"

    smtp_credential = None
    if data.smtp_username and data.smtp_password:
        smtp_credential = f"{data.smtp_username}:{data.smtp_password}"

    source = EmailSource(
        organization_id=org_id,
        created_by=current_user.id,
        name=data.name,
        email_address=data.email_address,
        imap_host=data.imap_host,
        imap_port=data.imap_port,
        imap_ssl=data.imap_ssl,
        imap_credential=imap_credential,
        smtp_host=data.smtp_host,
        smtp_port=data.smtp_port,
        smtp_ssl=data.smtp_ssl,
        smtp_credential=smtp_credential,
        sync_folders=data.sync_folders,
    )
    db.add(source)
    await db.flush()
    await db.refresh(source)

    return {
        "source": {
            "id": str(source.id),
            "name": source.name,
            "email_address": source.email_address,
            "imap_host": source.imap_host,
            "status": source.status,
        }
    }


@legacy_email_sources_router.get("/email")
async def list_email_sources(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出邮件数据源。"""
    result = await db.execute(
        select(EmailSource).where(EmailSource.organization_id == org_id)
    )
    sources = result.scalars().all()
    return {
        "items": [
            {
                "id": str(s.id),
                "name": s.name,
                "email_address": s.email_address,
                "imap_host": s.imap_host,
                "status": s.status,
                "sync_enabled": s.sync_enabled,
                "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sources
        ]
    }


@legacy_email_sources_router.delete("/email/{source_id}")
async def delete_email_source(
    source_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """删除邮件数据源。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可删除邮件源")

    source = await db.get(EmailSource, source_id)
    if not source or source.organization_id != org_id:
        raise HTTPException(status_code=404, detail="邮件源不存在")

    await db.delete(source)
    await db.commit()
    return {"ok": True}


@legacy_email_sources_router.post("/email/{source_id}/sync")
async def sync_email(
    source_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """触发邮件同步。"""
    source = await db.get(EmailSource, source_id)
    if not source or source.organization_id != org_id:
        raise HTTPException(status_code=404, detail="邮件源不存在")

    try:
        result = await sync_email_source(db, source_id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"同步失败: {e}")


@legacy_email_sources_router.get("/email/{source_id}/status")
async def email_source_status(
    source_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """获取邮件源状态。"""
    source = await db.get(EmailSource, source_id)
    if not source or source.organization_id != org_id:
        raise HTTPException(status_code=404, detail="邮件源不存在")

    # 统计未读邮件数
    result = await db.execute(
        select(EmailMessage).where(
            EmailMessage.email_source_id == source_id,
            EmailMessage.folder == "INBOX",
            EmailMessage.status == "synced",
        )
    )
    unread_count = len(result.scalars().all())

    return {
        "status": source.status,
        "last_sync_at": source.last_sync_at.isoformat() if source.last_sync_at else None,
        "unread_count": unread_count,
        "last_error": source.last_error,
    }


# ── 邮件消息 ──────────────────────────────────────────────────────

read_only_email_router = APIRouter(prefix="/email", tags=["email-messages"])
# Compatibility alias for legacy read-only message callers.
email_messages_router = read_only_email_router


@read_only_email_router.get("/messages", response_model=EmailMessagePage)
async def list_email_messages(
    org_id: UUID = Query(...),
    search: str | None = Query(None, max_length=200),
    account_id: UUID | None = None,
    folder: str | None = Query(None, max_length=100),
    category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    awaiting: str | None = Query(None, pattern="^(self|other|none|uncertain)$"),
    cursor: str | None = Query(None, max_length=1000),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """List only current-owner, current-ACL email evidence."""
    try:
        return await list_visible_email_messages(
            db,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
            search=search,
            account_id=account_id,
            folder=folder,
            category=category,
            date_from=date_from,
            date_to=date_to,
            awaiting=awaiting,
            cursor=cursor,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@read_only_email_router.get("/messages/{message_id}", response_model=EmailMessageDetail)
async def get_email_message(
    message_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    try:
        return await get_visible_email_message(
            db,
            message_id=message_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
    except EmailEvidenceNotFound:
        raise HTTPException(status_code=404, detail="邮件不存在") from None


@read_only_email_router.get("/threads/{conversation_id}", response_model=EmailThreadDetail)
async def get_email_thread(
    conversation_id: str,
    source_id: UUID = Query(...),
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Return the thread while rechecking every message Document ACL."""
    try:
        return await get_visible_email_thread(
            db,
            email_source_id=source_id,
            conversation_id=conversation_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
    except EmailEvidenceNotFound:
        raise HTTPException(status_code=404, detail="邮件线程不存在") from None


@read_only_email_router.post(
    "/messages/{message_id}/analyze", response_model=EmailAnalysisResponse
)
async def analyze_visible_email_message(
    message_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """Create source-cited candidates only; never mutate the provider message."""

    try:
        result = await analyze_email_message(
            db,
            message_id=message_id,
            organization_id=org_id,
            user_id=current_user.id,
            role=membership.role,
        )
    except ContinuityAnalysisNotFound:
        raise HTTPException(status_code=404, detail="analysis_source_not_found") from None
    except ContinuityAnalysisConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return EmailAnalysisResponse(
        status=result.status,
        memory_ids=tuple(memory.id for memory in result.memories),
        continuity_thread_id=result.continuity_thread_id,
        error_code=result.error_code,
    )


legacy_email_actions_router = APIRouter(prefix="/email", tags=["email-actions"])


@legacy_email_actions_router.post("/messages/{message_id}/classify")
async def classify_single_email(
    message_id: UUID,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """对单封邮件进行 AI 分类。"""
    from app.services.email_service import classify_email

    msg = await db.get(EmailMessage, message_id)
    if not msg:
        raise HTTPException(status_code=404, detail="邮件不存在")
    source = await db.get(EmailSource, msg.email_source_id)
    if not source or source.organization_id != org_id:
        raise HTTPException(status_code=404, detail="邮件不存在")

    result = await classify_email(db, message_id)
    if result is None:
        return {"status": "skipped", "reason": "AI 已禁用或分类失败"}
    return {"status": "ok", **result}


@legacy_email_actions_router.post("/classify")
async def classify_bulk_emails(
    org_id: UUID = Query(...),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """批量分类所有未分类的邮件。"""
    from app.services.email_service import classify_unclassified_emails

    result = await classify_unclassified_emails(db, org_id, limit=limit)
    return result
