"""每日行动大脑模型

DailyAction 存储基于记忆评分生成的每日行动建议。
DailyBriefing 存储每日简报（一句话总结 + Top 5 行动）。
"""

import uuid
from datetime import datetime, date
from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    JSON as SAJSON,
    String,
    Text,
    DateTime,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


ACTION_TYPES = (
    "deadline",         # 截止日期提醒
    "risk",             # 风险预警
    "decision",         # 待决策
    "opportunity",      # 机会提醒
    "stale_project",    # 滞后项目
    "waiting_reply",    # 等待回复
    "goal_deviation",   # 目标偏差
)

ACTION_STATUSES = (
    "pending",      # 待处理
    "accepted",     # 已接受
    "postponed",    # 已延后
    "dismissed",    # 已忽略
    "completed",    # 已完成
)

FEEDBACK_CATEGORIES = (
    "not_relevant",
    "wrong_priority",
    "already_handled",
    "other",
)


class DailyAction(Base):
    """每日行动建议

    从 confirmed 记忆中通过评分算法自动生成。
    评分维度：紧迫性 × importance × risk_overlay × confidence_decay
    """

    __tablename__ = "daily_actions"
    __table_args__ = (
        CheckConstraint(
            f"action_type IN ({', '.join(repr(t) for t in ACTION_TYPES)})",
            name="ck_daily_actions_action_type",
        ),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in ACTION_STATUSES)})",
            name="ck_daily_actions_status",
        ),
        CheckConstraint(
            "feedback_category IS NULL OR "
            f"feedback_category IN ({', '.join(repr(s) for s in FEEDBACK_CATEGORIES)})",
            name="ck_daily_actions_feedback_category",
        ),
        Index("ix_daily_actions_org_user_date", "organization_id", "user_id", "action_date"),
        Index("ix_daily_actions_score", "action_date", "final_score"),
        Index(
            "uq_daily_actions_org_user_date_source_key",
            "organization_id",
            "user_id",
            "action_date",
            "source_key",
            unique=True,
            postgresql_where=text("source_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    # ── 建议内容 ──
    action_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    score_explanation: Mapped[dict | None] = mapped_column(
        JSONB().with_variant(SAJSON(), "sqlite"), nullable=True
    )
    uncertainty_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # User overrides remain separate from immutable generated content.
    user_title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    user_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    edited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── 关联 ──
    memory_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="SET NULL"),
        nullable=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    task_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_tasks.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    related_person: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # ── 评分 ──
    urgency_score: Mapped[float] = mapped_column(Float, nullable=False)
    importance_score: Mapped[float] = mapped_column(Float, nullable=False)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True, default=0.0)
    final_score: Mapped[float] = mapped_column(Float, nullable=False)

    # ── 时间 ──
    action_date: Mapped[date] = mapped_column(Date, nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── 用户反馈 ──
    status: Mapped[str | None] = mapped_column(
        String(20), nullable=True, default="pending", server_default="pending"
    )
    user_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    postponed_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # ── 证据 ──
    evidence_quotes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    evidence_documents: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now()
    )

    # ── 关系 ──
    memory = relationship("Memory", lazy="select")
    project = relationship("Project", lazy="select")
    user = relationship("User", foreign_keys=[user_id], lazy="select")
    editor = relationship("User", foreign_keys=[edited_by], lazy="select")
    evidence_items = relationship(
        "DailyActionEvidence",
        back_populates="action",
        cascade="all, delete-orphan",
    )


class DailyActionEvidence(Base):
    """Immutable link from a Stage C suggestion to canonical Stage B evidence."""

    __tablename__ = "daily_action_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["memory_evidence_id", "memory_id"],
            ["memory_evidence.id", "memory_evidence.memory_id"],
            name="fk_daily_action_evidence_memory_pair",
            ondelete="CASCADE",
        ),
        Index("ix_daily_action_evidence_action", "action_id"),
        Index(
            "uq_daily_action_evidence_source",
            "action_id",
            "memory_evidence_id",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    action_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("daily_actions.id", ondelete="CASCADE"),
        nullable=False,
    )
    memory_evidence_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    action = relationship("DailyAction", back_populates="evidence_items")
    memory_evidence = relationship("MemoryEvidence", lazy="select")


class DailyBriefing(Base):
    """每日简报

    每天每个用户一份，包含 Top 5 行动建议和统计摘要。
    """

    __tablename__ = "daily_briefings"
    __table_args__ = (
        Index(
            "ix_daily_briefings_org_user_date",
            "organization_id",
            "user_id",
            "briefing_date",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    briefing_date: Mapped[date] = mapped_column(Date, nullable=False)

    # ── 简报内容 ──
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_actions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    stats: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # ── 用户交互 ──
    viewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )

    # ── 关系 ──
    user = relationship("User", lazy="select")


class WorkSecretaryGeneration(Base):
    """Immutable identity for one user's evidence snapshot on one local date."""

    __tablename__ = "work_secretary_generations"
    __table_args__ = (
        Index(
            "uq_work_secretary_generation_fingerprint",
            "organization_id",
            "user_id",
            "dashboard_date",
            "fingerprint",
            unique=True,
        ),
        Index(
            "ix_work_secretary_generation_latest",
            "organization_id",
            "user_id",
            "dashboard_date",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    dashboard_date: Mapped[date] = mapped_column(Date, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    briefing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("daily_briefings.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
