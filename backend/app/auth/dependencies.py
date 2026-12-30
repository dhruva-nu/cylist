"""Authentication and authorisation dependencies.

A request authenticates with either

* ``Authorization: Bearer cyl_…`` — scripts, the CLI, MCP servers, or
* the ``cylist_session`` HttpOnly cookie — the browser.

Both resolve to a row in ``api_token``, so there is one lookup path and one
place where revocation and expiry are enforced — and one place that answers
*who* the caller is, since every credential names the person it acts as.

Everything here reads a :class:`~starlette.requests.HTTPConnection` rather
than a ``Request``, because a WebSocket is not one. FastAPI fills a
``Request``-annotated parameter only on an http scope; on a websocket scope
it fills a ``WebSocket``-annotated one instead and leaves the ``Request``
unset, which fails at call time rather than at import. ``HTTPConnection`` is
the base of both and carries everything this module wants — headers, cookies
and a path to log.

:func:`current_principal` is the dependency HTTP routes use.
:func:`resolve_principal` is the same work without the dependency wiring, for
callers that hold their own session — a realtime handler must, because
:data:`~app.db.SessionDependency` would pin one database connection for the
whole life of a socket.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from app.auth import run_tokens
from app.auth.principal import Principal
from app.auth.scopes import Scope, parse_scopes
from app.auth.tokens import hash_token, looks_like_token
from app.config import SESSION_COOKIE as SESSION_COOKIE  # re-exported; it lived here
from app.config import settings_of
from app.core.clock import now
from app.core.errors import ForbiddenError, Reason, UnauthorizedError
from app.core.metrics import live
from app.db import SessionDependency
from app.models.activity import Channel
from app.models.api_token import ApiToken, TokenKind
from app.models.task import Task
from app.models.team_agent import AgentRun

logger = logging.getLogger(__name__)


_LAST_USED_RESOLUTION = timedelta(minutes=1)
"""``last_used_at`` is only refreshed once per minute per token, so a busy
client does not turn every read into a write."""

_BEARER = "bearer "
"""The ``Authorization`` scheme a token arrives under, lowercased: the scheme
is case-insensitive, so the header is compared lowercased too."""


def _presented_credential(connection: HTTPConnection) -> tuple[str, Channel] | None:
    """Extract the credential and note which door it came through."""
    header = connection.headers.get("Authorization")
    if header and header.lower().startswith(_BEARER):
        return header[len(_BEARER) :].strip(), Channel.API

    # Only this deployment's own cookie: a dev slot shares its host with
    # staging and the other slots, and the browser sends it all of theirs.
    settings = settings_of(connection)
    cookie = connection.cookies.get(settings.session_cookie_name)
    if cookie:
        return cookie, Channel.WEB

    return None


async def current_principal(
    request: Request,
    session: AsyncSession = SessionDependency,
) -> Principal:
    """Resolve the caller of an HTTP request, or raise.

    The dependency HTTP routes depend on. A realtime handler cannot use it —
    see the module note — and calls :func:`resolve_principal` instead.
    """
    return await resolve_principal(request, session)


async def resolve_principal(
    connection: HTTPConnection,
    session: AsyncSession,
) -> Principal:
    """Resolve the caller, or raise :class:`UnauthorizedError`.

    The error message is intentionally identical for "no credential",
    "unknown credential" and "revoked credential" so it cannot be used to
    confirm that a particular token exists.
    """
    presented = _presented_credential(connection)
    if presented is None:
        _refused(connection, "no credential presented")
        raise UnauthorizedError("Sign in or present an API token to use this endpoint.")

    plaintext, channel = presented
    if not looks_like_token(plaintext):
        _refused(connection, "malformed credential", channel=channel.value)
        raise UnauthorizedError("That credential is not valid.")

    token = await session.scalar(
        select(ApiToken).where(ApiToken.token_hash == hash_token(plaintext))
    )
    if token is None:
        _refused(connection, "unknown credential", channel=channel.value)
        raise UnauthorizedError("That credential is not valid.")
    if token.person is not None and token.person.is_archived:
        # Archiving is how somebody leaves. Checked here rather than only at
        # login because the credential they were holding when they left keeps
        # working otherwise — a session cookie lasts a month by default, and
        # an API token does not expire at all. Revocation on archive is the
        # other half of this and runs first; this is what catches the token
        # minted between the two, and any that revocation missed.
        _refused(
            connection,
            "credential belongs to an archived person",
            channel=channel.value,
            token_id=str(token.id),
            person_id=str(token.person_id),
        )
        raise UnauthorizedError("That credential is not valid.")
    if not token.is_usable:
        # Worth separating from "unknown" in the log even though the client is
        # told the same thing: a revoked or expired token is a caller who used
        # to be legitimate and now needs a new one — an operational problem —
        # whereas an unknown one is somebody guessing.
        _refused(
            connection,
            "revoked or expired credential",
            channel=channel.value,
            token_id=str(token.id),
        )
        raise UnauthorizedError("That credential is not valid.")

    project_id = None
    if token.run_id is not None:
        if not run_tokens.allows(connection):
            _refused(connection, "not open to an agent run", token_id=str(token.id))
            raise ForbiddenError("An agent running on the server cannot do that.")
        project_id = await session.scalar(
            select(Task.project_id)
            .join(AgentRun, AgentRun.task_id == Task.id)
            .where(AgentRun.id == token.run_id)
        )

    timestamp = now()
    if token.last_used_at is None or timestamp - token.last_used_at > _LAST_USED_RESOLUTION:
        token.last_used_at = timestamp

    return Principal(
        token_id=token.id,
        person_id=token.person_id,
        # The person's own name, when there is one, because this is what the
        # audit trail is stamped with and "Aditi K" is what a feed should say
        # rather than "Web session". A token minted for an agent keeps its own
        # label — "board bot" is the useful half of "Aditi K's board bot", and
        # the person is on the row beside it either way.
        label=(
            token.person.name
            if token.kind is TokenKind.SESSION and token.person is not None
            else token.name
        ),
        scopes=parse_scopes(token.scopes),
        channel=Channel.WEB if token.kind is TokenKind.SESSION else channel,
        run_id=token.run_id,
        project_id=project_id,
    )


def require(*scopes: Scope) -> Callable[[Principal], Awaitable[Principal]]:
    """Build a dependency that admits only principals holding every scope.

    Usage::

        @router.post("/tasks", dependencies=[Depends(require(Scope.WRITE))])
    """
    required = frozenset(scopes)

    async def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        missing = principal.missing(required)
        if missing:
            live().auth_refusals["missing_scope"] += 1
            logger.warning(
                "Token lacks the scopes for this endpoint",
                extra={
                    "context": {
                        "token_id": str(principal.token_id),
                        "missing_scopes": sorted(scope.value for scope in missing),
                    }
                },
            )
            raise ForbiddenError(
                "This token is not allowed to perform that action.",
                details={"missing_scopes": sorted(scope.value for scope in missing)},
                reason=Reason.MISSING_SCOPES,
            )
        return principal

    return dependency


def _refused(connection: HTTPConnection, reason: str, **context: object) -> None:
    """Note an authentication failure, and why it really failed.

    The client is told the same thing whichever of these happened, so that a
    caller cannot use the error to discover whether a token exists. The log is
    not subject to that constraint — it is read by whoever runs the server,
    who is entitled to know — and without the distinction a support question
    about a token that "stopped working" is unanswerable.

    Note what is absent: the credential itself, and its hash, which is the
    very string the database is searched by. Neither belongs in a file that
    gets pasted into bug reports.
    """
    live().auth_refusals[reason.replace(" ", "_")] += 1
    logger.warning(
        "Authentication refused: %s",
        reason,
        extra={"context": {"path": connection.url.path, **context}},
    )
