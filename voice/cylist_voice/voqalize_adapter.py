"""The Voqalize half of the brain: the only module that imports Voqalize.

What voice can do lives in :mod:`cylist_voice.core`, in Cylist's terms. This
module wraps it in Voqalize's ``Brain`` so Voqalize can call it once a user
finishes speaking, and turns each answer into an action the page runs. Leaving
Voqalize means rewriting this file and ``useVoice.ts``, and nothing else.

The brain changes nothing in Cylist and holds no Cylist credential. It sends the
page two actions, ``navigate`` and ``open_card``; the page does them as whoever
is signed in, and reports where it is with ``page_changed`` and what it could
not do with ``command_failed``.

Run it with ``uv run cylist-voice`` (see voice/README.md for the environment).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from voqalize.sdk import (
    Action,
    AppEvent,
    AppEvents,
    RTVIMessage,
    Session,
    Speech,
    SpeechStart,
    configure_logging,
    serve,
)
from voqalize.sdk.voice import needs_result_now

from cylist_voice import core

VERSION = "0.1.0"

GREETING = "Hi. Where would you like to go?"


# ─── Brain to page ──────────────────────────────────────────────────────────


class Navigate(Action, name="navigate"):
    """Open an address inside Cylist, as a link in the page would."""

    path: str


class OpenCard(Action, name="open_card"):
    """Open one card's dialog over whatever page is showing."""

    project: str
    reference: str


# ─── Page to brain ──────────────────────────────────────────────────────────


class PageChanged(AppEvent, name="page_changed"):
    """The page is now at this address (path and query, never the host)."""

    path: str


class CommandFailed(AppEvent, name="command_failed"):
    """The page could not do what it was sent."""

    command: str
    detail: str


EVENTS = AppEvents(PageChanged, CommandFailed)


# ─── Tool arguments ─────────────────────────────────────────────────────────
# One pydantic model per tool, so the same tool works on every model brain.

AreaId = Literal[core.AREA_IDS]  # type: ignore[valid-type]

PROJECT_HELP = (
    "The project's name or key, as the user said it. Empty means the project "
    "already open on screen."
)


class OpenAreaArgs(BaseModel):
    area: AreaId = Field(description="Which page to open.")
    project: str = Field(default="", description=PROJECT_HELP)


class OpenCardArgs(BaseModel):
    reference: str = Field(
        description="The card's reference: project key and number, like ATL-41 or ATL-41-2."
    )


class OpenGoalArgs(BaseModel):
    goal: str = Field(
        description="The goal's reference, like ATL-G3, or just its number on the open project."
    )


class SearchBoardArgs(BaseModel):
    query: str = Field(description="Words to filter the board's cards by.")
    project: str = Field(default="", description=PROJECT_HELP)


# ─── The brain ──────────────────────────────────────────────────────────────


class CylistVoice:
    """Cylist's tools and callbacks, mixed into one of Voqalize's model brains
    (:func:`brain_class`). One instance per session."""

    session: Session
    system_instruction: str
    desk: core.Desk
    acted: str | None

    async def on_session_start(self, session: Session) -> None:
        # Identity and projects come from the backend that started the session,
        # never from anything said in it.
        init = session.init or {}
        person = init.get("person_id")
        self.desk = core.Desk(
            projects=core.projects_from_init(init),
            person_id=person if isinstance(person, str) else None,
        )
        self.system_instruction = self.desk.prompt()
        self.acted = None

    async def greet(self, session: Session) -> str:
        return GREETING

    async def on_rtvi(self, session: Session, msg: RTVIMessage) -> None:
        match EVENTS.parse(msg):
            case PageChanged() as event:
                self.desk.page_changed(event.path)
            case CommandFailed() as event:
                self.desk.command_failed(f"{event.command}: {event.detail}")
            case _:
                pass

    def respond(self, session: Session) -> AsyncGenerator[Speech, None]:
        return self._respond(session)

    async def _respond(self, session: Session) -> AsyncGenerator[Speech, None]:
        """The model's turn, and a line of our own if it acted without a word:
        a screen that changes in silence sounds like a dropped call."""
        self.acted = None
        spoke = False
        async for event in super().respond(session):  # type: ignore[misc]
            spoke = spoke or isinstance(event, SpeechStart)
            yield event
        if not spoke and self.acted:
            async for event in self.say_line(self.acted):
                yield event

    @property
    def tools(self) -> list[Callable[..., Any]]:
        return [self.open_page, self.open_card, self.open_goal, self.search_board, self.where_am_i]

    def _carry_out(self, answer: core.Answer) -> str:
        match answer.act:
            case core.Go(path=path):
                self.session.dispatch(Navigate(path=path))
            case core.OpenCard(project=project, reference=reference):
                self.session.dispatch(OpenCard(project=project, reference=reference))
            case None:
                return answer.line
        said = answer.line.removeprefix("Done: ")
        self.acted = said[:1].upper() + said[1:]
        return answer.line

    async def open_page(self, args: OpenAreaArgs) -> str:
        """Open one of Cylist's pages: home, or a project's board, goals, docs,
        files, people, agents, roles or hooks. Say what you are opening as you call it."""
        return self._carry_out(self.desk.open_area(str(args.area), args.project))

    async def open_card(self, args: OpenCardArgs) -> str:
        """Open a card by its reference, over the page that is showing.
        Say which card you are opening as you call it."""
        return self._carry_out(self.desk.open_card(args.reference))

    async def open_goal(self, args: OpenGoalArgs) -> str:
        """Open a goal (an epic) by its reference. Say which goal as you call it."""
        return self._carry_out(self.desk.open_goal(args.goal))

    async def search_board(self, args: SearchBoardArgs) -> str:
        """Show a project's board filtered to cards matching some words."""
        return self._carry_out(self.desk.search_board(args.query, args.project))

    @needs_result_now
    async def where_am_i(self) -> str:
        """Which page and project are on screen now, and whether the last command failed."""
        return self.desk.where()


