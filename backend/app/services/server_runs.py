"""Running team agents on our own servers.

This process never starts a container. It keeps what one needs — the project's
repository, each person's own key and any the project shares — and hands a queued run, with both, to
the **dispatcher**: a small separate program that may start containers and does
nothing else. So the application that faces the internet holds no access to the
cluster, and the program that has it faces nobody.

A run is checked twice. When a person asks for it, so that what is missing is
said to them (:func:`require_ready`); and when it is handed over, because by
then the key may be gone or the person off the project (:func:`claim`). One
that can no longer start is failed with the reason rather than left waiting.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.clock import now
from app.core.crypto import (
    AGENT_CREDENTIAL_DOMAIN,
    REPO_TOKEN_DOMAIN,
    SecretUnreadableError,
    VaultCipher,
)
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
from app.core.ids import uuid7
from app.db import flush_or_refuse
from app.models.activity import Channel
from app.models.api_token import TokenKind
from app.models.person import Person
from app.models.project import Project
from app.models.server_run import HINT_LENGTH, AgentCredential, ProjectServer
from app.models.task import Task
from app.models.team_agent import OPEN_STATES, AgentRun, AgentRunState, RunPlace, TeamAgent
from app.services import agent_progress, projects, tokens
from app.services.commands.server_runs import AgentCredentialSave, ProjectServerSave
from app.services.paging import PageRequest, Window, keyset

HARNESSES = ("claude", "codex")
"""What the server can play, in the order an agent that takes any is given one."""

RUN_SCOPES = (Scope.READ, Scope.WRITE)

TOKEN_MARGIN = timedelta(minutes=15)
"""How long a run's token outlasts its time limit: for the container to start
before, and to report after."""

_CLAIMING = 0x63796C72756E
"""The advisory lock a claim holds, so two at once cannot both take the last slot."""


# --- A project's server ----------------------------------------------------------


async def server_of(session: AsyncSession, project_id: UUID) -> ProjectServer | None:
    return await session.get(ProjectServer, project_id)


async def save_server(
    session: AsyncSession,
    cipher: VaultCipher,
    project: Project,
    data: ProjectServerSave,
    *,
    available: bool,
) -> ProjectServer:
    """Say where a project's agents work, and switch running them here on or off.

    Raises:
        ConflictError: if it is switched on where no dispatcher is set up.
        UnprocessableRequestError: if there is no token for this repository. One
            saved for another is not sent to a new one.
    """
    if data.enabled and not available:
        raise ConflictError(
            "This Cylist is not set up to run agents on its server.",
            reason=Reason.SERVER_RUNS_OFF,
        )
    server = await server_of(session, project.id)
    if data.repo_token is None and (server is None or server.repo_url != data.repo_url):
        raise UnprocessableRequestError("Give a token for this repository.")
    if server is None:
        server = ProjectServer(project_id=project.id)
        session.add(server)
    server.enabled = data.enabled
    server.repo_url = data.repo_url
    server.base_branch = data.base_branch
    if data.repo_token is not None:
        token = data.repo_token.get_secret_value().strip()
        server.token_ciphertext = cipher.seal(token, node_id=project.id, domain=REPO_TOKEN_DOMAIN)
        server.token_hint = token[-HINT_LENGTH:]
        server.key_version = cipher.version
    await flush_or_refuse(
        session,
        ConflictError(
            "Somebody else saved this at the same moment. Look at it again.",
            reason=Reason.CHANGED_CONCURRENTLY,
        ),
    )
    await session.refresh(server)
    return server


async def forget_server(session: AsyncSession, project: Project) -> None:
    """Forget the repository and its token. What is waiting fails when its turn comes."""
    server = await server_of(session, project.id)
    if server is None:
        raise NotFoundError("This project has no server set up.")
    await session.delete(server)
    await session.flush()


async def list_open(session: AsyncSession, project: Project, page: PageRequest) -> Window[AgentRun]:
    """The project's runs waiting for the server or on it, newest first."""
    return await keyset(
        session,
        select(AgentRun)
        .join(Task, Task.id == AgentRun.task_id)
        .where(
            Task.project_id == project.id,
            AgentRun.place == RunPlace.SERVER,
            AgentRun.state.in_(OPEN_STATES),
        ),
        keys=(AgentRun.created_at, AgentRun.id),
        page=page,
        descending=True,
    )


