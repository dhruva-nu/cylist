"""Voice control (CYLIST-G14): start a voice session for the person signed in.

Voqalize carries the microphone, the speech and the voice; the brain in
``voice/`` decides what was asked; and the page does it, through the same API
calls it already makes, as whoever is signed in. So this route is the only
place the server touches voice, and all it does is ask Voqalize for a session
and hand the answer back unread.

What goes to Voqalize is decided here, not by the page: the person's id and the
keys and names of the projects they are on, which is what the brain needs to
turn "open the goals on Cylist" into an address. Identifiers only — ``init`` is
stored on Voqalize's session record. Recording is always off.

The ``sk_`` key never leaves this process. The page gets the connect params,
whose session token is good for one session and expires in minutes.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.config import Settings
from app.core.errors import AppError, NotFoundError
from app.db import SessionDependency
from app.models.project import Project
from app.services.projects import reachable_ids

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["voice"])

PROJECTS_IN_INIT = 50
"""How many projects the brain is told about. A person on more than this can
still go anywhere by clicking; the brain simply cannot name the rest."""

CONNECT_TIMEOUT_SECONDS = 15.0

transport: httpx.AsyncBaseTransport | None = None
"""The network, or a test's stand-in for Voqalize."""


class VoiceStatus(BaseModel):
    enabled: bool


class VoiceUnavailableError(AppError):
    """Voqalize would not start a session."""

    status_code = status.HTTP_502_BAD_GATEWAY
    code = "voice_unavailable"


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.get("", response_model=VoiceStatus, summary="Whether voice control is on here")
async def voice_status(
    request: Request,
    _principal: Principal = Depends(require(Scope.READ)),
) -> VoiceStatus:
    """Whether this deployment has a voice agent, so the page knows to show a mic."""
    return VoiceStatus(enabled=_settings(request).voice_enabled)


async def _projects(session: AsyncSession, principal: Principal) -> list[dict[str, str]]:
    statement = (
        select(Project.key, Project.name)
        .where(Project.archived_at.is_(None))
        .order_by(Project.created_at.desc())
        .limit(PROJECTS_IN_INIT)
    )
    reachable = await reachable_ids(session, principal)
    if reachable is not None:
        statement = statement.where(Project.id.in_(reachable))
    rows = (await session.execute(statement)).all()
    return [{"key": key, "name": name} for key, name in rows]


@router.post(
    "/session",
    summary="Start a voice session",
    responses={404: {"description": "Voice is off on this deployment"}},
)
async def start_session(
    request: Request,
    principal: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> JSONResponse:
    """Ask Voqalize for a session for the caller and return its connect params,
    unread, for the page to hand to its voice client."""
    settings = _settings(request)
    if not settings.voice_enabled:
        raise NotFoundError("Voice control is not set up on this deployment.")

    body: dict[str, Any] = {
        "agent_id": settings.voqalize_agent_id.strip(),
        "config": {"record": False},
        "init": {
            "person_id": str(principal.person_id) if principal.person_id else None,
            "projects": await _projects(session, principal),
        },
    }
    url = settings.voqalize_signal_url.rstrip("/") + "/api/v1/sessions.connect"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=CONNECT_TIMEOUT_SECONDS) as http:
            answer = await http.post(
                url,
                headers={"Authorization": f"Bearer {settings.voqalize_api_key.strip()}"},
                json=body,
            )
    except httpx.HTTPError as exc:
        logger.warning("voice: sessions.connect unreachable: %s", type(exc).__name__)
        message = "Voice is unreachable right now. Try again in a minute."
        raise VoiceUnavailableError(message) from exc

    if answer.status_code != status.HTTP_200_OK:
        code, correlation = _refusal(answer)
        logger.warning(
            "voice: sessions.connect refused with %s %s (correlation %s)",
            answer.status_code,
            code,
            correlation,
        )
        raise VoiceUnavailableError(
            "Voice could not start a session.",
            details={"voqalize_status": answer.status_code, "voqalize_code": code},
        )
    return JSONResponse(answer.json())


def _refusal(answer: httpx.Response) -> tuple[str, str]:
    """Voqalize's error code and correlation id, for the log. Never the body
    whole: it is theirs to word, and it may quote what was sent."""
    try:
        data = answer.json()
    except ValueError:
        return "unparseable", ""
    error = data.get("error") if isinstance(data, dict) else None
    code = error.get("code", "") if isinstance(error, dict) else ""
    correlation = data.get("correlation_id", "") if isinstance(data, dict) else ""
    return str(code), str(correlation)
