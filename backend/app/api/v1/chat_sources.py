"""聊天 API 端点

- POST /sources/chat — 创建聊天源
- GET /sources/chat — 列出聊天源
- POST /sources/chat/{id}/webhook — 接收 Webhook
- GET /chat-messages — 列出聊天消息
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_membership, get_current_user
from app.database import get_db
from app.models.chat_source import ChatMessage, ChatSource
from app.models.organization import OrganizationMember
from app.models.user import User
from app.services.chat_sync_service import classify_chat_message, receive_webhook

router = APIRouter(prefix="/sources", tags=["chat-sources"])


class ChatSourceCreate(BaseModel):
    name: str
    platform: str = "webhook"  # slack/teams/webhook/import
    webhook_url: str | None = None
    api_token: str | None = None


@router.post("/chat")
async def create_chat_source(
    data: ChatSourceCreate,
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    membership: OrganizationMember = Depends(get_current_membership),
):
    """创建聊天数据源。"""
    if membership.role.value not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可创建聊天源")

    source = ChatSource(
        organization_id=org_id,
        created_by=current_user.id,
        name=data.name,
        platform=data.platform,
        webhook_url=data.webhook_url,
        api_token=data.api_token,
    )
    db.add(source)
    await db.flush()
    await db.refresh(source)

    return {
        "source": {
            "id": str(source.id),
            "name": source.name,
            "platform": source.platform,
            "status": source.status,
        }
    }


@router.get("/chat")
async def list_chat_sources(
    org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出聊天数据源。"""
    result = await db.execute(
        select(ChatSource).where(ChatSource.organization_id == org_id)
    )
    sources = result.scalars().all()
    return {
        "items": [
            {
                "id": str(s.id),
                "name": s.name,
                "platform": s.platform,
                "status": s.status,
                "sync_enabled": s.sync_enabled,
                "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sources
        ]
    }


@router.post("/chat/{source_id}/webhook")
async def chat_webhook(
    source_id: UUID,
    payload: dict,
    db: AsyncSession = Depends(get_db),
):
    """接收聊天 Webhook 消息（无需认证，由平台签名验证）。"""
    try:
        result = await receive_webhook(db, source_id=source_id, payload=payload)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── 聊天消息 ──────────────────────────────────────────────────────

chat_messages_router = APIRouter(prefix="/chat-messages", tags=["chat-messages"])


@chat_messages_router.get("")
async def list_chat_messages(
    org_id: UUID = Query(...),
    channel: str | None = None,
    thread_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership),
):
    """列出聊天消息。"""
    query = (
        select(ChatMessage)
        .join(ChatSource, ChatMessage.chat_source_id == ChatSource.id)
        .where(ChatSource.organization_id == org_id)
    )
    if channel:
        query = query.where(ChatMessage.channel == channel)
    if thread_id:
        query = query.where(ChatMessage.thread_id == thread_id)

    query = query.order_by(ChatMessage.sent_at.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    messages = result.scalars().all()

    return {
        "items": [
            {
                "id": str(m.id),
                "channel": m.channel,
                "thread_id": m.thread_id,
                "sender_name": m.sender_name,
                "content": m.content,
                "sent_at": m.sent_at.isoformat() if m.sent_at else None,
                "ai_category": m.ai_category,
                "ai_summary": m.ai_summary,
                "status": m.status,
            }
            for m in messages
        ]
    }
