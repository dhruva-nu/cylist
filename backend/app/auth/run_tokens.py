"""What the token of an agent running on the server may call.

It acts as whoever asked for the run, but is not theirs to use as they like:
an agent holds it, and that agent reads cards, comments and code other people
wrote. So it is fenced three ways.

* **To one project** — :attr:`Principal.project_id`, which
  :func:`app.services.projects.require_reachable` asks for every row.
* **To the routes below.** A list of what is allowed rather than of what is
  not, so a route added tomorrow is closed to it until somebody opens it. Left
  out on purpose: the vault, people, tokens and hooks; putting agents on cards
  or sending a workflow on, which would be approving its own work; and
  answering a prompt, which is how a person answers *it*.
* **In time** — it expires with its run, see :func:`app.services.tokens.wind_down`.

Inside that it can do what a card's work takes. What the *agent* may do of it
without asking is narrower still, and its runner decides that.
"""

from __future__ import annotations

from starlette.requests import HTTPConnection

SOCKET = "SOCKET"
"""The method, for a route that is a WebSocket."""

_READS = (
    "/activity",
    "/me",
    "/projects",
    "/projects/{project_ref}",
    "/projects/{project_ref}/agents",
    "/projects/{project_ref}/columns",
    "/projects/{project_ref}/docs",
    "/projects/{project_ref}/goals",
    "/projects/{project_ref}/items",
    "/projects/{project_ref}/members",
    "/projects/{project_ref}/reports/day",
    "/projects/{project_ref}/skills",
    "/projects/{project_ref}/summary",
    "/projects/{project_ref}/tasks",
    "/projects/{project_ref}/templates",
    "/projects/{project_ref}/tree",
    "/columns/{column_id}/tasks",
    "/docs/{doc_id}",
    "/folders/{folder_id}/children",
    "/goals/{goal_ref}",
    "/goals/{goal_ref}/tasks",
    "/images/{image_id}",
    "/items/{item_id}",
    "/items/{item_id}/download",
    "/skills/{skill_id}",
    "/skills/{skill_id}/download",
    "/skills/{skill_id}/folder",
    "/tasks/{task_ref}",
    "/tasks/{task_ref}/agent-feed",
    "/tasks/{task_ref}/agent-flows",
    "/tasks/{task_ref}/agent-prompts",
    "/tasks/{task_ref}/agent-prompts/{prompt_id}",
    "/tasks/{task_ref}/agent-runs",
    "/tasks/{task_ref}/agent-sessions",
    "/tasks/{task_ref}/comments",
    "/tasks/{task_ref}/history",
    "/tasks/{task_ref}/subtasks",
)

_WRITES = (
    ("PATCH", "/checklist/{item_id}"),
    ("PATCH", "/docs/{doc_id}"),
    ("PATCH", "/goals/{goal_ref}"),
    ("PATCH", "/tasks/{task_ref}"),
    ("POST", "/agent-runs/{run_id}/beat"),
    ("POST", "/agent-runs/{run_id}/finish"),
    ("POST", "/folders/{folder_id}/links"),
    ("POST", "/projects/{project_ref}/docs"),
    ("POST", "/projects/{project_ref}/docs/ask"),
    ("POST", "/projects/{project_ref}/docs/place"),
    ("POST", "/projects/{project_ref}/goals"),
    ("POST", "/projects/{project_ref}/images"),
    ("POST", "/projects/{project_ref}/tasks"),
    ("POST", "/tasks/{task_ref}/agent-prompts"),
    ("POST", "/tasks/{task_ref}/agent-prompts/{prompt_id}/withdraw"),
    ("POST", "/tasks/{task_ref}/checklist"),
    ("POST", "/tasks/{task_ref}/comments"),
    ("POST", "/tasks/{task_ref}/finish"),
    ("POST", "/tasks/{task_ref}/move"),
    ("POST", "/tasks/{task_ref}/status"),
    ("POST", "/tasks/{task_ref}/sub-status"),
    ("POST", "/tasks/{task_ref}/subtasks"),
    ("PUT", "/tasks/{task_ref}/agent-sessions/{client_session_id}"),
    (SOCKET, "/agent-sessions/{client_session_id}/ws"),
)

ALLOWED = frozenset(("GET", path) for path in _READS) | frozenset(_WRITES)


def allows(connection: HTTPConnection) -> bool:
    """Whether a run's token may make this request."""
    scope = connection.scope
    method = SOCKET if scope["type"] == "websocket" else scope["method"]
    # FastAPI reports a WebSocket's route with the API's prefix and an HTTP one's without.
    path = getattr(scope.get("route"), "path", "").removeprefix("/api/v1")
    return (method, path) in ALLOWED
