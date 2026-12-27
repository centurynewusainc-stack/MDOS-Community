"""行动执行服务

提供执行任务的完整生命周期：
创建 → 草稿 → 审批 → 发送 → 完成

核心原则：
- 未审批不发送
- 每次操作记录审计日志
- 失败不重试，标记 failed
- 结果回流到记忆系统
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
from app.models.execution import (
    DRAFT_STATUSES,
    DRAFT_TYPES,
    EXECUTION_STATUSES,
    ExecutionAuditLog,
    ExecutionTask,
)

logger = logging.getLogger("mdos.execution")


async def create_execution(
    db: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    title: str,
    description: str | None = None,
    daily_action_id: UUID | None = None,
    project_id: UUID | None = None,
    assignee_user_id: UUID | None = None,
    priority: str = "P2",
    due_date: datetime | None = None,
) -> ExecutionTask:
    """创建执行任务。"""
    task = ExecutionTask(
        organization_id=organization_id,
        daily_action_id=daily_action_id,
        project_id=project_id,
        title=title,
        description=description,
        assignee_user_id=assignee_user_id,
        priority=priority,
        due_date=due_date,
        status="draft",
    )
    db.add(task)
    await db.flush()

    # 审计日志
    await _log_audit(db, organization_id, task.id, user_id, "created", f"创建执行任务: {title}")
    await db.commit()
    return task


async def create_draft(
    db: AsyncSession,
    *,
    task_id: UUID,
    draft_type: str,
    draft_content: dict,
) -> ExecutionTask:
    """创建草稿。"""
    if draft_type not in DRAFT_TYPES:
        raise ValueError(f"无效的草稿类型: {draft_type}")

    task = await db.get(ExecutionTask, task_id)
    if not task:
        raise ValueError("执行任务不存在")

    task.draft_type = draft_type
    task.draft_content = draft_content
    task.draft_status = "draft"
    task.updated_at = datetime.now(timezone.utc)

    await db.commit()
    return task


async def approve_draft(
    db: AsyncSession,
    *,
    task_id: UUID,
    user_id: UUID,
) -> ExecutionTask:
    """审批草稿。"""
    task = await db.get(ExecutionTask, task_id)
    if not task:
        raise ValueError("执行任务不存在")
    if task.draft_status != "draft":
        raise ValueError(f"当前草稿状态为 {task.draft_status}，只有草稿可以审批")

    now = datetime.now(timezone.utc)
    task.draft_status = "approved"
    task.approved_by = user_id
    task.approved_at = now
    task.status = "approved"
    task.updated_at = now

    await _log_audit(
        db, task.organization_id, task.id, user_id, "approved",
        f"审批通过草稿 ({task.draft_type})",
    )
    await db.commit()
    return task


async def send_execution(
    db: AsyncSession,
    *,
    task_id: UUID,
    user_id: UUID,
) -> ExecutionTask:
    """发送执行任务。

    核心安全规则：未审批不发送。
    """
    task = await db.get(ExecutionTask, task_id)
    if not task:
        raise ValueError("执行任务不存在")
    if task.draft_status != "approved":
        raise ValueError("安全规则：草稿未审批，不能发送")

    now = datetime.now(timezone.utc)

    # 根据 draft_type 调用对应发送服务
    external_id = None
    try:
        if task.draft_type == "email":
            external_id = await _send_email(task)
        elif task.draft_type == "calendar_event":
            external_id = await _create_calendar_event(task)
        elif task.draft_type == "chat_message":
            external_id = await _send_chat_message(task)
        elif task.draft_type == "task":
            external_id = await _create_external_task(task)
        elif task.draft_type == "reply":
            external_id = await _send_email_reply(task)
    except Exception as exc:
        task.draft_status = "failed"
        task.status = "failed"
        task.updated_at = now
        await _log_audit(
            db, task.organization_id, task.id, user_id, "failed",
            f"发送失败: {exc}",
        )
        await db.commit()
        raise

    task.draft_status = "sent"
    task.status = "sent"
    task.sent_at = now
    task.external_id = external_id
    task.updated_at = now

    await _log_audit(
        db, task.organization_id, task.id, user_id, "sent",
        f"发送成功 ({task.draft_type})",
    )
    await db.commit()
    return task


async def complete_execution(
    db: AsyncSession,
    *,
    task_id: UUID,
    user_id: UUID,
    result: str | None = None,
) -> ExecutionTask:
    """完成执行任务，结果回流到记忆系统。"""
    task = await db.get(ExecutionTask, task_id)
    if not task:
        raise ValueError("执行任务不存在")
    if task.status not in ("sent", "approved"):
        raise ValueError(f"当前状态为 {task.status}，只有已发送/已审批的任务可以标记完成")

    now = datetime.now(timezone.utc)
    task.status = "completed"
    task.updated_at = now

    # 结果回流到记忆系统
    if result:
        await _create_experience_memory(db, task, result, user_id)

    await _log_audit(
        db, task.organization_id, task.id, user_id, "completed",
        f"任务完成: {result or '无备注'}",
    )
    await db.commit()
    return task


async def get_execution_detail(
    db: AsyncSession,
    task_id: UUID,
) -> dict | None:
    """获取执行任务详情 + 审计日志。"""
    task = await db.get(ExecutionTask, task_id)
    if not task:
        return None

    # 查询审计日志
    result = await db.execute(
        select(ExecutionAuditLog)
        .where(ExecutionAuditLog.execution_task_id == task_id)
        .order_by(ExecutionAuditLog.created_at.asc())
    )
    logs = result.scalars().all()

    return {
        "task": {
            "id": str(task.id),
            "title": task.title,
            "description": task.description,
            "priority": task.priority,
            "due_date": task.due_date.isoformat() if task.due_date else None,
            "draft_type": task.draft_type,
            "draft_content": task.draft_content,
            "draft_status": task.draft_status,
            "status": task.status,
            "approved_at": task.approved_at.isoformat() if task.approved_at else None,
            "sent_at": task.sent_at.isoformat() if task.sent_at else None,
            "external_id": task.external_id,
            "created_at": task.created_at.isoformat() if task.created_at else None,
        },
        "audit_logs": [
            {
                "id": str(log.id),
                "action": log.action,
                "detail": log.detail,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in logs
        ],
    }


async def list_executions(
    db: AsyncSession,
    *,
    organization_id: UUID,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ExecutionTask]:
    """列出执行任务。"""
    conditions = [ExecutionTask.organization_id == organization_id]
    if status:
        conditions.append(ExecutionTask.status == status)

    query = (
        select(ExecutionTask)
        .where(*conditions)
        .order_by(ExecutionTask.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    return list(result.scalars().all())


# ── 内部工具函数 ──────────────────────────────────────────────────


async def _log_audit(
    db: AsyncSession,
    organization_id: UUID,
    task_id: UUID | None,
    user_id: UUID,
    action: str,
    detail: str | None = None,
    snapshot: dict | None = None,
) -> None:
    """记录审计日志。"""
    log = ExecutionAuditLog(
        organization_id=organization_id,
        execution_task_id=task_id,
        action=action,
        actor_user_id=user_id,
        detail=detail,
        snapshot=snapshot,
    )
    db.add(log)


async def _create_experience_memory(
    db: AsyncSession,
    task: ExecutionTask,
    result: str,
    user_id: UUID,
) -> None:
    """将执行结果创建为 experience 类型记忆。"""
    from app.models.memory import Memory

    memory = Memory(
        organization_id=task.organization_id,
        document_id=None,
        memory_type="fact",
        title=f"[执行结果] {task.title}",
        content=result,
        source_quote=None,
        confidence=1.0,  # 用户确认的结果，置信度最高
        status="confirmed",
        confirmed_by=user_id,
        confirmed_at=datetime.now(timezone.utc),
        related_project=None,
        metadata_={"source": "execution_result", "execution_task_id": str(task.id)},
    )
    db.add(memory)


async def _send_email(task: ExecutionTask) -> str | None:
    """通过 SMTP 发送邮件。"""
    content = task.draft_content or {}
    # TODO: 集成 email_service.send_email
    logger.info("email_send_mock task=%s to=%s", task.id, content.get("to"))
    return f"email-sent-{task.id}"


async def _create_calendar_event(task: ExecutionTask) -> str | None:
    """通过 CalDAV 创建日历事件。"""
    content = task.draft_content or {}
    # TODO: 集成 calendar_service
    logger.info("calendar_event_mock task=%s title=%s", task.id, content.get("title"))
    return f"calendar-{task.id}"


async def _send_chat_message(task: ExecutionTask) -> str | None:
    """通过 Webhook 发送聊天消息。"""
    content = task.draft_content or {}
    # TODO: 集成 chat_sync_service
    logger.info("chat_message_mock task=%s channel=%s", task.id, content.get("channel"))
    return f"chat-{task.id}"


async def _create_external_task(task: ExecutionTask) -> str | None:
    """创建外部任务。"""
    content = task.draft_content or {}
    # TODO: 集成外部任务系统 API
    logger.info("external_task_mock task=%s", task.id)
    return f"task-{task.id}"


async def _send_email_reply(task: ExecutionTask) -> str | None:
    """发送邮件回复。"""
    content = task.draft_content or {}
    # TODO: 集成 email_service.send_email (reply mode)
    logger.info("email_reply_mock task=%s reply_to=%s", task.id, content.get("reply_to"))
    return f"reply-{task.id}"
