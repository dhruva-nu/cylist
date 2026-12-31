"""Running team agents on our own servers: a project's switch, a person's keys,
and what the dispatcher asks.

The ``/dispatcher`` routes are for that one program and are left out of the API
document. They answer to a secret of the deployment's own rather than to a
person's token, because what they hand out is other people's keys.
"""

from __future__ import annotations

import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import guards
from app.api.deps import resolved_project, vault_cipher
from app.api.paging import PageQuery
from app.api.presenters.team_agents import run_read
from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.config import Settings, app_settings
from app.core.crypto import VaultCipher
from app.core.errors import NotFoundError, UnauthorizedError
from app.db import SessionDependency
from app.models.activity import EntityType, Verb
from app.models.project import Project
from app.models.server_run import ProjectServer
from app.schemas.common import Acknowledged
from app.schemas.server_runs import (
    AgentCredentialRead,
    AgentCredentialSave,
    ProjectServerRead,
    ProjectServerSave,
    ServerJobOffer,
    ServerJobRead,
    ServerJobRepo,
    ServerRunFailed,
)
from app.schemas.team_agents import AgentRunPage, AgentRunRead, PriorHandover, TeamAgentRead
from app.services import activity, server_runs, team_agents
from app.services.paging import PageRequest
from app.services.server_runs import KeyOwner

router = APIRouter(tags=["team agents"])

may_change_server = guards.project_admin_only("change where its agents run", Scope.WRITE)
may_share_key = guards.project_admin_only("share a key with its agents", Scope.WRITE)


def _server_read(server: ProjectServer | None, settings: Settings) -> ProjectServerRead:
    available = settings.server_runs_available
    return ProjectServerRead(
        available=available,
        enabled=available and server is not None and server.enabled,
        harnesses=list(server_runs.HARNESSES),
        repo_url=server.repo_url if server else None,
        base_branch=server.base_branch if server else None,
        token_hint=server.token_hint if server else None,
        updated_at=server.updated_at if server else None,
    )


# --- The project's switch --------------------------------------------------------


