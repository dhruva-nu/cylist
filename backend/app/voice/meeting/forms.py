"""The ways of saying a thing that a meeting may write to the board on.

This is the whole list. A write needs the words round it to be one of these, from
their first to their last; whatever else a model proposes becomes the question that
fits. So a doubt, a condition, the past or a "please don't" needs no rule of its own:
it is not one of these.

In a shape, lower case is the word itself, ``a|b`` is either and ``[...]`` may be left
out. A capital is a slot, and what may fill it depends on what was proposed:

- ``NAME``: the one person proposed.
- ``VERB``: a word for doing any work ("take", "handle"), or the one its title opens with.
- ``THING``: the card or the piece of work, by words of its title, its number, or "it".
- ``WORK``: the same, and it may have more to it: "the load test on staging".
- ``DAY``: the day proposed, with its "by" or "on".
- ``SO``: "ok", "no" and the like, which may open any of them. Here it is written out
  since "Sorry, Rahul." is no answer.
- ``YES``: words of plain assent, and nothing else.
- ``ORDER``: a word for finishing, moving, cancelling or deleting a card.
- ``COUNT``: a number.
- ``WORD`` is any one word, ``ANY`` any few, and ``REASON`` enough of them to be one.

"'s" and "are" are "is", as in "it's due", and a comma is a word.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum, auto
from functools import cache
from typing import Final

from app.voice.meeting.cards import outside
from app.voice.meeting.clauses import Clause, clauses
from app.voice.meeting.dates import cardinal
from app.voice.meeting.words import fold, numbers, telling, tokens


class Says(StrEnum):
    """What a sentence of some form does."""

    OWNER = auto()
    ANSWER = auto()
    """To "who's taking it?", or a correction of who was just said to be."""
    REQUEST = auto()
    ASSENT = auto()
    DUE = auto()
    BLOCKED = auto()
    UNBLOCKED = auto()
    CARD = auto()
    """To "which card is this about?"."""
    REMARK = auto()
    """A short comment. A longer one is judged by what it says: see ``deciding``."""
    ORDER = auto()
    """What a meeting does not do. Nothing comes of it."""
    LEFT = auto()
    """How much is still to do. It writes nothing, and what is said beside it stands."""


@dataclass(frozen=True)
class Form:
    shape: str
    example: str
    """Of Rahul, the load test and Friday."""


FORMS: Final[Mapping[Says, Sequence[Form]]] = {
    Says.OWNER: (
        Form("NAME will [also] VERB WORK [DAY]", "Rahul will take the load test by Friday"),
        Form("NAME is going to VERB WORK [DAY]", "Rahul's going to run the load test"),
        Form("NAME can take WORK [DAY]", "Rahul can take the load test by Friday"),
        Form("NAME needs to VERB WORK [DAY]", "Rahul needs to run the load test"),
        Form("NAME has|is got THING [DAY]", "Rahul's got the load test"),
        Form("NAME is taking|doing|handling WORK [DAY]", "Rahul's taking the load test"),
        Form("NAME to VERB WORK [DAY]", "Rahul to do the load test, Friday"),
        Form("NAME has|is agreed to VERB WORK [DAY]", "Rahul has agreed to own the load test"),
        Form("NAME [,] please VERB WORK [DAY]", "Rahul, please pick up the load test by Friday"),
        Form("[let us] give|assign WORK to NAME [DAY]", "Let's give the load test to Rahul"),
    ),
    Says.ANSWER: (
        Form("NAME", "Rahul"),
        Form("[SO] NAME will|can [DAY]", "OK, Rahul will, by Friday"),
        Form("[SO] NAME will|can do|take it|that|this [DAY]", "No, Rahul can do it"),
    ),
    Says.REQUEST: (
        Form(
            "NAME [,] can|could|will|would you [please] VERB WORK [DAY]",
            "Rahul, could you take the load test this Friday",
        ),
    ),
    Says.ASSENT: (
        Form("YES", "Yes, sure"),
        Form("YES i will|can", "Sure, I can"),
        Form("YES i will|can VERB THING", "Yes, I'll take the load test"),
    ),
    Says.DUE: (
        Form("THING is [now|both] due DAY", "The load test is due on Friday"),
        Form("THING will slip to DAY", "Two panels left, it'll slip to Friday"),
        Form("THING has|is slipped to DAY", "The load test has slipped to Friday"),
        Form("THING is moving to DAY", "The load test is moving to Friday"),
        Form("we need THING [done|finished|ready] DAY", "We need the load test done by Friday"),
        Form("[let us] finish|complete THING DAY", "Let's finish the load test by Friday"),
        Form("[let us] move|push|make|set THING DAY", "Move the load test to Friday"),
        Form("i|we|he|she|they will VERB WORK DAY", "He'll run the load test by Friday"),
        Form("DAY", "By Friday"),
    ),
    Says.BLOCKED: (
        Form(
            "THING is [now|still] blocked|stuck [by|on|for|until ANY]",
            "The load test is blocked by the firewall",
        ),
        Form("THING is [now|still] blocked|stuck , REASON", "It's stuck, the disk is full"),
        Form("THING is [now|still] waiting on|for ANY", "The load test is waiting on Rahul"),
        Form("mark THING [as] blocked [by|on|for|until ANY]", "Mark the load test as blocked"),
        Form("mark THING [as] blocked , REASON", "Mark it as blocked, the disk is full"),
        Form(
            "[we] can't|cannot WORD THING until ANY",
            "We can't finish the load test until the vendor replies",
        ),
    ),
    Says.UNBLOCKED: (
        Form("THING can go on|ahead [now|again]", "The load test can go ahead now"),
        Form("THING can continue|proceed|resume [now|again]", "It can continue"),
        Form("THING is [now] unblocked", "The load test is unblocked"),
        Form("THING is unblocked now that ANY", "It's unblocked now that the disk is here"),
        Form("THING isn't blocked anymore", "The load test isn't blocked anymore"),
        Form("THING isn't blocked any more", "The load test isn't blocked any more"),
        Form("THING is not blocked anymore", "The load test is not blocked anymore"),
        Form("THING is not blocked any more", "The load test is not blocked any more"),
        Form("THING is no longer blocked", "The load test is no longer blocked"),
        Form("mark THING [as] unblocked", "Mark it as unblocked"),
        Form("unblock THING", "Unblock the load test"),
    ),
    Says.CARD: (
        Form("[it is] THING [one]", "The load test one"),
        Form("i mean|meant THING [one]", "I meant the load test"),
    ),
    Says.REMARK: (
        Form("THING WORD", "The load test passed"),
        Form("THING is|was|has|looks [not] WORD", "The load test was wrong"),
    ),
    Says.ORDER: (
        Form("[let us] ORDER THING [AWAY]", "Move the load test to Done"),
        Form("can|could you [please] ORDER THING [AWAY]", "Can you delete the load test"),
        Form("we should|can ORDER THING [AWAY]", "We can close the load test now"),
    ),
    Says.LEFT: (
        Form("[there is] [only] COUNT WORD [WORD] left", "Two panels left"),
        Form("THING has [only] COUNT WORD [WORD] left", "The load test has two runs left"),
    ),
}

_OPENERS: Final = frozenset(
    {"so", "ok", "okay", "and", "right", "well", "then", "now", "yes", "yeah", "no", "also"}
    | {"actually", "sorry", "please", "just", ","}
)
"""What a sentence may open with, or have beside it, and be the same sentence."""

_CONDITIONS: Final = frozenset({"if", "once", "when", "whenever", "unless", "until", "whether"})
_AS_SAID: Final = frozenset({Says.ANSWER, Says.ASSENT})
"""The forms that have what they may open with written out."""
_WHOLE: Final = frozenset({Says.ANSWER, Says.REQUEST, Says.ASSENT})
"""The forms that are all of their sentence."""

_LONGEST: Final = 40
"""Words. A speaker who never stops for breath is not to stop the worker, which has other
meetings to listen to."""
_PAUSES: Final = (",", ";", ":")

type Words = tuple[str, ...]
type Fits = Mapping[str, Callable[[Words], bool]]
"""What each slot may be filled with."""
type Found = Mapping[str, Words]
"""What each slot was."""

_LAST_WORDS: Final = frozenset(
    {"to", "as", "from", "into", "off", "out", "away", "on", "by", "before", "for", "until"}
    | {"please", "now", "done", "complete", "completed", "closed", "finished"}
)
_YES: Final = frozenset(
    {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "absolutely", "certainly", "definitely"}
)
_ANYTHING: Final[Fits] = {
    "SO": lambda words: set(words) <= _OPENERS,
    "YES": lambda words: set(words) <= _YES | {","} and words[0] in _YES,
    "COUNT": lambda words: len(words) == 1 and bool(numbers(words)),
    "WORD": lambda words: len(words) == 1 and words != (",",),
    "ANY": lambda _: True,
    "REASON": lambda words: len(telling(" ".join(words))) > 1,
    "AWAY": lambda words: words[0] in _LAST_WORDS,
}


def words_of(text: str) -> Words:
    """As the shapes have them: with commas, and "'s" as the "is" it mostly is."""
    whole = re.sub(r"\blet's\b", "let us", fold(cardinal(text)))
    whole = re.sub(r"'s\b|'re\b|\bare\b", " is", whole)
    found: list[str] = []
    for piece in re.split(r"[,;:](?=\s|$)", whole):
        found += [",", *tokens(piece)] if found else tokens(piece)
    while found[-1:] == [","]:
        found.pop()
    return tuple(found)


def matches(kind: Says, words: Words, fits: Fits) -> Iterator[Found]:
    """Every way these words, all of them, are one of the forms of this kind."""
    if len(words) > _LONGEST:
        return
    while words and words[0] in _OPENERS and kind not in _AS_SAID:
        words = words[1:]
    slots = {**_ANYTHING, **fits}
    for form in FORMS[kind]:
        yield from _match(_parts(form.shape), words, slots)


def is_one(kind: Says, words: Words, fits: Fits) -> bool:
    return any(True for _ in matches(kind, words, fits))


def find(
    kind: Says, line: str, fits: Fits, anyone: Fits, titles: Sequence[str] = ()
) -> Iterator[Found]:
    """Every place in a line that is one of the forms of this kind.

    A form is whole clauses: one, or a few that run on. Those on either side of it can
    change what it says ("I hope", "Rahul and", "I think"), so they have to be nothing,
    or stand on their own.

    Args:
        anyone: Slots for anybody's work, to know such a neighbour by.
        titles: What the work is called, in which an "if" is not one.
    """
    said = clauses(line)
    for sentence in {clause.sentence for clause in said}:
        run = [clause for clause in said if clause.sentence == sentence]
        unsaid = _CONDITIONS - ({"until"} if kind is Says.BLOCKED else frozenset())
        if any(
            clause.is_question
            or (unsaid & set(clause.words) and unsaid & outside(clause.words, titles))
            for clause in run
        ) and (kind is not Says.REQUEST):
            continue
        if _is_denied([clause for clause in said if clause.sentence == sentence + 1], anyone):
            continue
        for first, opening in enumerate(run):
            for last in range(first, len(run)):
                words = words_of(line[opening.start : run[last].end])
                if len(words) > _LONGEST:
                    break
                if kind in _WHOLE and (first or last < len(run) - 1):
                    continue
                if first and _is_led(run[first - 1], opening.joined_by, fits, anyone):
                    continue
                if last < len(run) - 1 and _is_followed(run[last + 1], fits, anyone):
                    continue
                yield from matches(kind, words, fits)


def _is_denied(after: Sequence[Clause], anyone: Fits) -> bool:
    """Whether the next sentence only says no: "No, he won't."."""
    own = [word for one in after for word in one.words if telling(word)]
    return any(one.is_negated for one in after) and all(anyone["NAME"]((word,)) for word in own)


def _is_led(before: Clause, joined_by: str, fits: Fits, anyone: Fits) -> bool:
    """Whether what comes before may be about it: "I hope," or "Rahul and"."""
    if joined_by not in (*_PAUSES, "and"):
        return False
    if joined_by == "and" and not any(anyone["NAME"]((word,)) for word in before.words):
        return False
    return not _stands_alone(before, fits, anyone)


def _is_followed(after: Clause, fits: Fits, anyone: Fits) -> bool:
    """Whether what comes after may be: ", I think", "but maybe not", "and Aditi"."""
    if after.joined_by == "and":
        return all(anyone["NAME"]((word,)) for word in after.words)
    return after.joined_by in (*_PAUSES, "but") and not _stands_alone(after, fits, anyone)


def _stands_alone(clause: Clause, fits: Fits, anyone: Fits) -> bool:
    words = words_of(clause.text)
    if set(words) <= _OPENERS or words == ("all", "right"):
        return True
    if any(slot in fits and fits[slot](words) for slot in ("THING", "DAY")):
        return True
    statements = (Says.OWNER, Says.DUE, Says.BLOCKED, Says.UNBLOCKED)
    return any(is_one(kind, words, anyone) for kind in statements) or is_one(
        Says.LEFT, words, {**anyone, **fits}
    )


@cache
def _parts(shape: str) -> tuple[tuple[bool, tuple[str, ...]], ...]:
    """A shape in pieces: whether each may be left out, and its words."""
    return tuple(
        (piece[0] == "[", tuple(piece.strip("[]").split()))
        for piece in re.findall(r"\[[^\]]+\]|\S+", shape)
    )


def _match(
    parts: Sequence[tuple[bool, tuple[str, ...]]], words: Words, slots: Fits
) -> Iterator[Found]:
    if not parts:
        if not words:
            yield {}
        return
    (optional, piece), rest = parts[0], parts[1:]
    if optional:
        yield from _match(rest, words, slots)
    [head, *more] = piece
    rest = [*((False, (one,)) for one in more), *rest]
    if not head.isupper():
        if words and words[0] in head.split("|"):
            yield from _match(rest, words[1:], slots)
        return
    if head not in slots:
        return
    for length in range(1, len(words) + 1):
        if slots[head](words[:length]):
            for found in _match(rest, words[length:], slots):
                yield {head: words[:length], **found}
