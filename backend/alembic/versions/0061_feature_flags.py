"""Feature flags, and the password of the page that manages them (CYLIST-219).

The password is ``cylist-flag-dev`` in every deployment, stored as its Argon2id
hash. To change it in one deployment, replace the row in
``feature_flag_password`` and delete that deployment's
``feature_flag_session`` rows.

Numbered 0061 because 0059 and 0060 were taken on unmerged branches.

Revision ID: 0061
Revises: 0058
Created: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0061"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$4qaVDLK5AvFT0NNBqD/dTA"  # noqa: S105 - a hash
    "$k+mdaGOgxGWu7X+8Nw2yyHO/nLwzrTyV9H+Tesxy8A0"
)
SEED_ROW_ID = "01a2d5c0-0000-7000-8000-000000000219"


def _own_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "feature_flag",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_own_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_feature_flag"),
    )
    op.create_index("ix_feature_flag_key", "feature_flag", ["key"], unique=True)

    op.create_table(
        "feature_flag_target",
        sa.Column("flag_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("person_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        *_own_columns(),
        sa.CheckConstraint(
            "num_nonnulls(person_id, project_id) = 1",
            name=op.f("ck_feature_flag_target_one_subject"),
        ),
        sa.ForeignKeyConstraint(
            ["flag_id"],
            ["feature_flag.id"],
            name="fk_feature_flag_target_flag_id_feature_flag",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["person.id"],
            name="fk_feature_flag_target_person_id_person",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name="fk_feature_flag_target_project_id_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_feature_flag_target"),
    )
    for column in ("person", "project"):
        op.create_index(
            f"ix_feature_flag_target_{column}",
            "feature_flag_target",
            [f"{column}_id", "flag_id"],
            unique=True,
            postgresql_where=sa.text(f"{column}_id IS NOT NULL"),
        )
    op.create_index("ix_feature_flag_target_flag_id", "feature_flag_target", ["flag_id"])

    password = op.create_table(
        "feature_flag_password",
        sa.Column("password_hash", sa.Text(), nullable=False),
        *_own_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_feature_flag_password"),
    )
    op.bulk_insert(password, [{"id": SEED_ROW_ID, "password_hash": PASSWORD_HASH}])

    op.create_table(
        "feature_flag_session",
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_own_columns(),
        sa.PrimaryKeyConstraint("id", name="pk_feature_flag_session"),
    )
    op.create_index(
        "ix_feature_flag_session_token_hash", "feature_flag_session", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_table("feature_flag_session")
    op.drop_table("feature_flag_password")
    op.drop_table("feature_flag_target")
    op.drop_table("feature_flag")
