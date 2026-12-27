"""学习与成长模型

reflections: 反思记录（日/周/月/临时）
experiences: 经验沉淀（教训/原则/反模式/方法）
judgment_patterns: 判断偏差追踪（过度自信/锚定/可得性/确认偏差）
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    DateTime,
    Float,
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


# 常量
REFLECTION_TYPES = ("daily", "weekly", "monthly", "ad_hoc")
EXPERIENCE_TYPES = ("lesson", "principle", "anti_pattern", "method")
EXPERIENCE_STATUSES = ("active", "superseded", "archived")
BIAS_TYPES = ("overconfidence", "anchoring", "availability", "confirmation")
IMPACT_LEVELS = ("low", "medium", "high")


class Reflection(Base):
    """反思记录

    支持日/周/月/临时反思，AI 分析生成洞察和建议。
    """

    __tablename__ = "reflections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )

    reflection_type = Column(String(30), nullable=False)  # daily/weekly/monthly/ad_hoc
    title = Column(String(500), nullable=False)
    content = Column(Text, nullable=False)

    # 关联
    period_start = Column(DateTime(timezone=True), nullable=True)
    period_end = Column(DateTime(timezone=True), nullable=True)
    related_projects = Column(JSON, nullable=True)
    related_decisions = Column(JSON, nullable=True)

    # AI 分析
    ai_insights = Column(Text, nullable=True)
    ai_patterns = Column(JSON, nullable=True)  # 识别到的模式
    ai_suggestions = Column(JSON, nullable=True)  # 成长建议

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_reflections_org", "organization_id"),
        Index("ix_reflections_user", "user_id"),
        Index("ix_reflections_type", "reflection_type"),
    )


class Experience(Base):
    """经验沉淀

    从反思、决策结果中提取可复用经验。
    """

    __tablename__ = "experiences"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )

    title = Column(String(500), nullable=False)
    experience_type = Column(String(30), nullable=False)  # lesson/principle/anti_pattern/method
    content = Column(Text, nullable=False)

    # 来源
    source_type = Column(String(30), nullable=True)  # reflection/decision/outcome
    source_id = Column(UUID(as_uuid=True), nullable=True)

    # 评估
    confidence = Column(Float, default=0.5)
    times_applied = Column(Integer, default=0)
    success_rate = Column(Float, nullable=True)

    # 状态
    status = Column(String(20), default="active")  # active/superseded/archived

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_experiences_org", "organization_id"),
        Index("ix_experiences_user", "user_id"),
        Index("ix_experiences_type", "experience_type"),
    )


class JudgmentPattern(Base):
    """判断偏差追踪

    分析决策结果，识别重复判断模式（过度自信/锚定/可得性/确认偏差）。
    """

    __tablename__ = "judgment_patterns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )

    pattern_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)

    # 证据
    occurrences = Column(JSON, nullable=True)  # [{decision_id, date, outcome}]
    frequency = Column(Integer, default=1)

    # 评估
    bias_type = Column(String(50), nullable=True)  # overconfidence/anchoring/availability/confirmation
    impact_level = Column(String(20), default="medium")  # low/medium/high

    # 建议
    mitigation_suggestion = Column(Text, nullable=True)

    status = Column(String(20), default="active")  # active/superseded/archived

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_judgment_patterns_org", "organization_id"),
        Index("ix_judgment_patterns_user", "user_id"),
    )
