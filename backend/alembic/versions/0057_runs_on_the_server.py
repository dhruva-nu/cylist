"""Team agents can run on the server: where, with whose key, and as whom.

Revision ID: 0057
Revises: 0056
Created: 2026-12-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
PLACED = ("agent_run", "agent_flow", "agent_trigger")


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
        for name in ("created_at", "updated_at")
    ]


def upgrade() -> None:
    for table in PLACED:
        # Everything queued so far was for somebody's own runner.
        op.add_column(
            table,
            sa.Column("place", sa.String(7), server_default=sa.text("'machine'"), nullable=False),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_run_place"), table, "place IN ('machine', 'server')"
        )

    op.create_table(
        "project_server",
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("repo_url", sa.String(300), nullable=False),
        sa.Column("base_branch", sa.String(200), nullable=False),
        sa.Column("token_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("token_hint", sa.String(4), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_project_server_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", name=op.f("pk_project_server")),
    )
    op.create_table(
        "agent_credential",
        sa.Column("id", UUID, nullable=False),
        sa.Column("person_id", UUID, nullable=True),
        sa.Column("project_id", UUID, nullable=True),
        sa.Column("harness", sa.String(40), nullable=False),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("secret_hint", sa.String(4), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["person.id"],
            name=op.f("fk_agent_credential_person_id_person"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_agent_credential_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "num_nonnulls(person_id, project_id) = 1", name=op.f("ck_agent_credential_one_owner")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_credential")),
    )
    for owner in ("person_id", "project_id"):
        op.create_index(
            f"ix_agent_credential_{owner}_harness",
            "agent_credential",
            [owner, "harness"],
            unique=True,
        )

    op.add_column("api_token", sa.Column("run_id", UUID, nullable=True))
    op.create_foreign_key(
        op.f("fk_api_token_run_id_agent_run"),
        "api_token",
        "agent_run",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_api_token_run_id", "api_token", ["run_id"])


def downgrade() -> None:
    # Without its run, a run's token would be one for everything its person can reach.
    op.execute("DELETE FROM api_token WHERE run_id IS NOT NULL")
    op.drop_index("ix_api_token_run_id", table_name="api_token")
    op.drop_constraint(op.f("fk_api_token_run_id_agent_run"), "api_token", type_="foreignkey")
    op.drop_column("api_token", "run_id")
    op.drop_table("agent_credential")
    op.drop_table("project_server")
    for table in PLACED:
        op.drop_constraint(op.f(f"ck_{table}_run_place"), table, type_="check")
        op.drop_column(table, "place")
