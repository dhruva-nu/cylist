"""A project defines its agents, and a card can be given to one.

``project_agent`` is a name, a prompt and the actions it may take.
``task.agent_id`` says which one a card is to be worked by; it is null on every
card there is, and goes back to null when the agent is deleted.

Revision ID: 0055
Revises: 0054
Created: 2026-12-26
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


def upgrade() -> None:
    op.create_table(
        "project_agent",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column(
            "actions",
            postgresql.ARRAY(sa.String(length=40)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_project_agent_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_agent")),
    )
    op.create_index(
        "ix_project_agent_project_id_name",
        "project_agent",
        ["project_id", sa.text("lower(name)")],
        unique=True,
    )
    op.add_column("task", sa.Column("agent_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_task_agent_id_project_agent"),
        "task",
        "project_agent",
        ["agent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_task_agent_id",
        "task",
        ["agent_id"],
        postgresql_where=sa.text("agent_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_task_agent_id", table_name="task")
    op.drop_constraint(op.f("fk_task_agent_id_project_agent"), "task", type_="foreignkey")
    op.drop_column("task", "agent_id")
    op.drop_index("ix_project_agent_project_id_name", table_name="project_agent")
    op.drop_table("project_agent")
