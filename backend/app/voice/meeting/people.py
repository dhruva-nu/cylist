"""Who was named. One member of the project, or nobody."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Final

from app.services.meetings.surroundings import Somebody
from app.voice.meeting.clauses import Clause, clauses
from app.voice.meeting.dates import is_a_day
from app.voice.meeting.words import DOING, telling, tokens

_PRONOUNS: Final = (
    "i me my mine myself we us our you your he him she her they them someone somebody anyone "
    "anybody everyone everybody nobody who team guys"
)
_NOBODY_IN_PARTICULAR: Final = frozenset(_PRONOUNS.split())

_WILL: Final = frozenset(
    {"will", "to", "can", "should", "shall", "must", "takes", "gets", "owns", "does", "handles"}
    | {"taking", "doing", "handling", "on"}
)
_HAS: Final = (
    *(["is", now] for now in ("taking", "doing", "going", "on")),
    ["has", "got"],
    ["has", "to"],
    ["needs", "to"],
)
_GIVEN: Final = frozenset({"assign", "give", "hand", "pass", "goes", "belongs", "leave", "over"})
_SOMEBODY: Final = frozenset({"someone", "somebody", "anyone", "anybody"})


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


def takes(who: str, line: str, work: frozenset[str], *, just_named: bool = False) -> bool:
    """Whether a line says that this person does this piece of work.

    Being mentioned is not enough: "I'll take the load test with Rahul" has his name
    in it. He is the one who "will", or it is given to him, and in a clause that is
    about this work or about nothing else in particular ("Rahul will.").

    Args:
        work: The telling words of what the work is called.
        just_named: Somebody has asked who, so that "Rahul." is an answer.
    """
    names = set(tokens(who))
    said = clauses(line)
    for clause in said:
        if clause.is_first_person and work & clause.telling and clause.after(names) is None:
            return False  # "I'll do the load test, and Rahul can watch it."
    return any(
        clause.says_so
        and (_does(clause, names, work) or (just_named and not clause.telling - _telling(names)))
        for clause in said
        if names & set(clause.words)
    )


def _does(clause: Clause, names: set[str], work: frozenset[str]) -> bool:
    rest = clause.after(names)
    if rest is not None:
        while rest[:1] in (["also"], ["just"], ["then"], ["now"]):
            rest = rest[1:]
        if (rest[:1] and rest[0] in _WILL) or rest[:2] in _HAS:
            return _is_about(rest[1:], work)
    given = _GIVEN & set(clause.words) and not _SOMEBODY & set(clause.words)
    return (
        bool(given)
        and not clause.is_first_person
        and _is_about([word for word in clause.words if word not in names], work)
    )


def _is_about(words: list[str], work: frozenset[str]) -> bool:
    """Whether they are about this work, or leave what it is to be understood."""
    about = telling(" ".join(words)) - DOING - _telling(_GIVEN)
    return not about or bool(about & work) or not {word for word in about if not is_a_day(word)}


def _telling(words: Collection[str]) -> frozenset[str]:
    return telling(" ".join(words))


def waited_on(who: str, line: str) -> bool:
    """Whether something needs this person, and he is not only in the sentence."""
    names = set(tokens(who))
    for clause in clauses(line):
        words = clause.words
        for index, word in enumerate(words):
            if word in names and {"wait", "waiting", "until", "needs", "need"} & set(words[:index]):
                return True
    return False
