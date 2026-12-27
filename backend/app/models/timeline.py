"""跨来源时间线模型

timeline_events: 聚合来自文档、邮件、聊天、会议的事件，
形成同一事项的连续时间线。
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Index,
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


# 来源类型
SOURCE_TYPES = ("document", "email", "chat", "meeting", "memory", "action", "decision")


class TimelineEvent(Base):
    """跨来源时间线事件

    聚合不同来源的事件，通过 entity_key 关联同一事项。
    支持按人物、项目、主题筛选。
    """

    __tablename__ = "timeline_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )

    # 来源
    source_type = Column(String(30), nullable=False)  # document/email/chat/meeting/memory/action/decision
    source_id = Column(UUID(as_uuid=True), nullable=True)  # 关联原始记录 ID
    source_title = Column(String(500), nullable=True)  # 来源标题（冗余，加速查询）

    # 事件内容
    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    event_time = Column(DateTime(timezone=True), nullable=True)  # 事件发生时间
    event_type = Column(String(50), nullable=True)  # created/updated/decided/completed/escalated/resolved

    # 实体关联
    entity_key = Column(String(255), nullable=True)  # 同一事项的关联键（项目名/人名/决策ID）
    entity_type = Column(String(50), nullable=True)  # project/person/decision/risk
    related_persons = Column(JSON, nullable=True)  # ["person_a", "person_b"]
    related_projects = Column(JSON, nullable=True)  # ["project_x"]

    # AI
    ai_category = Column(String(30), nullable=True)  # progress/decision/risk/milestone/communication
    ai_importance = Column(Float, default=0.5)  # 0.0-1.0 重要度

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_timeline_events_entity", "entity_key", "entity_type"),
        Index("ix_timeline_events_time", "event_time"),
        Index("ix_timeline_events_source", "source_type", "source_id"),
    )
