"""Board voice may put team agents on a card and approve what one handed over.

Three more kinds of change for ``voice_proposals`` to hold. Downgrading drops
the rows of those kinds, which are only the record of what was asked: a run or
a workflow that was started is not touched.

Revision ID: 0065
Revises: 0064
Created: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0065"
down_revision: str | None = "0064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("move_card", "comment", "create_card", "answer_agent", "unblock_card")


def upgrade() -> None:
    _allow((*_BEFORE, "run_agent", "run_workflow", "approve_step"))


def downgrade() -> None:
    op.execute(
        "DELETE FROM voice_proposals WHERE kind IN ('run_agent', 'run_workflow', 'approve_step')"
    )
    _allow(_BEFORE)


def _allow(kinds: tuple[str, ...]) -> None:
    name = op.f("ck_voice_proposals_voice_proposal_kind")
    listed = ", ".join(f"'{kind}'" for kind in kinds)
    op.drop_constraint(name, "voice_proposals", type_="check")
    op.create_check_constraint(name, "voice_proposals", f"kind IN ({listed})")
