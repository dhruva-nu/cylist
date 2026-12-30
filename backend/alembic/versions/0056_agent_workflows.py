"""Workflows of agents, a card's way through one, and what starts them.

Revision ID: 0056
Revises: 0055
Created: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
        for name in ("created_at", "updated_at")
    ]


def _points_at(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "agent_workflow",
        sa.Column("id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("steps", JSONB, nullable=False),
        *_stamps(),
        _points_at("agent_workflow", "project_id", "project", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_workflow")),
    )
    op.create_index(
        "ix_agent_workflow_project_id_name", "agent_workflow", ["project_id", "name"], unique=True
    )

    op.create_table(
        "agent_trigger",
        sa.Column("id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("to_column_id", UUID, nullable=False),
        sa.Column("needs_pr", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("template_id", UUID, nullable=True),
        sa.Column("agent_id", UUID, nullable=True),
        sa.Column("workflow_id", UUID, nullable=True),
        sa.Column("run_as", UUID, nullable=True),
        *_stamps(),
        sa.CheckConstraint(
            "(agent_id IS NULL) <> (workflow_id IS NULL)",
            name=op.f("ck_agent_trigger_one_target"),
        ),
        _points_at("agent_trigger", "project_id", "project", "CASCADE"),
        _points_at("agent_trigger", "agent_id", "team_agent", "CASCADE"),
        _points_at("agent_trigger", "workflow_id", "agent_workflow", "CASCADE"),
        _points_at("agent_trigger", "run_as", "person", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_trigger")),
    )
    op.create_index(
        "ix_agent_trigger_project_id_name", "agent_trigger", ["project_id", "name"], unique=True
    )
    for column in ("agent_id", "workflow_id", "run_as"):
        op.create_index(f"ix_agent_trigger_{column}", "agent_trigger", [column])

    op.create_table(
        "agent_flow",
        sa.Column("id", UUID, nullable=False),
        sa.Column("task_id", UUID, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("steps", JSONB, nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("state", sa.String(9), nullable=False),
        sa.Column("requested_by", UUID, nullable=True),
        sa.Column("trigger_id", UUID, nullable=True),
        sa.Column("triggered", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("blocked_card", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_stamps(),
        sa.CheckConstraint(
            "state IN ('pending', 'running', 'waiting', 'done', 'failed', 'cancelled')",
            name=op.f("ck_agent_flow_agent_flow_state"),
        ),
        _points_at("agent_flow", "task_id", "task", "CASCADE"),
        _points_at("agent_flow", "requested_by", "person", "SET NULL"),
        _points_at("agent_flow", "trigger_id", "agent_trigger", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_flow")),
    )
    op.create_index(
        "ix_agent_flow_task_id_open",
        "agent_flow",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('running', 'waiting')"),
    )
    op.create_index("ix_agent_flow_task_id_created_at", "agent_flow", ["task_id", "created_at"])
    for column in ("requested_by", "trigger_id"):
        op.create_index(f"ix_agent_flow_{column}", "agent_flow", [column])

    op.add_column("agent_run", sa.Column("flow_id", UUID, nullable=True))
    op.add_column("agent_run", sa.Column("step", sa.Integer(), nullable=True))
    op.add_column("agent_run", sa.Column("note", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("fk_agent_run_flow_id_agent_flow"),
        "agent_run",
        "agent_flow",
        ["flow_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_agent_run_flow_id", "agent_run", ["flow_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_run_flow_id", table_name="agent_run")
    op.drop_constraint(op.f("fk_agent_run_flow_id_agent_flow"), "agent_run", type_="foreignkey")
    for column in ("note", "step", "flow_id"):
        op.drop_column("agent_run", column)
    op.drop_table("agent_flow")
    op.drop_table("agent_trigger")
    op.drop_table("agent_workflow")
