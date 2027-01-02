"""Who was named. One member of the project, or nobody."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from app.services.meetings.surroundings import Somebody
from app.voice.meeting.clauses import clauses
from app.voice.meeting.words import tokens

_PRONOUNS: Final = (
    "i me my mine myself we us our you your he him she her they them someone somebody anyone "
    "anybody everyone everybody nobody who team guys"
)
_NOBODY_IN_PARTICULAR: Final = frozenset(_PRONOUNS.split())


def meant(who: str, people: Sequence[Somebody], said: Sequence[str]) -> Somebody | None:
    """The one member some words name, preferring who is in the room.

    ``said`` is every line it could have come from: a name nobody said aloud names
    nobody, whatever a model makes of it. A name two members share names neither,
    unless only one of them is here.
    """
    aloud = {token for line in said for token in tokens(line)}
    named = {token for token in tokens(who) if token in aloud}
    if not named or named & _NOBODY_IN_PARTICULAR:
        return None
    fits = [person for person in people if named <= set(tokens(person.name))]
    if len(fits) > 1:
        fits = [person for person in fits if person.here]
    return fits[0] if len(fits) == 1 else None


def waited_on(who: str, line: str) -> bool:
    """Whether something needs this person, and he is not only in the sentence."""
    names = set(tokens(who))
    for clause in clauses(line):
        words = clause.words
        for index, word in enumerate(words):
            if word in names and {"wait", "waiting", "until", "needs", "need"} & set(words[:index]):
                return True
    return False
