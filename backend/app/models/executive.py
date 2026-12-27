"""企业高管与团队模型

departments: 部门（扩展现有表，新增 parent_department_id + head_user_id）
team_goals: 团队目标（公司/部门/个人）
cross_dept_dependencies: 跨部门依赖
executive_insights: 高洞察视图（聚合数据，不存储个人记忆）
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
GOAL_TYPES = ("company", "department", "individual")
GOAL_PERIODS = ("annual", "quarterly", "monthly")
GOAL_STATUSES = ("active", "completed", "cancelled")
DEPENDENCY_STATUSES = ("pending", "active", "completed", "blocked")
INSIGHT_TYPES = ("risk", "opportunity", "project_health", "budget", "team")
SEVERITY_LEVELS = ("low", "medium", "high", "critical")


class TeamGoal(Base):
    """团队目标"""

    __tablename__ = "team_goals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    department_id = Column(
        UUID(as_uuid=True),
        ForeignKey("departments.id"),
        nullable=True,
    )

    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)

    goal_type = Column(String(30), nullable=False)  # company/department/individual
    period = Column(String(20), nullable=True)  # annual/quarterly/monthly

    target_value = Column(Float, nullable=True)
    current_value = Column(Float, nullable=True)
    unit = Column(String(50), nullable=True)

    status = Column(String(20), default="active")  # active/completed/cancelled

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_team_goals_org", "organization_id"),
        Index("ix_team_goals_dept", "department_id"),
    )


class CrossDeptDependency(Base):
    """跨部门依赖"""

    __tablename__ = "cross_dept_dependencies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )

    requesting_dept_id = Column(
        UUID(as_uuid=True),
        ForeignKey("departments.id"),
        nullable=False,
    )
    providing_dept_id = Column(
        UUID(as_uuid=True),
        ForeignKey("departments.id"),
        nullable=False,
    )

    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)

    project_id = Column(
        UUID(as_uuid=True),
        ForeignKey("projects.id"),
        nullable=True,
    )

    status = Column(String(20), default="pending")  # pending/active/completed/blocked
    due_date = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_cross_dept_deps_org", "organization_id"),
        Index("ix_cross_dept_deps_requesting", "requesting_dept_id"),
        Index("ix_cross_dept_deps_providing", "providing_dept_id"),
    )


class ExecutiveInsight(Base):
    """高管洞察视图

    聚合组织级数据，不存储个人记忆。
    """

    __tablename__ = "executive_insights"

    id = Column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    organization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )

    insight_type = Column(String(30), nullable=False)  # risk/opportunity/project_health/budget/team
    title = Column(String(500), nullable=False)
    content = Column(Text, nullable=False)

    # 来源（聚合数据，非个人记忆）
    source_projects = Column(JSON, nullable=True)
    source_departments = Column(JSON, nullable=True)
    evidence_count = Column(Integer, default=0)

    # 评估
    severity = Column(String(20), nullable=True)  # low/medium/high/critical

    status = Column(String(20), default="active")  # active/resolved/archived

    created_at = Column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_executive_insights_org", "organization_id"),
        Index("ix_executive_insights_type", "insight_type"),
    )
