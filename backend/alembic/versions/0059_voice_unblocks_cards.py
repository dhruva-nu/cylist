"""Board voice may unblock a card.

One more kind of change for ``voice_proposals`` to hold. Downgrading drops the
rows of that kind, which are only the record of what was asked: a card that was
unblocked stays unblocked, and its history says so.

Revision ID: 0059
Revises: 0058
Created: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("move_card", "comment", "create_card", "answer_agent")


def upgrade() -> None:
    _allow((*_BEFORE, "unblock_card"))


def downgrade() -> None:
    op.execute("DELETE FROM voice_proposals WHERE kind = 'unblock_card'")
    _allow(_BEFORE)


def _allow(kinds: tuple[str, ...]) -> None:
    name = op.f("ck_voice_proposals_voice_proposal_kind")
    listed = ", ".join(f"'{kind}'" for kind in kinds)
    op.drop_constraint(name, "voice_proposals", type_="check")
    op.create_check_constraint(name, "voice_proposals", f"kind IN ({listed})")
