"""决策辅助模型

Decision 存储重要决策记录（问题、上下文、决定、复盘）。
DecisionEvidence 存储决策的正反证据。
DecisionOption 存储决策方案对比。
"""

import uuid
from datetime import datetime
from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


DECISION_STATUSES = (
    "open",           # 待决定
    "decided",        # 已决定
    "retrospected",   # 已复盘
    "archived",       # 已归档
)

EVIDENCE_TYPES = (
    "support",    # 支持
    "against",    # 反对
    "neutral",    # 中立
)

RISK_LEVELS = (
    "low",
    "medium",
    "high",
)

REVERSIBILITY = (
    "reversible",
    "irreversible",
)

DECISION_VISIBILITIES = ("private", "organization")
EVIDENCE_PROVENANCE_STATUSES = ("verified", "legacy_unverified")
ASSUMPTION_KINDS = ("assumption", "unknown")
ASSUMPTION_STATUSES = ("open", "confirmed", "refuted", "retired")
FOLLOW_UP_STATUSES = ("pending", "completed", "cancelled")
RETROSPECTIVE_RESULTS = ("better", "as_expected", "worse", "inconclusive")


class Decision(Base):
    """决策记录

    记录重要决定的问题、上下文、假设、最终决定和复盘结果。
    """

    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in DECISION_STATUSES)})",
            name="ck_decisions_status",
        ),
        Index("ix_decisions_org_status", "organization_id", "status"),
        Index("ix_decisions_org_created", "organization_id", "created_at"),
        Index("ix_decisions_org_creator", "organization_id", "created_by"),
        Index("ix_decisions_org_review", "organization_id", "next_review_at"),
        CheckConstraint(
            f"visibility IN ({', '.join(repr(s) for s in DECISION_VISIBILITIES)})",
            name="ck_decisions_visibility",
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
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # ── 决策内容 ──
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 关联 ──
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    related_persons: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    related_goals: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # ── 时间 ──
    deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── 状态 ──
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default="open"
    )

    visibility: Mapped[str] = mapped_column(
        String(20), nullable=False, default="private", server_default="private"
    )
    allowed_user_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )

    # ── 决定 ──
    decision: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_maker: Mapped[str | None] = mapped_column(String(255), nullable=True)
    assumptions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    selected_option_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("decision_options.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    decision_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    expected_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_review_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── 复盘 ──
    retrospect_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retrospect_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    lessons_learned: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now()
    )

    # ── 关系 ──
    project = relationship("Project", lazy="select")
    creator = relationship("User", foreign_keys=[created_by], lazy="select")
    evidences = relationship(
        "DecisionEvidence",
        back_populates="decision",
        cascade="all, delete-orphan",
        lazy="select",
    )
    options = relationship(
        "DecisionOption",
        back_populates="decision",
        cascade="all, delete-orphan",
        lazy="select",
        foreign_keys="DecisionOption.decision_id",
    )
    selected_option = relationship(
        "DecisionOption",
        foreign_keys=[selected_option_id],
        post_update=True,
    )


class DecisionEvidence(Base):
    """决策证据

    存储支持/反对/中立证据，可关联到记忆和文档。
    """

    __tablename__ = "decision_evidences"
    __table_args__ = (
        CheckConstraint(
            f"evidence_type IN ({', '.join(repr(t) for t in EVIDENCE_TYPES)})",
            name="ck_decision_evidences_type",
        ),
        Index("ix_decision_evidences_decision", "decision_id"),
        ForeignKeyConstraint(
            ["memory_evidence_id", "memory_id"],
            ["memory_evidence.id", "memory_evidence.memory_id"],
            name="fk_decision_evidence_memory_pair",
            ondelete="SET NULL",
        ),
        CheckConstraint(
            "provenance_status IN ('verified', 'legacy_unverified')",
            name="ck_decision_evidence_provenance_status",
        ),
        Index(
            "uq_decision_evidence_verified_source",
            "decision_id",
            "memory_evidence_id",
            unique=True,
            postgresql_where=text("memory_evidence_id IS NOT NULL AND detached_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("decisions.id", ondelete="CASCADE"),
        nullable=False,
    )

    # ── 证据内容 ──
    evidence_type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_quote: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 来源 ──
    memory_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="SET NULL"),
        nullable=True,
    )
    memory_evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_memory_id_snapshot: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_memory_evidence_id_snapshot: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )

    confidence: Mapped[float | None] = mapped_column(Float, nullable=True, default=1.0)
    provenance_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="legacy_unverified",
        server_default="legacy_unverified",
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    detached_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    detached_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )

    # ── 关系 ──
    decision = relationship("Decision", back_populates="evidences")
    document = relationship("Document", lazy="select")


