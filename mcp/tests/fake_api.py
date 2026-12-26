"""An in-memory Cylist API for the MCP server's tests.

Same idea as the CLI's fake: a stand-in for the *server*, so a test exercises
the real tool body, the real name resolution and the real request shaping, and
can then assert on the HTTP that came out the other side.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, cast

import httpx

PROJECT_ID = "0192f3c4-0000-7000-8000-00000000a71a"
BACKLOG_ID = "0192f3c4-0001-7000-8000-000000000001"
DOING_ID = "0192f3c4-0001-7000-8000-000000000002"

ADITI_ID = "0192f3c4-0002-7000-8000-00000000ad17"
LENA_ID = "0192f3c4-0002-7000-8000-00000000012a"
LEO_ID = "0192f3c4-0002-7000-8000-0000000001e0"

TASK_ID = "0192f3c4-0003-7000-8000-000000000002"
GOAL_ID = "0192f3c4-0008-7000-8000-000000000001"
SUBTASK_ID = "0192f3c4-0003-7000-8000-000000000003"
CHECKLIST_ITEM_ID = "0192f3c4-000b-7000-8000-000000000001"
CONTRACTS_ID = "0192f3c4-0004-7000-8000-000000000001"
NESTED_ID = "0192f3c4-0004-7000-8000-000000000002"

TREE_ID = "0192f3c4-0006-7000-8000-000000000001"
BILLING_ID = "0192f3c4-0007-7000-8000-000000000001"
STRIPE_ID = "0192f3c4-0007-7000-8000-000000000002"

STRIPE_SECRET = "sk_live_do_not_log_me"  # a fixture, not a credential

ADITI = {
    "id": ADITI_ID,
    "name": "Aditi K",
    "kind": "team",
    "title": "Engineer, Atlas",
    "role": {
        "id": "0192f3c4-0004-7000-8000-000000000101",
        "name": "Reviewer",
        "description": "",
        "colour": "#3B6FC2",
        "is_admin": False,
    },
    "responsibilities": "Ships the migration.",
    "email": "aditi@example.com",
    "colour": "#c8553d",
    "archived_at": None,
    "created_at": "2026-01-04T09:00:00Z",
}
LENA = {**ADITI, "id": LENA_ID, "name": "Lena W", "kind": "client", "email": "lena@example.com"}
LEO = {**ADITI, "id": LEO_ID, "name": "Leo Wren", "kind": "client", "email": None}

PROJECT = {
    "id": PROJECT_ID,
    "key": "ATL",
    "name": "Atlas migration",
    "description": "Moving Atlas off the legacy billing stack.",
    "colour": "#e8b647",
    "archived_at": None,
    "created_at": "2026-01-02T09:00:00Z",
    "member_count": 3,
}

SUMMARY = {
    **PROJECT,
    "team_count": 1,
    "client_count": 2,
    "task_count": 1,
    "column_count": 2,
    "blocked_count": 0,
    "on_hold_count": 0,
    "folder_count": 2,
    "file_count": 1,
    "vault_tree_count": 1,
    "vault_secret_count": 1,
}

COLUMNS = {
    "columns": [
        {
            "id": BACKLOG_ID,
            "project_id": PROJECT_ID,
            "name": "Backlog",
            "description": "Not started.",
            "position": 0,
            "task_count": 0,
        },
        {
            "id": DOING_ID,
            "project_id": PROJECT_ID,
            "name": "In progress",
            "description": "Being worked on.",
            "position": 1,
            "task_count": 1,
        },
    ],
    "min_columns": 2,
    "max_columns": 8,
}

TASK = {
    "id": TASK_ID,
    "project_id": PROJECT_ID,
    "reference": "ATL-2",
    "number": 2,
    "parent_id": None,
    "parent_reference": None,
    "sub_number": None,
    "column_id": DOING_ID,
    "position": 0,
    "title": "Switch the invoice job over",
    "description": "Point the nightly job at the new ledger.",
    "type": "feature",
    "due_date": "2026-03-31",
    "goal_id": None,
    "goal_reference": None,
    "goal_name": None,
    "goal_colour": None,
    "assignee": ADITI,
    "status": "active",
    "jira_ref": None,
    "pr_refs": [],
    "waiting_on": [],
    "comment_count": 0,
    "checklist": [],
    "finished_at": None,
    "open_subtask_count": 0,
    "subtask_count": 0,
    "subtask_assignees": [],
    "created_at": "2026-02-01T09:00:00Z",
    "comments": [],
    "comments_next": None,
    "subtasks": [],
}

TIMELINE: list[dict[str, Any]] = [
    {
        "id": f"0192f3c4-0008-7000-8000-00000000000{number}",
        "task_id": TASK_ID,
        "author": ADITI,
        "body": f"Note {number}.",
        "kind": "comment",
        "meta": {},
        "created_at": f"2026-02-0{number}T09:00:00Z",
    }
    for number in (3, 2, 1)
]
"""``GET /tasks/{ref}/comments``: the timeline newest first, as the API pages it."""

GOAL = {
    "id": GOAL_ID,
    "project_id": PROJECT_ID,
    "reference": "ATL-G1",
    "number": 1,
    "name": "Ledger cutover",
    "description": "Every invoice raised through the new ledger.",
    "colour": "#3B6FC2",
    "status": "open",
    "target_date": "2026-06-30",
    "achieved_at": None,
    "owner": ADITI,
    "progress": {"total": 2, "done": 1, "cancelled": 0, "open": 1, "blocked": 0, "on_hold": 0},
    "created_at": "2026-02-01T09:00:00Z",
    "tasks": [TASK],
    "tasks_next": None,
}

SUBTASK = {
    **TASK,
    "id": SUBTASK_ID,
    "reference": "ATL-2-1",
    "number": None,
    "parent_id": TASK_ID,
    "parent_reference": "ATL-2",
    "sub_number": 1,
    # A sub-task is not on the board, so it is in no column and has no place in
    # one — the two nulls are the whole of what tells it from a card.
    "column_id": None,
    "position": None,
    "title": "Drain the old queue",
}

CHECKLIST_ITEM = {
    "id": CHECKLIST_ITEM_ID,
    "task_id": TASK_ID,
    "title": "Tell support",
    "state": "open",
    "position": 0,
    "created_at": "2026-02-06T09:00:00Z",
}

FOLDER_TREE = [
    {
        "id": CONTRACTS_ID,
        "name": "Contracts",
        "parent_id": None,
        "children": [{"id": NESTED_ID, "name": "2026", "parent_id": CONTRACTS_ID, "children": []}],
    }
]

ITEM = {
    "id": "0192f3c4-0005-7000-8000-000000000002",
    "folder_id": NESTED_ID,
    "kind": "link",
    "name": "Signed MSA",
    "url": "https://example.invalid/msa",
    "source": "sharepoint",
    "size": None,
    "mime": None,
    "added_by": LENA,
    "created_at": "2026-02-05T09:00:00Z",
}

VAULT_TREES = [
    {
        "id": TREE_ID,
        "project_id": PROJECT_ID,
        "name": "Logins",
        "position": 0,
        "node_count": 2,
        "secret_count": 1,
        "created_at": "2026-01-10T09:00:00Z",
        "updated_at": "2026-01-10T09:00:00Z",
    }
]

VAULT_TREE_DETAIL = {
    **VAULT_TREES[0],
    "nodes": [
        {
            "id": BILLING_ID,
            "tree_id": TREE_ID,
            "parent_id": None,
            "name": "Billing",
            "kind": "branch",
            "position": 0,
            "created_at": "2026-01-11T09:00:00Z",
            "updated_at": "2026-01-11T09:00:00Z",
            "secret": None,
            "children": [
                {
                    "id": STRIPE_ID,
                    "tree_id": TREE_ID,
                    "parent_id": BILLING_ID,
                    "name": "Stripe",
                    "kind": "secret",
                    "position": 0,
                    "created_at": "2026-01-11T09:00:00Z",
                    "updated_at": "2026-01-11T09:00:00Z",
                    "secret": {
                        "username": "billing@example.com",
                        "url": "https://dashboard.stripe.com",
                        "notes": "Live key.",
                        "key_version": 1,
                        "updated_at": "2026-01-11T09:00:00Z",
                    },
                    "children": [],
                }
            ],
        }
    ],
}

TASK_HISTORY_ENTRIES = [
    {
        "id": "0192f3c4-0010-7000-8000-000000000001",
        "occurred_at": "2026-02-03T09:00:00Z",
        "actor_label": "board-tidy agent",
        "channel": "api",
        "verb": "task.moved",
        "summary": "Moved from To do to In progress.",
        "changes": [{"field": "column", "label": "column", "from": "To do", "to": "In progress"}],
        "payload": {"reference": "ATL-2"},
    }
]

TASK_HISTORY = {
    "entries": TASK_HISTORY_ENTRIES,
    "total": 1,
    "page": 1,
    "pages": 1,
    "per_page": 10,
}

DAY_REPORT = {
    "project_key": "ATL",
    "project_name": "Atlas migration",
    "day": "2026-02-03",
    "timezone": "Asia/Kolkata",
    "starts_at": "2026-02-02T18:30:00Z",
    "ends_at": "2026-02-03T18:30:00Z",
    "entry_count": 1,
    "finished": ["ATL-2"],
    "tasks": [
        {
            "reference": "ATL-2",
            "title": "Stripe webhook idempotency",
            "column": "In progress",
            "parent": None,
            "status": "active",
            "finished": True,
            "entries": TASK_HISTORY_ENTRIES,
        }
    ],
    "elsewhere": [],
    "headline": "1 change across 1 card, 1 of them finished.",
    "markdown": "# Atlas migration — Tuesday 3 February 2026\n",
}

ACTIVITY = [
    {
        "id": "0192f3c4-0009-7000-8000-000000000001",
        "occurred_at": "2026-02-03T09:00:00Z",
        "actor_label": "board-tidy agent",
        "channel": "api",
        "verb": "task.moved",
        "entity_type": "task",
        "entity_id": TASK_ID,
        "project_id": PROJECT_ID,
        "payload": {"reference": "ATL-2"},
    }
]


TIDY_ID = "0192f3c4-000b-7000-8000-000000000001"
KIT_ID = "0192f3c4-000b-7000-8000-000000000002"
TIDY_TEXT = "---\nname: board-tidy\n---\n\nMove stale cards back to triage.\n"
SKILLS = [
    {
        "id": TIDY_ID,
        "project_id": PROJECT_ID,
        "name": "board-tidy.md",
        "description": "Move stale cards back to triage.",
        "size": len(TIDY_TEXT),
        "mime": "text/markdown",
        "added_by": None,
        "created_at": "2026-02-01T09:00:00Z",
    },
    {
        "id": KIT_ID,
        "project_id": PROJECT_ID,
        "name": "release-kit.zip",
        "description": "Cut a release.",
        "size": 2048,
        "mime": "application/zip",
        "added_by": None,
        "created_at": "2026-02-01T09:00:00Z",
    },
]
KIT_FOLDER = {
    "skill": SKILLS[1],
    "folder": "release-kit",
    "files": [
        {
            "path": "SKILL.md",
            "encoding": "utf-8",
            "content": "---\nname: release-kit\n---\nRun ./cut.sh\n",
            "size": 39,
            "executable": False,
        },
        {
            "path": "cut.sh",
            "encoding": "utf-8",
            "content": "#!/bin/sh\ngit tag\n",
            "size": 18,
            "executable": True,
        },
    ],
}


MCP_TOPIC_ID = "0192f3c4-000c-7000-8000-000000000001"
GOALS_TOPIC_ID = "0192f3c4-000c-7000-8000-000000000002"
LEARNED_ID = "0192f3c4-000d-7000-8000-000000000001"
TOOLS_DOC_ID = "0192f3c4-000d-7000-8000-000000000002"


def _listing(doc_id: str, topic_id: str, title: str) -> dict[str, Any]:
    return {
        "id": doc_id,
        "topic_id": topic_id,
        "title": title,
        "position": 0,
        "author": None,
        "created_at": "2026-09-26T09:00:00Z",
        "updated_at": "2026-09-26T09:00:00Z",
    }


DOC_TREE = {
    "sections": [
        {
            "section": "product",
            "label": "Product",
            "topics": [
                {
                    "id": GOALS_TOPIC_ID,
                    "project_id": PROJECT_ID,
                    "section": "product",
                    "name": "Goals",
                    "position": 0,
                    "doc_count": 1,
                    "docs": [_listing(TOOLS_DOC_ID, GOALS_TOPIC_ID, "learned.md")],
                }
            ],
        },
        {
            "section": "engineering",
            "label": "Engineering",
            "topics": [
                {
                    "id": MCP_TOPIC_ID,
                    "project_id": PROJECT_ID,
                    "section": "engineering",
                    "name": "MCP",
                    "position": 0,
                    "doc_count": 1,
                    "docs": [_listing(LEARNED_ID, MCP_TOPIC_ID, "learned.md")],
                }
            ],
        },
    ],
    "doc_count": 2,
}

LEARNED_DOC = {
    **_listing(LEARNED_ID, MCP_TOPIC_ID, "learned.md"),
    "project_id": PROJECT_ID,
    "section": "engineering",
    "topic_name": "MCP",
    "body": "- Claude Code shows 2048 characters of the instructions.",
}

DOC_ANSWER = {
    "question": "How much of the instructions does Claude Code show?",
    "status": "ok",
    "threshold": 0.7,
    "found": {
        "doc_id": LEARNED_ID,
        "path": "Engineering / MCP / learned.md",
        "section": "Claude Code shows 2048 characters of the instructions.",
        "text": "Claude Code shows 2048 characters of the instructions.",
        "whole_doc": False,
        "relevance": 0.91,
    },
    "also": None,
    "alternatives": [],
    "reason": None,
}

DOC_PLAN = {
    "status": "planned",
    "reason": None,
    "edits": [
        {
            "kind": "add_section",
            "sure": True,
            "probability": 0.8,
            "why": "no section holds this fact",
            "facts": [0],
            "doc_id": LEARNED_ID,
            "path": "Engineering / MCP / learned.md",
            "section": None,
            "topic_id": MCP_TOPIC_ID,
            "doc_shape": "bullets",
            "related_path": None,
        }
    ],
}


def identity(scopes: list[str]) -> dict[str, Any]:
    return {
        "token_id": "0192f3c4-000a-7000-8000-000000000001",
        "label": "board-tidy agent",
        "channel": "api",
        "scopes": scopes,
    }


@dataclass
class Recorder:
    """Every request the server made."""

    requests: list[httpx.Request] = field(default_factory=list)

    def sent(self, method: str, path: str) -> httpx.Request:
        for request in self.requests:
            if request.method == method and request.url.path.endswith(path):
                return request
        raise AssertionError(f"No {method} {path} was sent. Sent: " + ", ".join(self.paths()))

    def count(self, method: str, path: str) -> int:
        """How many matching requests were sent — 0 proves one was avoided."""
        return sum(
            1
            for request in self.requests
            if request.method == method and request.url.path.endswith(path)
        )

    def body(self, method: str, path: str) -> dict[str, Any]:
        payload = json.loads(self.sent(method, path).content or b"{}")
        assert isinstance(payload, dict)
        return payload

    def paths(self) -> list[str]:
        return [f"{item.method} {item.url.path}" for item in self.requests]


def build(
    recorder: Recorder,
    *,
    scopes: list[str] | None = None,
    overrides: dict[tuple[str, str], httpx.Response] | None = None,
) -> httpx.MockTransport:
    """An async transport answering the endpoints the tools use."""
    table = overrides or {}
    granted = scopes if scopes is not None else ["read", "write"]

    def handler(request: httpx.Request) -> httpx.Response:
        recorder.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        key = (request.method, path)
        if key in table:
            return table[key]
        return _route(request, path, granted)

    return httpx.MockTransport(handler)


def page(request: httpx.Request, rows: list[dict[str, Any]]) -> httpx.Response:
    """One page of ``rows`` as the real API serves a list: ``{items, next}``.

    Honours ``after`` and ``limit`` as the server does, so a test can prove a
    lookup follows ``next`` to the end rather than stopping at the first page.
    """
    after = request.url.params.get("after")
    limit = int(request.url.params.get("limit", "50"))
    start = 0
    if after:
        start = next(index for index, row in enumerate(rows) if row["id"] == after) + 1
    shown = rows[start : start + limit]
    more = start + limit < len(rows)
    return httpx.Response(200, json={"items": shown, "next": shown[-1]["id"] if more else None})


def summary_of(task: dict[str, Any]) -> dict[str, Any]:
    """A card as a list carries it: no description, and none of a card's detail."""
    left_out = {"description", "comments", "comments_next", "subtasks"}
    return {key: value for key, value in task.items() if key not in left_out}