Provider = Literal["openai", "gemini"]


def brain_class(provider: Provider) -> type[Any]:
    """Cylist's brain on one model vendor's adapter. Imported lazily, so a
    deployment needs only the client library of the vendor it uses."""
    if provider == "openai":
        from voqalize.sdk.openai import OpenAIBrain

        return type("CylistOpenAIBrain", (CylistVoice, OpenAIBrain), {})
    if provider == "gemini":
        from voqalize.sdk.gemini import GeminiBrain

        return type("CylistGeminiBrain", (CylistVoice, GeminiBrain), {})
    raise ValueError(f"VOICE_LLM_PROVIDER must be openai or gemini, not {provider!r}")


def brain_factory(env: dict[str, str]) -> Callable[[], Any]:
    """A function that makes one brain per session, configured from ``env``."""
    provider = env.get("VOICE_LLM_PROVIDER", "openai").strip().lower()
    model = env.get("VOICE_LLM_MODEL", "").strip()
    reasoning = env.get("VOICE_LLM_REASONING", "").strip() or None
    cls = brain_class(provider)  # type: ignore[arg-type]

    if provider == "openai":
        from openai import AsyncOpenAI

        if not model:
            raise SystemExit("Set VOICE_LLM_MODEL to the OpenAI model the brain should use.")
        client = AsyncOpenAI()  # OPENAI_API_KEY, and OPENAI_BASE_URL if set

        def make_openai() -> Any:
            return cls(client=client, system_instruction="", model=model, reasoning=reasoning)

        return make_openai

    from google import genai
    from google.genai import types
    from voqalize.sdk.gemini import DEFAULT_MODEL, VOICE_THINKING

    gemini = genai.Client()  # GEMINI_API_KEY
    # Gemini's thinking level, minimal unless set: each model has its own floor
    # and its own level at which it reliably calls tools, so measure on a change.
    thinking = (
        types.ThinkingConfig(thinking_level=types.ThinkingLevel(reasoning.upper()))
        if reasoning
        else VOICE_THINKING
    )

    def make_gemini() -> Any:
        return cls(
            client=gemini, system_instruction="", model=model or DEFAULT_MODEL, thinking=thinking
        )

    return make_gemini


def load_env_file(path: Path) -> None:
    """Read ``KEY=value`` lines into the environment, without overriding what
    is already set. Enough for voice/.env on a laptop; a deployment sets the
    environment itself."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


async def run() -> None:
    load_env_file(Path.cwd() / ".env")
    configure_logging()
    env = dict(os.environ)
    try:
        secret = env["VOQALIZE_AGENT_SECRET"]
        cortex_url = env["VOQALIZE_CORTEX_URL"]
    except KeyError as missing:
        raise SystemExit(f"Set {missing.args[0]} (see voice/README.md).") from None
    await serve(brain_factory(env), api_key=secret, cortex_url=cortex_url, version=VERSION)


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
