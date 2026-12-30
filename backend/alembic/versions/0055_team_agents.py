"""Agents a team shares, and the runs they are sent on.

Revision ID: 0055
Revises: 0054
Created: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
        for name in ("created_at", "updated_at")
    ]


def upgrade() -> None:
    op.create_table(
        "team_agent",
        sa.Column("id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("handover", sa.Text(), nullable=True),
        sa.Column(
            "abilities",
            postgresql.ARRAY(sa.String(40)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "skill_ids", postgresql.ARRAY(UUID), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("harness", sa.String(40), nullable=True),
        sa.Column("model", sa.String(100), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_team_agent_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_agent")),
    )
    op.create_index(
        "ix_team_agent_project_id_name", "team_agent", ["project_id", "name"], unique=True
    )

    op.create_table(
        "agent_run",
        sa.Column("id", UUID, nullable=False),
        sa.Column("task_id", UUID, nullable=False),
        sa.Column("agent_id", UUID, nullable=True),
        sa.Column("agent_name", sa.String(80), nullable=False),
        sa.Column("state", sa.String(9), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("requested_by", UUID, nullable=True),
        sa.Column("claimed_by", UUID, nullable=True),
        sa.Column("harness", sa.String(40), nullable=True),
        sa.Column("handover", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("beat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'done', 'failed', 'cancelled')",
            name=op.f("ck_agent_run_agent_run_state"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task.id"], name=op.f("fk_agent_run_task_id_task"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["team_agent.id"],
            name=op.f("fk_agent_run_agent_id_team_agent"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["person.id"],
            name=op.f("fk_agent_run_requested_by_person"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["claimed_by"],
            ["person.id"],
            name=op.f("fk_agent_run_claimed_by_person"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_run")),
    )
    op.create_index(
        "ix_agent_run_task_id_open",
        "agent_run",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    )
    op.create_index("ix_agent_run_task_id_created_at", "agent_run", ["task_id", "created_at"])
    for column in ("agent_id", "requested_by", "claimed_by"):
        op.create_index(f"ix_agent_run_{column}", "agent_run", [column])


def downgrade() -> None:
    op.drop_table("agent_run")
    op.drop_table("team_agent")