# --- Keys ------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyOwner:
    """Whose key it is: one person's own, or a project's, shared with its members."""

    person_id: UUID | None = None
    project_id: UUID | None = None


async def list_credentials(session: AsyncSession, owner: KeyOwner) -> list[AgentCredential]:
    return list(
        await session.scalars(
            select(AgentCredential).where(*_owned_by(owner)).order_by(AgentCredential.harness)
        )
    )


async def save_credential(
    session: AsyncSession,
    cipher: VaultCipher,
    owner: KeyOwner,
    harness: str,
    data: AgentCredentialSave,
) -> AgentCredential:
    """Keep a key for one harness, in place of any its owner had."""
    key = data.api_key.get_secret_value().strip()
    _require_api_key(harness, key)
    credential = await _credential(session, owner, harness)
    if credential is None:
        credential = AgentCredential(
            id=uuid7(), person_id=owner.person_id, project_id=owner.project_id, harness=harness
        )
        session.add(credential)
    credential.secret_ciphertext = cipher.seal(
        key, node_id=credential.id, domain=AGENT_CREDENTIAL_DOMAIN
    )
    credential.secret_hint = key[-HINT_LENGTH:]
    credential.key_version = cipher.version
    await flush_or_refuse(
        session,
        ConflictError(
            "This key was saved at the same moment somewhere else. Look at it again.",
            reason=Reason.CHANGED_CONCURRENTLY,
        ),
    )
    await session.refresh(credential)
    return credential


async def forget_credential(session: AsyncSession, owner: KeyOwner, harness: str) -> None:
    credential = await _credential(session, owner, harness)
    if credential is None:
        raise NotFoundError(f"There is no key for {harness}.")
    await session.delete(credential)
    await session.flush()


def somebody_in_a_browser(principal: Principal) -> UUID:
    """Who is changing a key. Not over the API: a token there is an agent's, and one
    that could swap a key could have the work billed or read elsewhere."""
    if principal.person_id is None or principal.channel is not Channel.WEB:
        raise ForbiddenError("Only a person signed in to the web app can change agent keys.")
    return principal.person_id


def _require_api_key(harness: str, key: str) -> None:
    if harness not in HARNESSES:
        raise _unsupported(harness)
    if harness == "claude":
        # A subscription's token looks like a key and works like one, but
        # Anthropic does not let other products hold it for people.
        if key.startswith("sk-ant-oat"):
            raise UnprocessableRequestError(
                "That is a Claude subscription's token, which cannot be used on the server. "
                "Give an API key from the Claude Console, or run `cylist runner` on your "
                "own machine to use your subscription."
            )
        sound = key.startswith("sk-ant-")
    else:
        sound = key.startswith("sk-") and not key.startswith("sk-ant-")
    if not sound or any(character.isspace() for character in key):
        raise UnprocessableRequestError(f"That does not look like an API key for {harness}.")


async def _credential(
    session: AsyncSession, owner: KeyOwner, harness: str
) -> AgentCredential | None:
    found: AgentCredential | None = await session.scalar(
        select(AgentCredential).where(*_owned_by(owner), AgentCredential.harness == harness)
    )
    return found


def _owned_by(owner: KeyOwner) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    return (
        AgentCredential.person_id.is_not_distinct_from(owner.person_id),
        AgentCredential.project_id.is_not_distinct_from(owner.project_id),
    )


# --- Whether a run can start ---------------------------------------------------------


