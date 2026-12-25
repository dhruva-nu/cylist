"""Who was named. One member of the project, or nobody."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from app.services.meetings.surroundings import Somebody
from app.voice.meeting.words import fold, tokens

_PRONOUNS: Final = (
    "i me my mine myself we us our you your he him she her they them someone somebody anyone "
    "anybody everyone everybody nobody who team guys i'll i'd i'm we'll you'll he'll she'll "
    "they'll"
)
_NOBODY_IN_PARTICULAR: Final = frozenset(_PRONOUNS.split())

_SPEAKER_TAKES_IT: Final = re.compile(
    r"\b(i'll|i will|i can|i could|i'm|i am|i'd|let me|leave it (with|to) me|we'll|"
    r"we will|we can|on me|mine)\b"
)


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


def speaker_takes_it(line: str, quote: str, who: str) -> bool:
    """Whether these words are somebody taking something on themselves.

    One microphone cannot tell who "I" is. So "Rahul, I'll take it" is not Rahul's,
    and nor is "Sure, I'll do it", although he may have been asked a moment before.
    """
    if not _SPEAKER_TAKES_IT.search(fold(quote)):
        return False
    named = [token for token in tokens(who) if token in tokens(line)]
    if not named:
        return True
    name = r"\s+".join(re.escape(token) for token in named)
    spoken_to = (
        rf"(^|[,.!?;]\s*|\b(hey|okay|ok|and|so)\s+){name}\s*,"
        rf"|,\s*{name}\s*([.!?]|$)|\b(thanks|cheers)\s+{name}\b"
    )
    return re.search(spoken_to, fold(line)) is not None