@router.get(
    "/projects/{project_ref}/server",
    response_model=ProjectServerRead,
    summary="Get where a project's agents run on the server",
)
async def get_server(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> ProjectServerRead:
    """Whether agents may run on the server, and in which repository. The token
    that pushes to it is never returned."""
    return _server_read(await server_runs.server_of(session, project.id), settings)


@router.put(
    "/projects/{project_ref}/server",
    response_model=ProjectServerRead,
    summary="Set where a project's agents run on the server",
    responses={409: {"description": "This Cylist is not set up to run agents on its server."}},
)
async def save_server(
    body: ProjectServerSave,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(may_change_server),
    cipher: VaultCipher = Depends(vault_cipher),
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> ProjectServerRead:
    """For the project's admin. Switched off, nothing new starts there; what is
    already running finishes."""
    server = await server_runs.save_server(
        session, cipher, project, body, available=settings.server_runs_available
    )
    await activity.record(
        session,
        principal,
        Verb.PROJECT_SERVER_SAVED,
        entity_type=EntityType.PROJECT,
        entity_id=project.id,
        project_id=project.id,
        payload={"enabled": server.enabled, "repo_url": server.repo_url},
    )
    return _server_read(server, settings)


@router.delete(
    "/projects/{project_ref}/server",
    response_model=Acknowledged,
    summary="Forget a project's repository and its token",
)
async def forget_server(
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(may_change_server),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    await server_runs.forget_server(session, project)
    await activity.record(
        session,
        principal,
        Verb.PROJECT_SERVER_REMOVED,
        entity_type=EntityType.PROJECT,
        entity_id=project.id,
        project_id=project.id,
        payload={},
    )
    return Acknowledged()


@router.get(
    "/projects/{project_ref}/server/runs",
    response_model=AgentRunPage,
    summary="List a project's agent runs waiting for the server or on it",
)
async def list_server_runs(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> AgentRunPage:
    """Newest first, a page at a time. One that is over is on its card."""
    found = await server_runs.list_open(session, project, page)
    return AgentRunPage(items=[run_read(run) for run in found.rows], next=found.next)


# --- A person's keys -------------------------------------------------------------


@router.get(
    "/me/agent-credentials",
    response_model=list[AgentCredentialRead],
    summary="List your own keys for running agents on the server",
)
async def list_credentials(
    principal: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> list[AgentCredentialRead]:
    """At most one for each harness, and only its last characters."""
    if principal.person_id is None:
        return []
    owner = KeyOwner(person_id=principal.person_id)
    return [
        AgentCredentialRead.model_validate(found)
        for found in await server_runs.list_credentials(session, owner)
    ]


@router.put(
    "/me/agent-credentials/{harness}",
    response_model=AgentCredentialRead,
    summary="Save your own key for running agents on the server",
)
async def save_credential(
    harness: str,
    body: AgentCredentialSave,
    principal: Principal = Depends(require(Scope.WRITE)),
    cipher: VaultCipher = Depends(vault_cipher),
    session: AsyncSession = SessionDependency,
) -> AgentCredentialRead:
    """Encrypted, never shown again, and used only for runs you ask for. Only
    from the web app: an API token cannot change it."""
    owner = KeyOwner(person_id=server_runs.somebody_in_a_browser(principal))
    found = await server_runs.save_credential(session, cipher, owner, harness, body)
    await _record_key(session, principal, Verb.PERSON_AGENT_KEY_SAVED, harness)
    return AgentCredentialRead.model_validate(found)


@router.delete(
    "/me/agent-credentials/{harness}",
    response_model=Acknowledged,
    summary="Delete your own key for running agents on the server",
)
async def forget_credential(
    harness: str,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    """An agent already running keeps the copy it started with."""
    owner = KeyOwner(person_id=server_runs.somebody_in_a_browser(principal))
    await server_runs.forget_credential(session, owner, harness)
    await _record_key(session, principal, Verb.PERSON_AGENT_KEY_REMOVED, harness)
    return Acknowledged()


async def _record_key(
    session: AsyncSession, principal: Principal, verb: Verb, harness: str
) -> None:
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.PERSON,
        entity_id=principal.person_id,
        payload={"harness": harness},
    )


# --- A project's shared keys -----------------------------------------------------


@router.get(
    "/projects/{project_ref}/agent-credentials",
    response_model=list[AgentCredentialRead],
    summary="List the keys a project shares for running agents on the server",
)
async def list_shared_credentials(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> list[AgentCredentialRead]:
    """At most one for each harness, and only its last characters."""
    owner = KeyOwner(project_id=project.id)
    return [
        AgentCredentialRead.model_validate(found)
        for found in await server_runs.list_credentials(session, owner)
    ]


@router.put(
    "/projects/{project_ref}/agent-credentials/{harness}",
    response_model=AgentCredentialRead,
    summary="Share a key with a project for running agents on the server",
)
async def save_shared_credential(
    harness: str,
    body: AgentCredentialSave,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(may_share_key),
    cipher: VaultCipher = Depends(vault_cipher),
    session: AsyncSession = SessionDependency,
) -> AgentCredentialRead:
    """For the project's admin, in the web app. Used for the runs of any member
    who has no key of their own that fits. Encrypted and never shown again."""
    server_runs.somebody_in_a_browser(principal)
    owner = KeyOwner(project_id=project.id)
    found = await server_runs.save_credential(session, cipher, owner, harness, body)
    await _record_shared_key(session, principal, Verb.PROJECT_AGENT_KEY_SAVED, project, harness)
    return AgentCredentialRead.model_validate(found)


@router.delete(
    "/projects/{project_ref}/agent-credentials/{harness}",
    response_model=Acknowledged,
    summary="Stop sharing a project's key for running agents on the server",
)
async def forget_shared_credential(
    harness: str,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(may_share_key),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    """An agent already running keeps the copy it started with."""
    server_runs.somebody_in_a_browser(principal)
    await server_runs.forget_credential(session, KeyOwner(project_id=project.id), harness)
    await _record_shared_key(session, principal, Verb.PROJECT_AGENT_KEY_REMOVED, project, harness)
    return Acknowledged()


async def _record_shared_key(
    session: AsyncSession, principal: Principal, verb: Verb, project: Project, harness: str
) -> None:
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.PROJECT,
        entity_id=project.id,
        project_id=project.id,
        payload={"harness": harness},
    )


# --- The dispatcher --------------------------------------------------------------


async def dispatcher_only(request: Request, settings: Settings = Depends(app_settings)) -> None:
    """Admit the one program holding ``CYLIST_DISPATCHER_TOKEN``."""
    if not settings.server_runs_available:
        raise NotFoundError("Not found.")
    scheme, _, presented = request.headers.get("Authorization", "").partition(" ")
    expected = settings.dispatcher_token.get_secret_value()
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        presented.strip().encode(), expected.encode()
    ):
        raise UnauthorizedError("That credential is not valid.")


dispatcher = APIRouter(
    prefix="/dispatcher", dependencies=[Depends(dispatcher_only)], include_in_schema=False
)


@dispatcher.post("/claim", response_model=ServerJobOffer)
async def claim(
    cipher: VaultCipher = Depends(vault_cipher),
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> ServerJobOffer:
    limit = settings.server_run_limit
    job = await server_runs.claim(session, cipher, slots=settings.server_run_slots, limit=limit)
    if job is None:
        return ServerJobOffer(claimed=None)
    return ServerJobOffer(
        claimed=ServerJobRead(
            run=run_read(job.run),
            agent=TeamAgentRead.model_validate(job.agent),
            handovers=[
                PriorHandover(agent_name=earlier.agent_name, handover=earlier.handover or "")
                for earlier in await team_agents.prior_handovers(session, job.run)
            ],
            project_id=job.run.task.project_id,
            api_key=job.api_key,
            run_token=job.run_token,
            repo=ServerJobRepo(url=job.repo_url, base_branch=job.base_branch, token=job.repo_token),
            time_limit_seconds=int(limit.total_seconds()),
        )
    )


@dispatcher.post("/runs/{run_id}/beat", response_model=AgentRunRead)
async def beat(run_id: UUID, session: AsyncSession = SessionDependency) -> AgentRunRead:
    return run_read(await server_runs.beat(session, run_id))


@dispatcher.post("/runs/{run_id}/fail", response_model=AgentRunRead)
async def fail(
    run_id: UUID, body: ServerRunFailed, session: AsyncSession = SessionDependency
) -> AgentRunRead:
    return run_read(await server_runs.fail(session, run_id, body.error))


router.include_router(dispatcher)