async def require_ready(
    session: AsyncSession, project_id: UUID, person_id: UUID | None, agents: Iterable[TeamAgent]
) -> None:
    """Refuse to queue on the server what could not start there.

    Raises:
        ConflictError: ``server_runs_off`` or ``agent_key_missing``.
        UnprocessableRequestError: if an agent needs a harness the server has not.
    """
    await _require_on(session, project_id)
    if person_id is None:
        raise ForbiddenError(
            "A run on the server is asked for by a person, and you are nobody yet."
        )
    held = await _held(session, project_id, person_id)
    for agent in agents:
        _key_for(agent, held)


async def _require_on(session: AsyncSession, project_id: UUID) -> ProjectServer:
    server = await server_of(session, project_id)
    if server is None or not server.enabled:
        raise ConflictError(
            "Running agents on the server is off for this project. An admin can turn it on "
            "under Agents, Server.",
            reason=Reason.SERVER_RUNS_OFF,
        )
    return server


async def _held(session: AsyncSession, project_id: UUID, person_id: UUID) -> list[AgentCredential]:
    """The keys a person's runs may use on a project: their own, then its shared ones."""
    return [
        *await list_credentials(session, KeyOwner(person_id=person_id)),
        *await list_credentials(session, KeyOwner(project_id=project_id)),
    ]


def _key_for(agent: TeamAgent, held: Sequence[AgentCredential]) -> AgentCredential:
    if agent.harness is not None and agent.harness not in HARNESSES:
        raise _unsupported(agent.harness)
    wanted = HARNESSES if agent.harness is None else (agent.harness,)
    for credential in held:
        if credential.harness in wanted:
            return credential
    raise ConflictError(
        f"{agent.name} needs an API key for {' or '.join(wanted)}. Add your own under Agents, "
        "Server, or ask a project admin to share one.",
        details={"harnesses": list(wanted)},
        reason=Reason.AGENT_KEY_MISSING,
    )


def _unsupported(harness: str) -> UnprocessableRequestError:
    return UnprocessableRequestError(
        f"The server cannot run {harness}. It runs {' and '.join(HARNESSES)}.",
        details={"harnesses": list(HARNESSES)},
    )


# --- The dispatcher --------------------------------------------------------------------


@dataclass(frozen=True)
class ServerJob:
    """One run handed over to be started, with everything its container needs.

    The secrets are for different hands: the agent gets ``api_key`` and
    ``run_token``; ``repo_token`` is for the steps before and after it."""

    run: AgentRun
    agent: TeamAgent
    api_key: str
    run_token: str
    repo_url: str
    base_branch: str
    repo_token: str


async def claim(
    session: AsyncSession, cipher: VaultCipher, *, slots: int, limit: timedelta
) -> ServerJob | None:
    """Hand over the oldest run waiting for the server, if there is room for it.

    Settles at most one card's run a call. A run that turns out unable to start
    is failed and nothing is handed over; the dispatcher asks again in a moment.
    """
    await session.execute(select(func.pg_advisory_xact_lock(_CLAIMING)))
    if await _fail_a_silent_one(session):
        return None
    running = select(func.count()).where(
        AgentRun.place == RunPlace.SERVER, AgentRun.state == AgentRunState.RUNNING
    )
    if (await session.scalar(running) or 0) >= slots:
        return None
    run = await session.scalar(
        select(AgentRun)
        .where(AgentRun.place == RunPlace.SERVER, AgentRun.state == AgentRunState.QUEUED)
        .order_by(AgentRun.created_at, AgentRun.id)
        .limit(1)
    )
    if run is None:
        return None
    await agent_progress.lock_card(session, run.task_id)
    await agent_progress.lock_run(session, run)
    if run.state is not AgentRunState.QUEUED:
        return None
    try:
        return await _start(session, cipher, run, limit)
    except (
        ConflictError,
        ForbiddenError,
        SecretUnreadableError,
        UnprocessableRequestError,
    ) as refusal:
        await _fail(session, run, refusal.message)
        return None


