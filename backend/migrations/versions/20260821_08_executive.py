"""extend departments + organization_members, create team_goals + cross_dept_dependencies + executive_insights

Revision ID: 20260821_08
Revises: 20260821_07
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_08"
down_revision = "20260821_07"
branch_labels = None
depends_on = None

_OWNED_TABLE_COMMENT = "mdos:20260821_08:created"
_OWNED_COLUMN_COMMENT = "mdos:20260821_08:added"


def _table_names() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table_name: str) -> dict[str, dict]:
    return {
        column["name"]: column
        for column in sa.inspect(op.get_bind()).get_columns(table_name)
    }


def _add_owned_column(table_name: str, column: sa.Column) -> None:
    column.comment = _OWNED_COLUMN_COMMENT
    op.add_column(table_name, column)


def _drop_owned_column(table_name: str, column_name: str) -> None:
    column = _columns(table_name).get(column_name)
    if column and column.get("comment") == _OWNED_COLUMN_COMMENT:
        op.drop_column(table_name, column_name)


def upgrade() -> None:
    # Some existing installations have the legacy base table, while a fresh
    # Alembic database does not. Create the approved Stage I base only when it
    # is absent and mark ownership so downgrade never drops a legacy table.
    if "departments" not in _table_names():
        op.create_table(
            "departments",
            sa.Column(
                "id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column(
                "organization_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column(
                "parent_department_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("departments.id"),
                nullable=True,
            ),
            sa.Column(
                "head_user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            comment=_OWNED_TABLE_COMMENT,
        )
        op.create_index(
            "ix_departments_organization_id",
            "departments",
            ["organization_id"],
        )
    else:
        department_columns = _columns("departments")
        if "parent_department_id" not in department_columns:
            _add_owned_column(
                "departments",
                sa.Column(
                    "parent_department_id",
                    sa.UUID(),
                    sa.ForeignKey("departments.id"),
                    nullable=True,
                ),
            )
        if "head_user_id" not in department_columns:
            _add_owned_column(
                "departments",
                sa.Column(
                    "head_user_id",
                    sa.UUID(),
                    sa.ForeignKey("users.id"),
                    nullable=True,
                ),
            )

    # ── Extend organization_members ──
    member_columns = _columns("organization_members")
    if "department_id" not in member_columns:
        _add_owned_column(
            "organization_members",
            sa.Column(
                "department_id",
                sa.UUID(),
                sa.ForeignKey("departments.id"),
                nullable=True,
            ),
        )
    if "job_title" not in member_columns:
        _add_owned_column(
            "organization_members",
            sa.Column("job_title", sa.String(255), nullable=True),
        )
    if "reports_to" not in member_columns:
        _add_owned_column(
            "organization_members",
            sa.Column(
                "reports_to",
                sa.UUID(),
                sa.ForeignKey("users.id"),
                nullable=True,
            ),
        )

    # ── team_goals ──
    op.create_table(
        "team_goals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "department_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("departments.id"),
            nullable=True,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("goal_type", sa.String(30), nullable=False),
        sa.Column("period", sa.String(20), nullable=True),
        sa.Column("target_value", sa.Float(), nullable=True),
        sa.Column("current_value", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(50), nullable=True),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_team_goals_org", "team_goals", ["organization_id"])
    op.create_index("ix_team_goals_dept", "team_goals", ["department_id"])

    # ── cross_dept_dependencies ──
    op.create_table(
        "cross_dept_dependencies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requesting_dept_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("departments.id"),
            nullable=False,
        ),
        sa.Column(
            "providing_dept_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("departments.id"),
            nullable=False,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id"),
            nullable=True,
        ),
        sa.Column("status", sa.String(20), server_default="pending"),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_cross_dept_deps_org", "cross_dept_dependencies", ["organization_id"])
    op.create_index("ix_cross_dept_deps_requesting", "cross_dept_dependencies", ["requesting_dept_id"])
    op.create_index("ix_cross_dept_deps_providing", "cross_dept_dependencies", ["providing_dept_id"])

    # ── executive_insights ──
    op.create_table(
        "executive_insights",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("insight_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("source_projects", postgresql.JSON, nullable=True),
        sa.Column("source_departments", postgresql.JSON, nullable=True),
        sa.Column("evidence_count", sa.Integer(), server_default="0"),
        sa.Column("severity", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_executive_insights_org", "executive_insights", ["organization_id"])
    op.create_index("ix_executive_insights_type", "executive_insights", ["insight_type"])


def downgrade() -> None:
    op.drop_table("executive_insights")
    op.drop_table("cross_dept_dependencies")
    op.drop_table("team_goals")
    _drop_owned_column("organization_members", "reports_to")
    _drop_owned_column("organization_members", "job_title")
    _drop_owned_column("organization_members", "department_id")
    table_comment = sa.inspect(op.get_bind()).get_table_comment("departments").get("text")
    if table_comment == _OWNED_TABLE_COMMENT:
        op.drop_table("departments")
    else:
        _drop_owned_column("departments", "head_user_id")
        _drop_owned_column("departments", "parent_department_id")
