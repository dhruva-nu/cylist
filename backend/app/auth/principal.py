"""The authenticated caller."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, Self
from uuid import UUID

from app.auth.scopes import Scope, parse_scopes
from app.models.activity import Channel
from app.models.api_token import ApiToken, TokenKind


@dataclass(frozen=True, slots=True)
class Via:
    """How somebody made a change, when it was not by pressing something.

    A person who says "yes" to a voice question, or is in a meeting Cylist is
    listening to, changes a card as themselves: the trail names them and checks
    are made against their role. What the trail also has to say is that nobody
    typed it, so a reader who is surprised by it knows where to look.
    """

    kind: Literal["voice", "meeting"]
    meeting_id: UUID | None = None
    title: str | None = None
    """The meeting's name as it was at the time, for the sentence."""

    def recorded(self) -> dict[str, str]:
        """As the activity trail keeps it, under ``via`` in the payload."""
        if self.kind == "voice":
            return {"kind": self.kind}
        return {"kind": self.kind, "meeting_id": str(self.meeting_id), "title": self.title or ""}


BY_VOICE = Via(kind="voice")
"""Said to the board rather than pressed on it."""


def in_meeting(meeting_id: UUID, title: str) -> Via:
    """Something a meeting did, or that somebody did to what a meeting did."""
    return Via(kind="meeting", meeting_id=meeting_id, title=title)


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is making the request, and what they are allowed to do.

    Constructed once per request from the presented credential. Immutable, so
    no handler can widen its own permissions part-way through.
    """

    token_id: UUID | None
    """The credential behind the caller, when there still is one.

    ``None`` only where the actor is reconstructed from something that
    outlived its token — an agent session whose row survived the key it was
    written with. ``activity.actor_token_id`` is a nullable foreign key for
    the same reason, and a made-up id would not satisfy it. Every principal
    that came from a presented credential has one.
    """

    person_id: UUID | None
    """Which person in the directory is making this request.

    ``None`` only for the bootstrap session — somebody signing in with
    ``CYLIST_PASSWORD_HASH`` on a deployment that has no accounts yet, whose
    first job is to create one. Every other principal is somebody: a session
    is whoever signed in, and an API token is whoever minted it, so an agent
    assigns work and writes history under its owner's name rather than the
    server's.

    This is "who is asking", and it decides what they can see: the projects
    this person is a member of, and no others — see
    :func:`app.services.projects.require_reachable`. It is also who ``is_me``
    means, who joins a project they create, and whose name goes on the audit
    row.
    """

    label: str
    scopes: frozenset[Scope]
    channel: Channel

    run_id: UUID | None = None
    """The agent run this credential was minted for, when an agent on our servers
    holds it. ``None`` for everybody else."""

    project_id: UUID | None = None
    """The only project this credential reaches, whatever else its person is on.
    Set with :attr:`run_id`."""

    via: Via | None = None
    """Set where a change is made by voice or by a meeting — see :class:`Via`.
    It says how, never who, and grants nothing."""

    def by_way_of(self, via: Via) -> Self:
        """The same caller, with everything they do from here on recorded as ``via``."""
        return replace(self, via=via)

    def has(self, scope: Scope) -> bool:
        return scope in self.scopes

    def missing(self, required: frozenset[Scope]) -> frozenset[Scope]:
        """Return the required scopes this principal does not hold."""
        return required - self.scopes


def principal_of(token: ApiToken, channel: Channel, *, project_id: UUID | None = None) -> Principal:
    """The caller a usable credential stands for. Whether it *is* usable is the
    caller's to have checked.

    ``channel`` is the door an API token came through; a session is always the
    web app's. ``project_id`` is the one project an agent run's token reaches.
    """
    is_session = token.kind is TokenKind.SESSION
    return Principal(
        token_id=token.id,
        person_id=token.person_id,
        # The person's own name, when there is one, because this is what the
        # audit trail is stamped with and "Aditi K" is what a feed should say
        # rather than "Web session". A token minted for an agent keeps its own
        # label — "board bot" is the useful half of "Aditi K's board bot", and
        # the person is on the row beside it either way.
        label=token.person.name if is_session and token.person is not None else token.name,
        scopes=parse_scopes(token.scopes),
        channel=Channel.WEB if is_session else channel,
        run_id=token.run_id,
        project_id=project_id,
    )
