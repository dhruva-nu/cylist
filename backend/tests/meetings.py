"""A room to hold a meeting in: a project, two people signed in, and a voice service
that is not one.

What was said reaches a meeting through :mod:`app.services.meetings.hearing`, the
way the meeting brain hands it over, and everything else goes over HTTP the way a
browser would ask. So a test here reads as what happened: somebody said something,
somebody pressed something, and this is what is on the board.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import count
from typing import Any
from uuid import UUID

from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import ALL_SCOPES, Scope
from app.core.clock import now
from app.core.errors import Reason, ServiceUnavailableError
from app.core.ids import uuid7
from app.db import Database
from app.models import Meeting, Person
from app.models.activity import Channel
from app.services.commands.meetings import (
    AssigneePart,
    BlockedPart,
    CardChange,
    ChecklistPart,
    CommentPart,
    DueDatePart,
    NewCard,
    Outcome,
    Part,
    UnblockedPart,
)
from app.services.meetings import hearing
from app.services.readmodels.meetings import MeetingVoice


@dataclass
class PretendVoice:
    """Voice sessions with no voice in them: ids handed out, and which were closed."""

    opened: list[UUID] = field(default_factory=list)
    closed: list[UUID] = field(default_factory=list)
    refusing: bool = False
    meanwhile: Any = None
    """Awaited while a session is being opened, for what happens during the wait."""

    async def open(
        self,
        database: Database,
        session: AsyncSession,
        principal: Principal,
        *,
        project_id: UUID,
        meeting_id: UUID,
        timezone: str,
    ) -> MeetingVoice:
        if self.refusing:
            raise ServiceUnavailableError(
                "Voice isn't available right now. Try again in a minute.", reason=Reason.VOICE_OFF
            )
        # As the real one must: it waits on a network, and holds no connection for it.
        await database.release(session)
        if self.meanwhile is not None:
            await self.meanwhile()
        self.opened.append(uuid7())
        return MeetingVoice(voice_session_id=self.opened[-1], connection={"token": "short-lived"})

    async def close(self, session: AsyncSession, voice_session_id: UUID) -> None:
        self.closed.append(voice_session_id)


def acting_as(person: Person, scopes: frozenset[Scope] = ALL_SCOPES) -> hearing.Acting:
    """How the brain is given the person whose voice session it is."""

    async def build(_: AsyncSession) -> Principal:
        return Principal(
            token_id=None,
            person_id=person.id,
            label=person.name,
            scopes=scopes,
            channel=Channel.WEB,
        )

    return build


@dataclass
class Room:
    """A live meeting on ``ATL``, and everybody a test needs to be in it or outside it."""

    database: Database
    voice: PretendVoice
    starter: AsyncClient
    """Signed in as whoever started it, who is also the project's admin."""
    started_by: Person
    member: AsyncClient
    """Signed in as somebody else on the project, with no role."""
    aditi: UUID
    rahul: UUID
    """On the project, with no account."""
    meeting_id: UUID
    _turns: Any = field(default_factory=count)

    # --- What is said ---

    async def say(
        self,
        text: str,
        *outcomes: Outcome,
        turn: str | None = None,
        at: datetime | None = None,
        by: hearing.Acting | None = None,
    ) -> hearing.Heard | None:
        """Somebody says something, and the brain has read these things out of it."""
        acting = by or acting_as(self.started_by)
        heard = await self.hear(text, turn=turn, at=at, by=acting)
        if heard is not None:
            await hearing.settle(self.database, acting, heard.line_id, heard.revision, outcomes)
        return heard

    async def hear(
        self,
        text: str,
        *,
        turn: str | None = None,
        at: datetime | None = None,
        by: hearing.Acting | None = None,
        through: UUID | None = None,
    ) -> hearing.Heard | None:
        """The words alone, before anything has been read out of them."""
        acting = by or acting_as(self.started_by)
        async with self.database.session() as session:
            return await hearing.record_line(
                session,
                await acting(session),
                self.meeting_id,
                voice_session_id=through or await self._heard_through(session),
                turn_key=turn or f"turn-{next(self._turns)}",
                text=text,
                heard_at=at or now(),
            )

    async def _heard_through(self, session: AsyncSession) -> UUID:
        """The voice session it is, or was last, listening through."""
        found = await session.scalar(
            select(Meeting.voice_session_id).where(Meeting.id == self.meeting_id)
        )
        assert found is not None
        return found

    async def run_by_the_member(self, title: str) -> Room:
        """A second meeting on the same board, that the other person started."""
        started = await self.member.post("/projects/ATL/meetings", json={"title": title})
        assert started.status_code == 201, started.text
        async with self.database.session() as session:
            aditi = await session.get_one(Person, self.aditi)
        return replace(
            self,
            starter=self.member,
            started_by=aditi,
            member=self.starter,
            meeting_id=UUID(started.json()["meeting"]["id"]),
        )

    # --- What is on the board ---

    async def card(self, title: str = "Look at the ingress", **fields: Any) -> str:
        """A card somebody made by hand. Returns its reference."""
        response = await self.starter.post(
            "/projects/ATL/tasks",
            json={
                "title": title,
                "description": "What done looks like.",
                "type": "chore",
                **fields,
            },
        )
        assert response.status_code == 201, response.text
        return str(response.json()["reference"])

    async def task(self, ref: str) -> dict[str, Any]:
        response = await self.starter.get(f"/tasks/{ref}")
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def task_id(self, ref: str) -> UUID:
        return UUID((await self.task(ref))["id"])

    async def change(self, ref: str, *parts: Part, quote: str | None = None) -> CardChange:
        return CardChange(task_id=await self.task_id(ref), parts=list(parts), quote=quote)

    async def history(self, ref: str) -> list[dict[str, Any]]:
        response = await self.starter.get(f"/tasks/{ref}/history")
        entries: list[dict[str, Any]] = self.body(response)["entries"]
        return entries

    # --- What the meeting shows ---

    async def meeting(self) -> dict[str, Any]:
        return self.body(await self.starter.get(f"/meetings/{self.meeting_id}"))

    async def lines(self) -> list[dict[str, Any]]:
        return self.items(await self.starter.get(f"/meetings/{self.meeting_id}/lines"))

    async def changes(self) -> list[dict[str, Any]]:
        return self.items(await self.starter.get(f"/meetings/{self.meeting_id}/changes"))

    async def questions(self) -> list[dict[str, Any]]:
        return self.items(await self.starter.get(f"/meetings/{self.meeting_id}/questions"))

    async def undo(self, change: dict[str, Any], *, by: AsyncClient | None = None) -> Response:
        return await (by or self.starter).post(f"/meeting-changes/{change['id']}/undo")

    async def put_back(self, change: dict[str, Any], *, by: AsyncClient | None = None) -> Response:
        return await (by or self.starter).post(f"/meeting-changes/{change['id']}/put-back")

    async def answer(
        self, question: dict[str, Any], *, by: AsyncClient | None = None, **body: Any
    ) -> Response:
        return await (by or self.starter).post(
            f"/meeting-questions/{question['id']}/answer", json=body
        )

    @staticmethod
    def body(response: Response) -> dict[str, Any]:
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    @classmethod
    def items(cls, response: Response) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = cls.body(response)["items"]
        return found


def comment(text: str) -> CommentPart:
    return CommentPart(text=text)


def checklist(title: str) -> ChecklistPart:
    return ChecklistPart(title=title)


def due(day: str) -> DueDatePart:
    return DueDatePart.model_validate({"due_date": day})


def assign(person_id: UUID) -> AssigneePart:
    return AssigneePart(person_id=person_id)


def blocked(reason: str, waiting_on: Sequence[UUID] = ()) -> BlockedPart:
    return BlockedPart(reason=reason, waiting_on=list(waiting_on))


def unblocked() -> UnblockedPart:
    return UnblockedPart()


def new_card(
    title: str, assignee: UUID, *, due_date: str | None = None, quote: str | None = None
) -> NewCard:
    return NewCard.model_validate(
        {"title": title, "assignee_id": assignee, "due_date": due_date, "quote": quote}
    )


def settling[Said: Outcome](outcome: Said, question: dict[str, Any]) -> Said:
    """The same outcome, naming the question from an earlier line that it settles."""
    settled = type(outcome).model_validate({**outcome.model_dump(), "settles": question["id"]})
    assert isinstance(settled, type(outcome))
    return settled
