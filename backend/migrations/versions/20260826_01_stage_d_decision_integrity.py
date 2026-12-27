"""harden Stage D decision integrity and provenance

Revision ID: 20260826_01
Revises: 20260825_01
Create Date: 2026-08-26
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "20260826_01"
down_revision = "20260825_01"
branch_labels = None
depends_on = None


def _reject_duplicate_legacy_selections() -> None:
    duplicate = op.get_bind().execute(
        sa.text(
            "SELECT EXISTS ("
            "SELECT 1 FROM decision_options WHERE is_selected IS TRUE "
            "GROUP BY decision_id HAVING count(*) > 1)"
        )
    ).scalar()
    if duplicate:
        raise RuntimeError(
            "cannot upgrade Stage D while a decision has multiple selected options"
        )


def upgrade() -> None:
    _reject_duplicate_legacy_selections()

    op.drop_constraint("decisions_created_by_fkey", "decisions", type_="foreignkey")
    op.alter_column(
        "decisions", "created_by", existing_type=UUID(as_uuid=True), nullable=True
    )
    op.create_foreign_key(
        "fk_decisions_created_by",
        "decisions",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )

    op.execute("UPDATE decisions SET status = 'open' WHERE status IS NULL")
    op.alter_column(
        "decisions",
        "status",
        existing_type=sa.String(20),
        nullable=False,
        server_default="open",
    )
    op.add_column(
        "decisions",
        sa.Column("visibility", sa.String(20), nullable=False, server_default="private"),
    )
    op.add_column(
        "decisions",
        sa.Column(
            "allowed_user_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "decisions",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "decisions", sa.Column("selected_option_id", UUID(as_uuid=True), nullable=True)
    )
    op.add_column("decisions", sa.Column("decision_rationale", sa.Text(), nullable=True))
    op.add_column(
        "decisions", sa.Column("decided_by", UUID(as_uuid=True), nullable=True)
    )
    op.add_column("decisions", sa.Column("expected_outcome", sa.Text(), nullable=True))
    op.add_column(
        "decisions",
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_decisions_visibility",
        "decisions",
        "visibility IN ('private', 'organization')",
    )
    op.create_foreign_key(
        "fk_decisions_selected_option",
        "decisions",
        "decision_options",
        ["selected_option_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_decisions_decided_by",
        "decisions",
        "users",
        ["decided_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        "UPDATE decisions d SET selected_option_id = o.id "
        "FROM decision_options o "
        "WHERE o.decision_id = d.id AND o.is_selected IS TRUE"
    )
    op.create_index(
        "ix_decisions_org_creator", "decisions", ["organization_id", "created_by"]
    )
    op.create_index(
        "ix_decisions_org_review", "decisions", ["organization_id", "next_review_at"]
    )

    op.add_column(
        "decision_evidences",
        sa.Column("memory_evidence_id", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "decision_evidences",
        sa.Column("source_memory_id_snapshot", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "decision_evidences",
        sa.Column("source_memory_evidence_id_snapshot", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "decision_evidences",
        sa.Column(
            "provenance_status",
            sa.String(30),
            nullable=False,
            server_default="legacy_unverified",
        ),
    )
    op.add_column("decision_evidences", sa.Column("note", sa.Text(), nullable=True))
    op.add_column(
        "decision_evidences", sa.Column("created_by", UUID(as_uuid=True), nullable=True)
    )
    op.add_column(
        "decision_evidences",
        sa.Column("detached_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "decision_evidences", sa.Column("detached_by", UUID(as_uuid=True), nullable=True)
    )
    op.execute(
        "UPDATE decision_evidences SET source_memory_id_snapshot = memory_id "
        "WHERE memory_id IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_decision_evidence_provenance_status",
        "decision_evidences",
        "provenance_status IN ('verified', 'legacy_unverified')",
    )
    op.create_foreign_key(
        "fk_decision_evidence_memory_pair",
        "decision_evidences",
        "memory_evidence",
        ["memory_evidence_id", "memory_id"],
        ["id", "memory_id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_decision_evidences_created_by",
        "decision_evidences",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_decision_evidences_detached_by",
        "decision_evidences",
        "users",
        ["detached_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "uq_decision_evidence_verified_source",
        "decision_evidences",
        ["decision_id", "memory_evidence_id"],
        unique=True,
        postgresql_where=sa.text(
            "memory_evidence_id IS NOT NULL AND detached_at IS NULL"
        ),
    )

    op.add_column(
        "decision_options", sa.Column("expected_outcome", sa.Text(), nullable=True)
    )
    op.add_column(
        "decision_options", sa.Column("tradeoffs", JSONB(), nullable=True)
    )
    op.add_column(
        "decision_options", sa.Column("created_by", UUID(as_uuid=True), nullable=True)
    )
    op.execute("UPDATE decision_options SET is_selected = false WHERE is_selected IS NULL")
    op.alter_column(
        "decision_options",
        "is_selected",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    )
    op.create_check_constraint(
        "ck_decision_options_risk_level",
        "decision_options",
        "risk_level IS NULL OR risk_level IN ('low', 'medium', 'high')",
    )
    op.create_check_constraint(
        "ck_decision_options_reversibility",
        "decision_options",
        "reversibility IS NULL OR reversibility IN ('reversible', 'irreversible')",
    )
    op.create_foreign_key(
        "fk_decision_options_created_by",
        "decision_options",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "uq_decision_options_selected",
        "decision_options",
        ["decision_id"],
        unique=True,
        postgresql_where=sa.text("is_selected IS TRUE"),
    )

    op.create_table(
        "decision_assumptions",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("review_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "resolved_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "resolution_evidence_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decision_evidences.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('assumption', 'unknown')",
            name="ck_decision_assumptions_kind",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'confirmed', 'refuted', 'retired')",
            name="ck_decision_assumptions_status",
        ),
    )
    op.create_index(
        "ix_decision_assumptions_decision",
        "decision_assumptions",
        ["decision_id", "status"],
    )

    op.create_table(
        "decision_follow_ups",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'cancelled')",
            name="ck_decision_follow_ups_status",
        ),
    )
    op.create_index(
        "ix_decision_follow_ups_decision",
        "decision_follow_ups",
        ["decision_id", "status"],
    )
    op.create_index(
        "ix_decision_follow_ups_owner_due",
        "decision_follow_ups",
        ["owner_id", "due_at"],
    )

    op.create_table(
        "decision_retrospectives",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expected_outcome", sa.Text(), nullable=True),
        sa.Column("actual_outcome", sa.Text(), nullable=False),
        sa.Column("result", sa.String(20), nullable=False),
        sa.Column(
            "assumptions_confirmed",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "assumptions_refuted",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("what_worked", sa.Text(), nullable=True),
        sa.Column("what_failed", sa.Text(), nullable=True),
        sa.Column("lessons_learned", sa.Text(), nullable=False),
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "result IN ('better', 'as_expected', 'worse', 'inconclusive')",
            name="ck_decision_retrospectives_result",
        ),
    )
    op.create_index(
        "ix_decision_retrospectives_decision",
        "decision_retrospectives",
        ["decision_id", "created_at"],
    )

    op.create_table(
        "decision_lesson_candidates",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "retrospective_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decision_retrospectives.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("lesson", sa.Text(), nullable=False),
        sa.Column("applicable_situation", sa.Text(), nullable=True),
        sa.Column("anti_pattern", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_decision_lesson_candidates_decision",
        "decision_lesson_candidates",
        ["decision_id", "created_at"],
    )

    op.create_table(
        "decision_analyses",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("decision_version", sa.Integer(), nullable=False),
        sa.Column("execution_mode", sa.String(30), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("evidence_summary", sa.Text(), nullable=False),
        sa.Column("option_tradeoffs", JSONB(), nullable=False),
        sa.Column("counterargument", sa.Text(), nullable=False),
        sa.Column("missing_information", JSONB(), nullable=False),
        sa.Column("citation_ids", JSONB(), nullable=False),
        sa.Column(
            "evidence_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_decision_analyses_decision",
        "decision_analyses",
        ["decision_id", "created_at"],
    )

    op.create_table(
        "decision_events",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "decision_id",
            UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("decision_version", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column(
            "payload", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "actor_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_decision_events_decision",
        "decision_events",
        ["decision_id", "created_at"],
    )


def _stage_d_rows_would_be_lost() -> bool:
    return bool(
        op.get_bind().execute(
            sa.text(
                "SELECT "
                "EXISTS (SELECT 1 FROM decision_assumptions LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_follow_ups LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_retrospectives LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_lesson_candidates LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_analyses LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_events LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decisions WHERE created_by IS NULL "
                "OR visibility <> 'private' "
                "OR allowed_user_ids <> '[]'::jsonb OR version <> 1 "
                "OR selected_option_id IS NOT NULL OR decision_rationale IS NOT NULL "
                "OR decided_by IS NOT NULL OR expected_outcome IS NOT NULL "
                "OR next_review_at IS NOT NULL LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_evidences "
                "WHERE memory_evidence_id IS NOT NULL "
                "OR source_memory_evidence_id_snapshot IS NOT NULL "
                "OR provenance_status <> 'legacy_unverified' OR note IS NOT NULL "
                "OR created_by IS NOT NULL OR detached_at IS NOT NULL "
                "OR detached_by IS NOT NULL LIMIT 1) OR "
                "EXISTS (SELECT 1 FROM decision_options "
                "WHERE expected_outcome IS NOT NULL OR tradeoffs IS NOT NULL "
                "OR created_by IS NOT NULL LIMIT 1)"
            )
        ).scalar()
    )


def downgrade() -> None:
    if _stage_d_rows_would_be_lost():
        raise RuntimeError("cannot downgrade Stage D while extension data exists")

    op.drop_table("decision_events")
    op.drop_table("decision_analyses")
    op.drop_table("decision_lesson_candidates")
    op.drop_table("decision_retrospectives")
    op.drop_table("decision_follow_ups")
    op.drop_table("decision_assumptions")

    op.drop_index("uq_decision_options_selected", table_name="decision_options")
    op.drop_constraint(
        "fk_decision_options_created_by", "decision_options", type_="foreignkey"
    )
    op.drop_constraint(
        "ck_decision_options_reversibility", "decision_options", type_="check"
    )
    op.drop_constraint(
        "ck_decision_options_risk_level", "decision_options", type_="check"
    )
    op.alter_column(
        "decision_options",
        "is_selected",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )
    op.drop_column("decision_options", "created_by")
    op.drop_column("decision_options", "tradeoffs")
    op.drop_column("decision_options", "expected_outcome")

    op.drop_index(
        "uq_decision_evidence_verified_source", table_name="decision_evidences"
    )
    op.drop_constraint(
        "fk_decision_evidences_detached_by", "decision_evidences", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_decision_evidences_created_by", "decision_evidences", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_decision_evidence_memory_pair", "decision_evidences", type_="foreignkey"
    )
    op.drop_constraint(
        "ck_decision_evidence_provenance_status", "decision_evidences", type_="check"
    )
    op.drop_column("decision_evidences", "detached_by")
    op.drop_column("decision_evidences", "detached_at")
    op.drop_column("decision_evidences", "created_by")
    op.drop_column("decision_evidences", "note")
    op.drop_column("decision_evidences", "provenance_status")
    op.drop_column("decision_evidences", "source_memory_evidence_id_snapshot")
    op.drop_column("decision_evidences", "source_memory_id_snapshot")
    op.drop_column("decision_evidences", "memory_evidence_id")

    op.drop_index("ix_decisions_org_review", table_name="decisions")
    op.drop_index("ix_decisions_org_creator", table_name="decisions")
    op.drop_constraint("fk_decisions_decided_by", "decisions", type_="foreignkey")
    op.drop_constraint(
        "fk_decisions_selected_option", "decisions", type_="foreignkey"
    )
    op.drop_constraint("ck_decisions_visibility", "decisions", type_="check")
    op.drop_column("decisions", "next_review_at")
    op.drop_column("decisions", "expected_outcome")
    op.drop_column("decisions", "decided_by")
    op.drop_column("decisions", "decision_rationale")
    op.drop_column("decisions", "selected_option_id")
    op.drop_column("decisions", "version")
    op.drop_column("decisions", "allowed_user_ids")
    op.drop_column("decisions", "visibility")
    op.drop_constraint("fk_decisions_created_by", "decisions", type_="foreignkey")
    op.alter_column(
        "decisions", "created_by", existing_type=UUID(as_uuid=True), nullable=False
    )
    op.create_foreign_key(
        "decisions_created_by_fkey",
        "decisions",
        "users",
        ["created_by"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column(
        "decisions",
        "status",
        existing_type=sa.String(20),
        nullable=True,
        server_default="open",
    )
