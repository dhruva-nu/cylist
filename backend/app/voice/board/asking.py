"""What is said and shown about a change: the question, how it ended, what to press.

Written here and never by a model. The question is what the person says yes to,
so it is made of what the change would write, and what came of it is made of
what was written.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from app.services.voice.changes import Card, Made, Planned
from app.voice.board.answers import day_said
from app.voice.board.facts import SHORT, cut


def question(planned: Planned, today: date) -> str:
    """The change read back, for the person to say yes or no to."""

    def to(label: str) -> str:
        field = planned.field(label)
        return field.to if field else ""

    tags = planned.field("Tags")

    def spoken(label: str) -> str:
        """The text with each tag as the name alone: an "@" is nothing to the ear."""
        text = to(label)
        for name in tags.to.split(", ") if tags else []:
            text = re.sub(f"@(?={re.escape(name)})", "", text, flags=re.IGNORECASE)
        return text

    tagging = f" Tagging {tags.to}." if tags else ""

    match planned.change.kind:
        case "unblock":
            waiting, reason = planned.field("Waiting on"), planned.field("Reason")
            on = f", waiting on {waiting.before}" if waiting else ""
            # Cut, because a yes counts only once all of the question has been heard.
            why = f": “{cut(reason.before or '', SHORT)}”" if reason else "."
            return f"Unblock {_called(planned.card)}? It is blocked{on}{why} Shall I?"
        case "move":
            column, outcome = planned.field("Column"), planned.field("Outcome")
            ending = outcome.to if outcome and outcome.to != "None" else ""
            if column is None:
                return f"Change how {_called(planned.card)}, ended, to {ending}?"
            as_what = f", as {ending}" if ending and ending != column.to else ""
            return f"Move {_called(planned.card)}, from {column.before} to {column.to}{as_what}?"
        case "comment":
            said = spoken("Comment")
            return f"A comment on {_called(planned.card)}: “{said}”{tagging} Shall I add it?"
        case "create_card":
            due = planned.change.due_date
            by_when = f", due {day_said(due, today)}" if due else ""
            comment = f" With the comment: “{spoken('Comment')}”{tagging}" if to("Comment") else ""
            return (
                f"A new card on {to('Project')} called “{to('Title')}”, for "
                f"{to('Owner')}{by_when}. Its description: “{to('Description')}”{comment} "
                "Shall I create it?"
            )
        case "answer_agent":
            return (
                f"The agent on {_called(planned.card)}, asks: “{to('Question')}” "
                f"Shall I answer “{to('Answer')}”?"
            )
        case "run_agent":
            return f"Put the {to('Agent')} agent on {_called(planned.card)}?"
        case "run_workflow":
            stops = planned.field("Approval after")
            waits = f" It waits for approval after {_listed(stops.to)}." if stops else ""
            if planned.field("Approval first"):
                waits = f" It waits for approval before any agent starts.{waits}"
            return (
                f"Start the workflow “{to('Workflow')}” on {_called(planned.card)}? "
                f"The agents are {to('Agents')}.{waits} Shall I?"
            )
        case "approve_step":
            note = f" With the note: “{to('Note')}”" if to("Note") else ""
            what = f"what {to('Approve')} handed over" if to("Approve") else "the start"
            goes = "go" if " and " in to("Next") else "goes"
            follows = f"{to('Next')} {goes} next" if to("Next") else to("After that")
            return f"Approve {what} on {_called(planned.card)}? {follows}.{note} Shall I?"


def outcome(made: Made) -> str:
    """What was done, as it was done."""
    match made.kind:
        case "unblock":
            return f"Done. {_called(made.card)}, is unblocked."
        case "move":
            ending = f" as {made.outcome}" if made.outcome and made.outcome != made.column else ""
            return f"Done. {_called(made.card)}, is in {made.column} now{ending}."
        case "comment":
            return f"I added the comment to {_called(made.card)}."
        case "create_card":
            return f"I created {_called(made.card)}, in {made.column}."
        case "run_agent" | "run_workflow":
            started = "The workflow has started. " if made.kind == "run_workflow" else ""
            if made.agent is None:
                return f"{started}It waits for an approval first, on {_called(made.card)}."
            begins = "begin" if _is(made.agent) == "are" else "begins"
            return (
                f"{started}{made.agent} {_is(made.agent)} queued on {_called(made.card)}, "
                f"and {begins} when your runner picks it up."
            )
        case "approve_step":
            if made.agent is None:
                return f"Approved on {_called(made.card)}."
            return f"Approved. {made.agent} {_is(made.agent)} next on {_called(made.card)}."
        case _:
            return f"I sent the answer to the agent on {_called(made.card)}."


def what_changed(before: Mapping[str, Any], planned: Planned) -> str:
    """How things stand now, where that is not what was read back."""
    now = planned.precondition
    column = planned.field("Column")
    said = ["That has changed since."]
    if before.get("column_id") != now.get("column_id") and column and column.before:
        said.append(f"It is in {column.before} now.")
    if before.get("to_last") != now.get("to_last"):
        ends = "is now" if now.get("to_last") else "is no longer"
        said.append(f"That column {ends} the last one, where a card is finished.")
    if before.get("status") != now.get("status"):
        said.append(f"It is {_status(now.get('status'))} now.")
    if before.get("open_work") != now.get("open_work"):
        left = len(now.get("open_work") or [])
        things = "one thing" if left == 1 else f"{left or 'no'} things"
        said.append(f"It has {things} still open.")
    return " ".join(said)


def _is(agents: str) -> str:
    return "are" if " and " in agents else "is"


def _listed(names: str) -> str:
    return " and ".join(names.rsplit(", ", 1))


def _status(status: object) -> str:
    return "on hold" if status == "hold" else str(status)


def _called(card: Card | None) -> str:
    assert card is not None
    return f"“{card.title}”, {card.reference}"


# --- On the page ---------------------------------------------------------------


def asked_on_screen(planned: Planned) -> dict[str, Any]:
    """The change as the page's ``propose`` command wants it, less its id."""
    reference = planned.card.reference if planned.card else None
    match planned.change.kind:
        case "unblock":
            summary, label = f"unblock {reference}?", "Unblock"
        case "move":
            column, ending = planned.field("Column"), planned.field("Outcome")
            to = next((field.to for field in (column, ending) if field), "")
            summary, label = f"move {reference} to {to}?", f"Move to {to}"
        case "comment":
            summary, label = f"add this comment to {reference}?", "Comment"
        case "create_card":
            summary, label = "create this card?", "Create card"
        case "answer_agent":
            summary, label = f"send this answer to the agent on {reference}?", "Send answer"
        case "run_agent":
            agent = planned.field("Agent")
            named = agent.to if agent else "this agent"
            summary, label = f"put {named} on {reference}?", f"Run {named}"
        case "run_workflow":
            summary, label = f"start this workflow on {reference}?", "Start workflow"
        case "approve_step":
            following = planned.field("Next")
            on_to = f"send {reference} on to {following.to}?" if following else ""
            summary, label = on_to or f"approve this step on {reference}?", "Approve"
    return {
        "kind": planned.change.kind,
        "card_ref": reference,
        "summary": summary,
        "confirm_label": label,
        "fields": [
            {"label": field.label, "to": field.to}
            | ({"from": field.before} if field.before else {})
            for field in planned.fields
        ],
    }