async def _start(
    session: AsyncSession, cipher: VaultCipher, run: AgentRun, limit: timedelta
) -> ServerJob:
    project_id = run.task.project_id
    server = await _require_on(session, project_id)
    person = await session.get(Person, run.requested_by) if run.requested_by else None
    if (
        person is None
        or person.is_archived
        or not await projects.is_member(session, project_id, person.id)
    ):
        raise ForbiddenError("Whoever asked for this is no longer on the project.")
    if run.agent is None:
        raise ConflictError(f"{run.agent_name} has been deleted.")
    key = _key_for(run.agent, await _held(session, project_id, person.id))
    api_key = cipher.open(
        key.secret_ciphertext,
        node_id=key.id,
        key_version=key.key_version,
        domain=AGENT_CREDENTIAL_DOMAIN,
    )
    repo_token = cipher.open(
        server.token_ciphertext,
        node_id=project_id,
        key_version=server.key_version,
        domain=REPO_TOKEN_DOMAIN,
    )
    _, run_token = await tokens.issue(
        session,
        name=f"{run.agent_name} on the server",
        kind=TokenKind.API,
        scopes=RUN_SCOPES,
        person_id=person.id,
        ttl=limit + TOKEN_MARGIN,
        run_id=run.id,
    )
    run.state = AgentRunState.RUNNING
    run.claimed_by = person.id
    run.harness = key.harness
    run.started_at = run.beat_at = now()
    await session.flush()
    await session.refresh(run)
    return ServerJob(
        run=run,
        agent=run.agent,
        api_key=api_key,
        run_token=run_token,
        repo_url=server.repo_url,
        base_branch=server.base_branch,
        repo_token=repo_token,
    )


async def beat(session: AsyncSession, run_id: UUID) -> AgentRun:
    """The dispatcher vouches for a container still starting. The answer's state
    says whether to go on with it."""
    run = await _server_run(session, run_id)
    if run.state is AgentRunState.RUNNING:
        run.beat_at = now()
        await session.flush()
        await session.refresh(run)
    return run


async def fail(session: AsyncSession, run_id: UUID, error: str) -> AgentRun:
    """The container never started, or died without a word. One whose agent had
    already said how it went is left as it said."""
    run = await _server_run(session, run_id)
    await agent_progress.lock_card(session, run.task_id)
    await agent_progress.lock_run(session, run)
    if run.state is AgentRunState.RUNNING:
        await _fail(session, run, error)
        await session.refresh(run)
    return run


async def _server_run(session: AsyncSession, run_id: UUID) -> AgentRun:
    run = await session.get(AgentRun, run_id)
    if run is None or run.place is not RunPlace.SERVER:
        raise NotFoundError("No such run on the server.", details={"run_id": str(run_id)})
    return run


async def _fail_a_silent_one(session: AsyncSession) -> bool:
    """Fail the silent runs of one project, or a container that vanished would
    hold its slot until somebody next queued something there."""
    found = (
        await session.execute(
            select(Task.project_id, AgentRun.requested_by)
            .join(AgentRun, AgentRun.task_id == Task.id)
            .where(
                AgentRun.place == RunPlace.SERVER,
                AgentRun.state == AgentRunState.RUNNING,
                AgentRun.beat_at < now() - agent_progress.SILENT_AFTER,
            )
            .limit(1)
        )
    ).first()
    if found is None:
        return False
    await agent_progress.fail_silent(session, _as(found.requested_by), found.project_id)
    return True


async def _fail(session: AsyncSession, run: AgentRun, error: str) -> None:
    run.state = AgentRunState.FAILED
    run.error = error[:2000]
    run.finished_at = now()
    await session.flush()
    await agent_progress.run_ended(session, _as(run.requested_by), run)


def _as(person_id: UUID | None) -> Principal:
    """Who the trail says it was: the server, for whoever asked."""
    return Principal(
        token_id=None,
        person_id=person_id,
        label="Server",
        scopes=frozenset(),
        channel=Channel.API,
    )
