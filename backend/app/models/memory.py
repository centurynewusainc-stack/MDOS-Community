"""连续记忆模型

Memory 存储从文档/邮件/聊天中提取的结构化记忆实体。
MemoryRelation 存储记忆之间的关系（支持、矛盾、依赖、因果等）。
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    UniqueConstraint,
    Integer,
    String,
    Text,
    DateTime,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


MEMORY_TYPES = (
    "person",       # 人物
    "organization", # 组织
    "project",      # 项目
    "event",        # 事件
    "fact",         # 事实
    "promise",      # 承诺
    "decision",     # 决策
    "risk",         # 风险
    "opportunity",  # 机会
    "action",       # 行动
)

MEMORY_STATUSES = (
    "candidate",   # AI 提取的候选记忆，待确认
    "confirmed",   # 用户已确认的正式记忆
    "expired",     # 已过期
    "revoked",     # 已撤销
    "superseded",  # 已被更新版本替代
)

RELATION_TYPES = (
    "supports",     # 支持关系：A 支持 B
    "contradicts",  # 矛盾关系：A 与 B 矛盾
    "depends_on",   # 依赖关系：A 依赖 B
    "caused_by",    # 因果关系：A 由 B 引起
    "related_to",   # 通用关联
    "part_of",      # 从属关系：A 是 B 的一部分
    "supersedes",   # 替代关系：A 替代了 B
)


class Memory(Base):
    """结构化记忆实体

    每条记忆必须有：
    - 来源文档和原文引用
    - 类型（人物/事件/事实/承诺/决策/风险/机会/行动）
    - 状态（候选/已确认/过期/撤销）
    - AI 提取置信度

    人工确认边界：AI 提取为候选，用户确认后才进入正式记忆。
    """

    __tablename__ = "memories"
    __table_args__ = (
        CheckConstraint(
            f"memory_type IN ({', '.join(repr(t) for t in MEMORY_TYPES)})",
            name="ck_memories_memory_type",
        ),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in MEMORY_STATUSES)})",
            name="ck_memories_status",
        ),
        Index("ix_memories_org_type", "organization_id", "memory_type"),
        Index("ix_memories_org_status", "organization_id", "status"),
        Index("ix_memories_document", "document_id"),
        Index("ix_memories_deadline", "deadline"),
        Index(
            "uq_memories_org_canonical_key",
            "organization_id",
            "canonical_key",
            unique=True,
            postgresql_where=text("canonical_key IS NOT NULL"),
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
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    canonical_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # ── 记忆核心字段 ──
    memory_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="candidate", server_default="candidate"
    )

    # ── 时间维度 ──
    event_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    # ── 关联实体（字符串引用，避免硬外键） ──
    related_person: Mapped[str | None] = mapped_column(String(255), nullable=True)
    related_organization: Mapped[str | None] = mapped_column(String(255), nullable=True)
    related_project: Mapped[str | None] = mapped_column(String(255), nullable=True)
    related_goal: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # ── 人工确认 ──
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── 扩展元数据 ──
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    tags: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # ── 时间戳 ──
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now()
    )

    # ── 关系 ──
    document = relationship("Document", back_populates="memories", lazy="select")
    confirmer = relationship("User", foreign_keys=[confirmed_by], lazy="select")

    # 记忆关系（作为源或目标）
    outgoing_relations = relationship(
        "MemoryRelation",
        foreign_keys="MemoryRelation.source_memory_id",
        back_populates="source_memory",
        cascade="all, delete-orphan",
    )
    incoming_relations = relationship(
        "MemoryRelation",
        foreign_keys="MemoryRelation.target_memory_id",
        back_populates="target_memory",
        cascade="all, delete-orphan",
    )
    evidence_items = relationship(
        "MemoryEvidence",
        back_populates="memory",
        cascade="all, delete-orphan",
    )


class MemoryEvidence(Base):
    """Immutable provenance for one semantic memory statement."""

    __tablename__ = "memory_evidence"
    __table_args__ = (
        UniqueConstraint(
            "id", "memory_id", name="uq_memory_evidence_id_memory_id"
        ),
        CheckConstraint(
            "length(source_quote) > 0",
            name="ck_memory_evidence_source_quote_nonempty",
        ),
        CheckConstraint(
            "quote_start >= 0",
            name="ck_memory_evidence_quote_start_nonnegative",
        ),
        CheckConstraint(
            "quote_end > quote_start",
            name="ck_memory_evidence_quote_span",
        ),
        Index("ix_memory_evidence_memory", "memory_id"),
        Index("ix_memory_evidence_document", "document_id"),
        Index(
            "uq_memory_evidence_source",
            "memory_id",
            "document_id",
            "document_version",
            "quote_hash",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_version: Mapped[int] = mapped_column(Integer, nullable=False)
    document_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    index_generation: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_quote: Mapped[str] = mapped_column(Text, nullable=False)
    quote_start: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_end: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    memory = relationship("Memory", back_populates="evidence_items")


class MemoryRelation(Base):
    """记忆间关系

    支持关系类型：supports / contradicts / depends_on / caused_by / related_to / part_of / supersedes
    """

    __tablename__ = "memory_relations"
    __table_args__ = (
        CheckConstraint(
            f"relation_type IN ({', '.join(repr(r) for r in RELATION_TYPES)})",
            name="ck_memory_relations_relation_type",
        ),
        Index(
            "ix_memory_relations_source",
            "source_memory_id",
            "relation_type",
        ),
        Index(
            "ix_memory_relations_target",
            "target_memory_id",
            "relation_type",
        ),
        Index(
            "ix_memory_relations_pair",
            "source_memory_id",
            "target_memory_id",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    relation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )

    # ── 关系 ──
    source_memory = relationship(
        "Memory",
        foreign_keys=[source_memory_id],
        back_populates="outgoing_relations",
    )
    target_memory = relationship(
        "Memory",
        foreign_keys=[target_memory_id],
        back_populates="incoming_relations",
    )
