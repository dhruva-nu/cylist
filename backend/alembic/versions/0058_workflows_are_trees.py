"""Workflows are trees: branches, human checks and workflows as steps.

Revision ID: 0058
Revises: 0057
Created: 2027-01-01
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Step = dict[str, Any]
OPEN = "state IN ('queued', 'running')"


def upgrade() -> None:
    _rewrite("agent_workflow", "steps", lambda row: {"steps": _as_tree(row["steps"])})
    _rewrite(
        "agent_flow",
        "steps, position, state",
        lambda row: {"steps": _with_states(row["steps"], row["position"], row["state"])},
    )
    op.drop_column("agent_flow", "position")
    op.add_column(
        "agent_run",
        sa.Column("writes", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.drop_index("ix_agent_run_task_id_open", table_name="agent_run")
    op.create_index(
        "ix_agent_run_task_id_open_writer",
        "agent_run",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text(f"writes AND {OPEN}"),
    )


def downgrade() -> None:
    """Branches become one agent after another, in the order they are drawn. A
    workflow inside another is lost from it, as there is no way to say it."""
    op.drop_index("ix_agent_run_task_id_open_writer", table_name="agent_run")
    # The old index allows a card one open run, so only the first is kept.
    op.execute(
        "UPDATE agent_run SET state = 'cancelled', finished_at = now() "  # noqa: S608
        f"WHERE {OPEN} AND id NOT IN "
        f"(SELECT DISTINCT ON (task_id) id FROM agent_run WHERE {OPEN} "
        "ORDER BY task_id, created_at, id)"
    )
    op.drop_column("agent_run", "writes")
    op.create_index(
        "ix_agent_run_task_id_open",
        "agent_run",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text(OPEN),
    )
    op.add_column(
        "agent_flow",
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    _rewrite("agent_workflow", "steps", lambda row: {"steps": _as_list(row["steps"])[0]})
    _rewrite(
        "agent_flow",
        "steps",
        lambda row: dict(zip(("steps", "position"), _as_list(row["steps"]), strict=True)),
    )


def _rewrite(table: str, columns: str, change: Callable[[Any], dict[str, Any]]) -> None:
    bind = op.get_bind()
    for row in bind.execute(sa.text(f"SELECT id, {columns} FROM {table}")).mappings().all():  # noqa: S608
        new = change(row)
        sets = ", ".join(
            f"{name} = CAST(:{name} AS jsonb)" if name == "steps" else f"{name} = :{name}"
            for name in new
        )
        values = {**new, "steps": json.dumps(new["steps"])}
        bind.execute(
            sa.text(f"UPDATE {table} SET {sets} WHERE id = :id"),  # noqa: S608
            {**values, "id": row["id"]},
        )


def _as_tree(steps: list[Step]) -> list[Step]:
    out: list[Step] = []
    for index, step in enumerate(steps):
        out.append({"kind": "agent", "agent_id": step["agent_id"], "note": None})
        if step["approve"] and index < len(steps) - 1:
            out.append({"kind": "human"})
    return out


def _with_states(steps: list[Step], position: int, state: str) -> list[Step]:
    """Agents keep the number they had, which their runs carry. Checks get the
    ones after."""
    here = {"running": "running", "failed": "failed", "waiting": "done", "done": "done"}
    out: list[Step] = []
    for index, step in enumerate(steps):
        at = "done" if index < position else "ahead"
        if index == position:
            # Cancelled says nothing of whether its agent had started.
            at = here.get(state, "stopped" if state == "cancelled" else "ahead")
        out.append(
            {
                "kind": "agent",
                "step": index,
                "state": at,
                "agent_id": step["agent_id"],
                "name": step["agent_name"],
                "note": None,
            }
        )
        if step["approve"] and index < len(steps) - 1:
            looked = "done" if index < position else "ahead"
            if index == position and state == "waiting":
                looked = "waiting"
            out.append({"kind": "human", "step": len(steps) + index, "state": looked})
    return out


def _as_list(steps: list[Step]) -> tuple[list[Step], int]:
    """The agents in a row, and the place of the first that is not done."""
    out: list[Step] = []
    undone: int | None = None

    def walk(level: list[Step]) -> None:
        nonlocal undone
        for step in level:
            if step["kind"] == "parallel":
                for branch in step["branches"]:
                    walk(branch)
            elif step["kind"] == "agent":
                if undone is None and step.get("state", "done") != "done":
                    undone = len(out)
                out.append(
                    {
                        "agent_id": step["agent_id"],
                        "approve": False,
                        **({"agent_name": step["name"]} if "name" in step else {}),
                    }
                )
            elif step["kind"] == "human" and out:
                out[-1]["approve"] = True
                if undone is None and step.get("state") == "waiting":
                    undone = len(out) - 1

    walk(steps)
    return out, undone if undone is not None else max(len(out) - 1, 0)