class DecisionOption(Base):
    """决策方案

    存储候选方案，包含优缺点、成本估算、风险等级。
    """

    __tablename__ = "decision_options"
    __table_args__ = (
        Index("ix_decision_options_decision", "decision_id"),
        CheckConstraint(
            "risk_level IS NULL OR risk_level IN ('low', 'medium', 'high')",
            name="ck_decision_options_risk_level",
        ),
        CheckConstraint(
            "reversibility IS NULL OR reversibility IN ('reversible', 'irreversible')",
            name="ck_decision_options_reversibility",
        ),
        Index(
            "uq_decision_options_selected",
            "decision_id",
            unique=True,
            postgresql_where=text("is_selected IS TRUE"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("decisions.id", ondelete="CASCADE"),
        nullable=False,
    )

    # ── 方案内容 ──
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 评估 ──
    pros: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cons: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cost_estimate: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reversibility: Mapped[str | None] = mapped_column(String(20), nullable=True)
    expected_outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    tradeoffs: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # ── 选择 ──
    is_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    selection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )

    # ── 关系 ──
    decision = relationship(
        "Decision", back_populates="options", foreign_keys=[decision_id]
    )


class DecisionAssumption(Base):
    __tablename__ = "decision_assumptions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('assumption', 'unknown')",
            name="ck_decision_assumptions_kind",
        ),
        CheckConstraint(
            "status IN ('open', 'confirmed', 'refuted', 'retired')",
            name="ck_decision_assumptions_status",
        ),
        Index("ix_decision_assumptions_decision", "decision_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default="open"
    )
    review_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolution_evidence_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decision_evidences.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DecisionFollowUp(Base):
    __tablename__ = "decision_follow_ups"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'completed', 'cancelled')",
            name="ck_decision_follow_ups_status",
        ),
        Index("ix_decision_follow_ups_decision", "decision_id", "status"),
        Index("ix_decision_follow_ups_owner_due", "owner_id", "due_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DecisionRetrospective(Base):
    __tablename__ = "decision_retrospectives"
    __table_args__ = (
        CheckConstraint(
            "result IN ('better', 'as_expected', 'worse', 'inconclusive')",
            name="ck_decision_retrospectives_result",
        ),
        Index("ix_decision_retrospectives_decision", "decision_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    expected_outcome: Mapped[str | None] = mapped_column(Text)
    actual_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)
    assumptions_confirmed: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    assumptions_refuted: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    what_worked: Mapped[str | None] = mapped_column(Text)
    what_failed: Mapped[str | None] = mapped_column(Text)
    lessons_learned: Mapped[str] = mapped_column(Text, nullable=False)
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DecisionLessonCandidate(Base):
    __tablename__ = "decision_lesson_candidates"
    __table_args__ = (
        Index("ix_decision_lesson_candidates_decision", "decision_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    retrospective_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("decision_retrospectives.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    lesson: Mapped[str] = mapped_column(Text, nullable=False)
    applicable_situation: Mapped[str | None] = mapped_column(Text)
    anti_pattern: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DecisionAnalysis(Base):
    __tablename__ = "decision_analyses"
    __table_args__ = (
        Index("ix_decision_analyses_decision", "decision_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    decision_version: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    evidence_summary: Mapped[str] = mapped_column(Text, nullable=False)
    option_tradeoffs: Mapped[list] = mapped_column(JSONB, nullable=False)
    counterargument: Mapped[str] = mapped_column(Text, nullable=False)
    missing_information: Mapped[list] = mapped_column(JSONB, nullable=False)
    citation_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
    evidence_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DecisionEvent(Base):
    __tablename__ = "decision_events"
    __table_args__ = (
        Index("ix_decision_events_decision", "decision_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False
    )
    decision_version: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
