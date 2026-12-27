"""聊天同步服务

提供 Webhook 接收、AI 分类、聊天→记忆管道。

设计原则：
- 支持 Slack/Teams/Webhook 多平台
- AI 自动分类：discussion/proposal/promise/decision/action
- 承诺/决策/行动自动提取为候选记忆
- 线程关联，避免重复
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.chat_source import ChatMessage, ChatSource
from app.services.memory_extraction_service import schedule_memory_extraction

logger = logging.getLogger("mdos.chat_sync")

# AI 分类 prompt
CLASSIFY_PROMPT = """你是一个工作聊天分类器。判断以下消息属于哪一类：

1. discussion — 一般讨论、闲聊、信息分享
2. proposal — 提出建议或方案
3. promise — 承诺做某事（有明确的承诺人和截止日期）
4. decision — 做出正式决定
5. action — 需要执行的任务

只返回分类名称（小写英文），不要其他文字。"""


async def receive_webhook(
    db: AsyncSession,
    *,
    source_id: UUID,
    payload: dict,
) -> dict:
    """接收 Webhook 消息。

    解析不同平台的 Webhook 格式，存储为 ChatMessage。
    """
    source = await db.get(ChatSource, source_id)
    if not source:
        raise ValueError("聊天源不存在")

    if source.platform == "slack":
        msg_data = _parse_slack_webhook(payload)
    elif source.platform == "teams":
        msg_data = _parse_teams_webhook(payload)
    else:
        msg_data = _parse_generic_webhook(payload)

    if not msg_data:
        return {"status": "ignored", "reason": "无法解析消息格式"}

    # 检查重复
    if msg_data.get("external_id"):
        exists = await db.execute(
            select(ChatMessage).where(
                ChatMessage.external_id == msg_data["external_id"],
                ChatMessage.chat_source_id == source_id,
            )
        )
        if exists.scalar_one_or_none():
            return {"status": "duplicate", "external_id": msg_data["external_id"]}

    # 创建消息
    msg = ChatMessage(
        chat_source_id=source_id,
        external_id=msg_data.get("external_id"),
        channel=msg_data.get("channel"),
        thread_id=msg_data.get("thread_id"),
        sender_name=msg_data.get("sender_name"),
        sender_email=msg_data.get("sender_email"),
        content=msg_data["content"],
        sent_at=msg_data.get("sent_at", datetime.now(timezone.utc)),
        status="synced",
    )
    db.add(msg)
    source.last_sync_at = datetime.now(timezone.utc)
    await db.commit()

    logger.info(
        "chat_message_received source=%s channel=%s sender=%s",
        source_id, msg.channel, msg.sender_name,
    )

    return {"status": "received", "message_id": str(msg.id)}


async def classify_chat_message(
    db: AsyncSession,
    message_id: UUID,
) -> dict:
    """AI 分类聊天消息。"""
    msg = await db.get(ChatMessage, message_id)
    if not msg:
        raise ValueError("消息不存在")

    from app.services.ai_service import AIService
    from app.services.ai_policy import load_ai_execution_policy

    source = await db.get(ChatSource, msg.chat_source_id)
    if not source:
        raise ValueError("聊天源不存在")

    policy = await load_ai_execution_policy(db, source.organization_id)
    if policy.mode == "disabled":
        return {"category": None, "summary": None}

    try:
        response = await AIService().chat(
            messages=[{"role": "user", "content": f"消息内容：\n{msg.content[:2000]}"}],
            system_prompt=CLASSIFY_PROMPT,
            temperature=0.1,
            execution_policy=policy,
        )
        category = response["content"].strip().lower()
        if category not in ("discussion", "proposal", "promise", "decision", "action"):
            category = "discussion"

        msg.ai_category = category
        await db.commit()

        return {"category": category, "summary": None}

    except Exception as exc:
        logger.warning("chat_classify_failed msg=%s error=%s", message_id, exc)
        return {"category": None, "summary": None}


# ── Webhook 解析 ──────────────────────────────────────────────────


def _parse_slack_webhook(payload: dict) -> dict | None:
    """解析 Slack Webhook 消息。"""
    if payload.get("type") == "url_verification":
        return None

    event = payload.get("event", {})
    if event.get("type") != "message":
        return None

    text = event.get("text", "")
    if not text:
        return None

    return {
        "external_id": event.get("client_msg_id") or event.get("ts"),
        "channel": event.get("channel"),
        "thread_id": event.get("thread_ts"),
        "sender_name": None,  # Slack webhook 不含用户名
        "sender_email": None,
        "content": text,
        "sent_at": datetime.fromtimestamp(float(event.get("ts", 0)), tz=timezone.utc),
    }


def _parse_teams_webhook(payload: dict) -> dict | None:
    """解析 Microsoft Teams Webhook 消息。"""
    text = payload.get("text") or payload.get("body", {}).get("content", "")
    if not text:
        return None

    return {
        "external_id": payload.get("id"),
        "channel": payload.get("channelId"),
        "thread_id": payload.get("parentId"),
        "sender_name": payload.get("from", {}).get("name"),
        "sender_email": payload.get("from", {}).get("email"),
        "content": text,
        "sent_at": datetime.now(timezone.utc),
    }


def _parse_generic_webhook(payload: dict) -> dict | None:
    """解析通用 Webhook 消息。"""
    content = (
        payload.get("content")
        or payload.get("text")
        or payload.get("message")
        or payload.get("body", "")
    )
    if not content:
        return None

    return {
        "external_id": payload.get("id") or payload.get("message_id"),
        "channel": payload.get("channel") or payload.get("channel_id"),
        "thread_id": payload.get("thread_id") or payload.get("parent_id"),
        "sender_name": payload.get("sender") or payload.get("user") or payload.get("author"),
        "sender_email": payload.get("sender_email") or payload.get("user_email"),
        "content": content if isinstance(content, str) else json.dumps(content),
        "sent_at": datetime.now(timezone.utc),
    }