def _board(request: httpx.Request) -> httpx.Response:
    """``GET /projects/{ref}/tasks``: the top of every column."""
    limit = int(request.url.params.get("limit", "50"))
    stacks = []
    for column in cast(list[dict[str, Any]], COLUMNS["columns"]):
        cards = [summary_of(TASK)] if column["id"] == TASK["column_id"] else []
        shown = cards[:limit]
        stacks.append(
            {
                "column_id": column["id"],
                "total": len(cards),
                "items": shown,
                "next": shown[-1]["id"] if len(cards) > limit else None,
            }
        )
    return httpx.Response(200, json={"columns": stacks})


AGENT = {
    "id": "01900000-0000-7000-8000-0000000000a9",
    "project_id": PROJECT_ID,
    "name": "Reviewer",
    "prompt": "Comment on the diff. Change nothing.",
    "actions": ["read_files", "comment"],
    "open_task_count": 0,
    "created_at": "2026-01-01T00:00:00Z",
}


def _route(request: httpx.Request, path: str, scopes: list[str]) -> httpx.Response:
    method = request.method

    if path == "/me":
        return httpx.Response(200, json=identity(scopes))

    if path == "/projects":
        return page(request, [PROJECT])
    if path in {"/projects/ATL", f"/projects/{PROJECT_ID}"}:
        return httpx.Response(200, json=PROJECT)
    if path.endswith("/summary"):
        return httpx.Response(200, json=SUMMARY)
    if path.endswith("/columns"):
        return httpx.Response(200, json=COLUMNS)
    if path.endswith("/members"):
        return httpx.Response(200, json={"members": [ADITI, LENA, LEO]})

    if path == "/projects/ATL/agents":
        return page(request, [AGENT])

    if path.endswith("/goals") and method == "GET":
        return page(request, [GOAL])
    if path.endswith("/goals") and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(
            201, json={**GOAL, "name": body["name"], "tasks": [], "tasks_next": None}
        )
    if path in {"/goals/ATL-G1", f"/goals/{GOAL_ID}"} and method == "GET":
        return httpx.Response(200, json=GOAL)
    if path == "/goals/ATL-G1/tasks" and method == "GET":
        return page(request, [summary_of(TASK)])
    if path in {"/goals/ATL-G1", f"/goals/{GOAL_ID}"} and method == "PATCH":
        body = json.loads(request.content)
        return httpx.Response(200, json={**GOAL, **body, "tasks": [], "tasks_next": None})

    if path == "/projects/ATL/docs" and method == "GET":
        return httpx.Response(200, json=DOC_TREE)
    if path in {"/projects/ATL/docs", f"/projects/{PROJECT_ID}/docs"} and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(
            201,
            json={
                "doc": {**LEARNED_DOC, "title": body["title"], "body": body["body"]},
                "created": True,
                "filed_by": "caller" if body.get("topic_id") else "only_topic",
            },
        )
    if path == f"/docs/{LEARNED_ID}" and method == "GET":
        return httpx.Response(200, json=LEARNED_DOC)
    if path == f"/docs/{LEARNED_ID}" and method == "PATCH":
        return httpx.Response(200, json={**LEARNED_DOC, **json.loads(request.content)})
    if path == "/projects/ATL/docs/ask" and method == "POST":
        return httpx.Response(200, json=DOC_ANSWER)
    if path == "/projects/ATL/docs/place" and method == "POST":
        return httpx.Response(200, json=DOC_PLAN)

    if path.startswith("/columns/") and path.endswith("/tasks") and method == "GET":
        column_id = path.removeprefix("/columns/").removesuffix("/tasks")
        return page(request, [summary_of(TASK)] if column_id == TASK["column_id"] else [])
    if path.endswith("/tasks") and method == "GET":
        return _board(request)
    if path.endswith("/tasks") and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(201, json={**TASK, "title": body["title"]})
    if path.endswith("/history") and method == "GET":
        return httpx.Response(200, json=TASK_HISTORY)
    if path in {"/tasks/ATL-2", f"/tasks/{TASK_ID}"} and method == "PATCH":
        linked = json.loads(request.content).get("goal_id")
        return httpx.Response(
            200,
            json={
                **TASK,
                "goal_id": linked,
                "goal_reference": GOAL["reference"] if linked else None,
                "goal_name": GOAL["name"] if linked else None,
                "goal_colour": GOAL["colour"] if linked else None,
            },
        )
    if path in {"/tasks/ATL-2", f"/tasks/{TASK_ID}"}:
        return httpx.Response(200, json=TASK)
    if path in {"/tasks/ATL-2-1", f"/tasks/{SUBTASK_ID}"}:
        return httpx.Response(200, json=SUBTASK)
    if path.endswith("/subtasks") and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(201, json={**SUBTASK, "title": body["title"]})
    if path.endswith("/subtasks") and method == "GET":
        return page(request, [summary_of(SUBTASK)])
    if path.endswith("/comments") and method == "GET":
        listed = page(request, list(TIMELINE)).json()
        return httpx.Response(200, json={**listed, "total": len(TIMELINE)})
    if path.endswith("/checklist") and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(201, json={**CHECKLIST_ITEM, "title": body["title"]})
    if path.startswith("/checklist/") and method == "PATCH":
        body = json.loads(request.content)
        return httpx.Response(200, json={**CHECKLIST_ITEM, **body})
    if path.endswith("/move"):
        body = json.loads(request.content)
        return httpx.Response(200, json={**TASK, "column_id": body["column_id"]})
    if path.endswith("/finish"):
        body = json.loads(request.content)
        finished = "2026-02-02T10:00:00Z" if body["finished"] else None
        return httpx.Response(200, json={**SUBTASK, "finished_at": finished})
    if path.endswith("/status"):
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                **TASK,
                "status": body["status"],
                "waiting_on": [LENA] if body.get("waiting_on") else [],
            },
        )
    if path.endswith("/comments") and method == "POST":
        body = json.loads(request.content)
        return httpx.Response(
            201,
            json={
                "id": "0192f3c4-0008-7000-8000-000000000009",
                "task_id": TASK_ID,
                "author": None,
                "body": body["body"],
                "kind": "comment",
                "meta": {},
                "created_at": "2026-02-06T09:00:00Z",
            },
        )

    if path == "/people":
        kind = request.url.params.get("kind")
        people = [ADITI, LENA, LEO]
        if kind:
            people = [person for person in people if person["kind"] == kind]
        return page(request, people)

    if path.endswith("/tree"):
        return httpx.Response(200, json=FOLDER_TREE)
    if path == f"/folders/{NESTED_ID}/children":
        return httpx.Response(
            200,
            json={
                "folder": {
                    "id": NESTED_ID,
                    "project_id": PROJECT_ID,
                    "parent_id": CONTRACTS_ID,
                    "name": "2026",
                    "created_at": "2026-01-20T09:00:00Z",
                },
                "path": [
                    {"id": CONTRACTS_ID, "name": "Contracts"},
                    {"id": NESTED_ID, "name": "2026"},
                ],
                "folders": [],
                "items": [ITEM],
                "next": None,
            },
        )
    if path == f"/folders/{NESTED_ID}/links":
        body = json.loads(request.content)
        return httpx.Response(201, json={**ITEM, "name": body["name"], "url": body["url"]})

    if path == "/vault/nodes" and request.method == "POST":
        body = json.loads(request.content)
        secret = body.get("secret")
        made = {
            "id": f"0192f3c4-0007-7000-8000-{len(body['name']):012d}",
            "tree_id": body["tree_id"],
            "parent_id": body.get("parent_id"),
            "name": body["name"],
            "kind": body["kind"],
            "position": 0,
            "sensitivity": body.get("sensitivity") or "internal",
            "created_at": "2026-02-12T09:00:00Z",
            "updated_at": "2026-02-12T09:00:00Z",
            # As the API does: the metadata back, never the value.
            "secret": (
                None
                if secret is None
                else {
                    "username": secret.get("username"),
                    "url": secret.get("url"),
                    "notes": secret.get("notes", ""),
                    "key_version": 1,
                    "updated_at": "2026-02-12T09:00:00Z",
                }
            ),
            "children": [],
        }
        return httpx.Response(201, json=made)
    if path == f"/vault/nodes/{STRIPE_ID}" and request.method == "PATCH":
        body = json.loads(request.content)
        billing = cast(list[dict[str, Any]], VAULT_TREE_DETAIL["nodes"])[0]
        stripe = cast(list[dict[str, Any]], billing["children"])[0]
        secret = {**stripe["secret"], **body.get("secret", {})}
        secret.pop("value", None)
        return httpx.Response(
            200, json={**stripe, "name": body.get("name", stripe["name"]), "secret": secret}
        )

    if path.endswith("/vault/trees"):
        return page(request, VAULT_TREES)
    if path == f"/vault/trees/{TREE_ID}":
        return httpx.Response(200, json=VAULT_TREE_DETAIL)
    if path == f"/vault/nodes/{STRIPE_ID}/reveal":
        return httpx.Response(
            200,
            json={
                "node_id": STRIPE_ID,
                "name": "Stripe",
                "value": STRIPE_SECRET,
                "revealed_at": "2026-02-10T09:00:00Z",
            },
        )

    if path == "/projects/ATL/skills":
        return page(request, SKILLS)
    if path == f"/skills/{TIDY_ID}/download":
        return httpx.Response(200, text=TIDY_TEXT)
    if path == f"/skills/{KIT_ID}/download":
        return httpx.Response(200, content=b"PK\x03\x04\x00\xff binary")
    if path == f"/skills/{KIT_ID}/folder":
        return httpx.Response(200, json=KIT_FOLDER)

    if path == "/activity":
        return page(request, ACTIVITY)
    if path == "/projects/ATL/reports/day":
        return httpx.Response(200, json=DAY_REPORT)

    return httpx.Response(
        404,
        json={
            "error": {
                "code": "not_found",
                "message": f"No route for {method} {path} in the fake API.",
                "details": {},
            }
        },
    )
