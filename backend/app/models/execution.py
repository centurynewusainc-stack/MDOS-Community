"""行动执行与审计日志模型

execution_tasks: 执行任务（从行动建议转化，支持草稿→审批→发送→完成）
execution_audit_logs: 执行审计日志（每次操作记录）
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


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return uuid.uuid4()


# 行动类型常量
EXECUTION_STATUSES = (
    "draft",      # 草稿
    "approved",   # 已审批
    "sent",       # 已发送
    "completed",  # 已完成
    "failed",     # 失败
)

DRAFT_TYPES = (
    "email",           # 邮件草稿
    "calendar_event",  # 日历事件
    "chat_message",    # 聊天消息
    "task",            # 外部任务
    "reply",           # 邮件回复
)

DRAFT_STATUSES = (
    "draft",     # 草稿
    "approved",  # 已审批
    "sent",      # 已发送
    "failed",    # 失败
)

PRIORITY_LEVELS = ("P0", "P1", "P2", "P3")


class ExecutionTask(Base):
    """执行任务

    从行动建议转化而来，支持草稿→审批→发送→完成的完整闭环。
    始终由用户控制：未审批不发送。
    """

    __tablename__ = "execution_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    daily_action_id = Column(
        UUID(as_uuid=True),
        ForeignKey("daily_actions.id"),
        nullable=True,
    )
    project_id = Column(
        UUID(as_uuid=True),
        ForeignKey("projects.id"),
        nullable=True,
    )

    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)

    # 执行
    assignee_user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
    )
    priority = Column(String(10), default="P2")
    due_date = Column(DateTime(timezone=True), nullable=True)

    # 草稿（邮件/日历/聊天回复）
    draft_type = Column(String(30), nullable=True)  # email/calendar_event/chat_message/task/reply
    draft_content = Column(JSON, nullable=True)  # 草稿内容
    draft_status = Column(String(20), nullable=True)  # draft/approved/sent/failed

    # 审计
    approved_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
    )
    approved_at = Column(DateTime(timezone=True), nullable=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    external_id = Column(String(500), nullable=True)  # 外部系统任务 ID

    status = Column(String(20), default="draft")  # draft/approved/sent/completed/failed

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_execution_tasks_org", "organization_id"),
        Index("ix_execution_tasks_status", "status"),
        Index("ix_execution_tasks_daily_action", "daily_action_id"),
    )


class ExecutionAuditLog(Base):
    """执行审计日志

    记录每次操作：创建、审批、发送、完成、失败。
    """

    __tablename__ = "execution_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    execution_task_id = Column(
        UUID(as_uuid=True),
        ForeignKey("execution_tasks.id"),
        nullable=True,
    )

    action = Column(String(50), nullable=False)  # created/approved/sent/completed/failed
    actor_user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
    )

    detail = Column(Text, nullable=True)
    snapshot = Column(JSON, nullable=True)  # 操作前后的状态快照

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_execution_audit_task", "execution_task_id"),
        Index("ix_execution_audit_org", "organization_id"),
    )
