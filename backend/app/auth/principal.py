"""The authenticated caller."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.auth.scopes import Scope, parse_scopes
from app.models.activity import Channel
from app.models.api_token import ApiToken, TokenKind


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

    def has(self, scope: Scope) -> bool:
        return scope in self.scopes

    def missing(self, required: frozenset[Scope]) -> frozenset[Scope]:
        """Return the required scopes this principal does not hold."""
        return required - self.scopes


def principal_of(token: ApiToken, channel: Channel) -> Principal:
    """The caller a usable credential stands for. Whether it *is* usable is the
    caller's to have checked.

    ``channel`` is the door an API token came through; a session is always the
    web app's.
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
    )
