"""HTTP routers.

Routers translate between HTTP and the service layer. Business rules live in
:mod:`app.services` so that a future in-process MCP server can call them
without going through HTTP.
"""

from fastapi import APIRouter

from app.realtime import routes as realtime
from app.routers import (
    activity,
    agent_flows,
    agent_sessions,
    agents,
    auth,
    columns,
    devices,
    docs,
    feature_flags,
    files,
    goals,
    health,
    hooks,
    images,
    meetings,
    people,
    permissions,
    projects,
    reports,
    roles,
    server_runs,
    setup,
    tasks,
    team_agents,
    templates,
    today,
    tokens,
    vault,
    voice,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(setup.router)
api_router.include_router(auth.router)
# Its own sign-in, and one read for everybody (CYLIST-219).
api_router.include_router(feature_flags.router)
api_router.include_router(tokens.router)
api_router.include_router(devices.router)
api_router.include_router(projects.router)
# Registered after `projects` so `/projects/{project_ref}/vault/trees` resolves
# against the same `{project_ref}` the rest of that prefix uses.
api_router.include_router(vault.project_router)
api_router.include_router(reports.router)
api_router.include_router(today.router)
# After `projects` too: every role path hangs off the same `{project_ref}`.
api_router.include_router(roles.router)
# After `roles`, whose `resolved_role` and admin gate the permission grid uses.
api_router.include_router(permissions.router)
api_router.include_router(vault.router)
api_router.include_router(people.router)
api_router.include_router(columns.router)
# After `columns`, whose columns a template's stages name.
api_router.include_router(templates.router)
# After `templates` and `columns`, whose rows a hook's filters name.
api_router.include_router(hooks.router)
api_router.include_router(tasks.router)
api_router.include_router(images.router)
# After `tasks`, whose cards a meeting's changes are written to.
api_router.include_router(meetings.router)
# After `tasks`, whose cards a goal's page lists and whose `_read` it borrows.
api_router.include_router(goals.router)
# After `tasks` too, for the same `resolved_task` every task path shares.
api_router.include_router(agent_sessions.router)
api_router.include_router(files.router)
api_router.include_router(docs.router)
# After `files`, whose blob store and `clean_name` a skill upload shares.
api_router.include_router(agents.router)
api_router.include_router(voice.router)
# After `tasks`, whose cards an agent is put on.
api_router.include_router(team_agents.router)
api_router.include_router(agent_flows.router)
api_router.include_router(server_runs.router)
api_router.include_router(activity.router)
# The sockets. Registered on the API router like everything else, so they land
# under `/api/v1` and the SPA mount — which claims "/" and is added last —
# never sees them.
api_router.include_router(realtime.router)

__all__ = ["api_router"]
