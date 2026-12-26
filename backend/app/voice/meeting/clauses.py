"""What a line says, a clause at a time.

A model picks the words it quotes, so they are where to look and never all there is
to look at: "take the load test" is a different thing with "I'll" in front of it.
What decides is the clause those words are in, whole.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from app.voice.meeting.dates import is_a_day
from app.voice.meeting.words import DOING, fold, numbers, telling, tokens

_SENTENCE_ENDS: Final = re.compile(r"[.!?]+(?=\s|$)|\n")
_CLAUSE_ENDS: Final = re.compile(
    r"[,;:](?=\s|$)|(?<!hundred )\b(?:and|but|so|because|while)\b", re.IGNORECASE
)
_NOT: Final = re.compile(r"\b(?:not|never|cannot|without|nor|\w+n't)\b|\bno\s+\w")
_PERHAPS: Final = frozenset({"if", "maybe", "perhaps", "unless", "might", "whether"})
_FIRST_PERSON: Final = frozenset({"i", "me", "my", "mine", "myself", "we", "us", "our"})
_YES: Final = frozenset(
    {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "absolutely", "certainly", "definitely"}
)

_BEFORE_AN_ORDER: Final = frozenset(
    {"please", "also", "then", "just", "ok", "okay", "let", "now", "can", "could", "should"}
    | {"you", "we", "go", "ahead", "want", "to", "i", "cylist"}
)
_ORDERS: Final = frozenset(
    {"delete", "remove", "move", "close", "finish", "complete", "cancel", "archive", "drop"}
    | {"scrap", "bin", "kill"}
)
_ENDS_IN_A_DAY: Final = frozenset({"finish", "complete", "move"})
"""Orders that are about a day once one is named: "finish it by Friday", "move it to
Tuesday". Deleting it on Friday is still deleting it."""

_DONE: Final = frozenset(
    {"done", "complete", "completed", "finished", "closed", "cancelled", "canceled", "archived"}
    | {"deleted"}
)
_AFTER_A_CARD: Final = frozenset(
    {"to", "from", "into", "in", "off", "on", "as", "for", "because", "until", "before", "by"}
    | {"please", "now", "out", "away"}
)


@dataclass(frozen=True)
class Clause:
    text: str
    start: int
    sentence: int
    """Which sentence of the line it is part of, counted from nought."""
    is_question: bool
    """That sentence ends in a question mark."""

    @cached_property
    def words(self) -> list[str]:
        return tokens(self.text)

    @cached_property
    def telling(self) -> frozenset[str]:
        return telling(self.text)

    @cached_property
    def is_negated(self) -> bool:
        return negated(self.text)

    @property
    def says_so(self) -> bool:
        """It states something: it does not ask it, deny it or wonder about it."""
        return not (self.is_question or self.is_negated or _PERHAPS & set(self.words))

    @property
    def is_first_person(self) -> bool:
        return bool(_FIRST_PERSON & set(self.words))

    @property
    def is_yes(self) -> bool:
        return bool(self.words) and self.words[0] in _YES

    def after(self, names: Collection[str]) -> list[str] | None:
        """What follows a name this clause is about, or None if it is not about one."""
        words = self.words
        for index, word in enumerate(words):
            if word in names and (index == 0 or words[index - 1] not in _BEFORE_AN_OBJECT):
                rest = index + 1
                while rest < len(words) and words[rest] in names:
                    rest += 1
                return words[rest:]
        return None

    def is_order(self, titles: Sequence[frozenset[str]], *, dated: bool = False) -> bool:
        """Whether this tells somebody to do to a card what a meeting does not:
        finish it, move it, cancel it or delete it.

        It opens with the verb, and what it is done to is a card: "it", a number, or
        words of one's title. "Remove the old flags" is work like any other, "we
        can't finish it until Friday" is a reason, and "mark it as blocked" is not
        any of those four.

        Args:
            dated: Something in it was taken for a day the card is due.
        """
        words = self.words
        while words and words[0] in _BEFORE_AN_ORDER:
            words = words[1:]
        if words[:1] in (["mark"], ["set"], ["call"]):
            return bool(_DONE & set(words)) and not self.is_negated
        if words[:3] == ["get", "rid", "of"]:
            words = words[2:]
        elif words[:1] == [] or words[0] not in _ORDERS:
            return False
        if dated and words[0] in _ENDS_IN_A_DAY and not _DONE & set(words):
            return False
        which: list[str] = []
        for word in words[1:]:
            if word in _AFTER_A_CARD:
                break
            which.append(word)
        named = telling(" ".join(which))
        if numbers(which):
            # The project may be said with it: "ATL one ninety five".
            return len([word for word in which if word.isalpha() and not numbers([word])]) <= 2
        return not named or any(named <= title for title in titles)


_BEFORE_AN_OBJECT: Final = frozenset(
    {"to", "for", "with", "from", "on", "by", "of", "tell", "ask", "see", "like", "or"}
)


def clauses(line: str) -> list[Clause]:
    found: list[Clause] = []
    start = 0
    ends = [(end.start(), end.end(), end.group()) for end in _SENTENCE_ENDS.finditer(line)]
    for sentence, (stop, after, mark) in enumerate([*ends, (len(line), len(line), "")]):
        begin = start
        cuts = [(cut.start(), cut.end()) for cut in _CLAUSE_ENDS.finditer(line, start, stop)]
        for cut, following in [*cuts, (stop, stop)]:
            if line[begin:cut].strip():
                found.append(Clause(line[begin:cut].strip(), begin, sentence, "?" in mark))
            begin = following
        start = after
    return found


def around(line: str, quote: str) -> list[Clause]:
    """The clauses some of these words are in."""
    start = line.find(quote)
    if start < 0:
        return []
    said = clauses(line)
    nexts = [clause.start for clause in said[1:]] + [len(line)]
    return [
        clause
        for clause, end in zip(said, nexts, strict=True)
        if clause.start < start + len(quote) and end > start
    ]


def negated(text: str) -> bool:
    return _NOT.search(fold(text)) is not None


def is_agreed(line: str, before: str, names: Collection[str], work: frozenset[str]) -> bool:
    """Whether somebody was asked by name to do this, and the next thing said was yes.

    "Rahul, can you take the load test?" "Sure, I'll do it." One microphone cannot
    tell whose "I" that is, but he was named, and asked, and it was agreed. A yes
    with something more in it, "Sure, Aditi has time", is not a plain one.
    """
    earlier, now = clauses(before), clauses(line)
    offset = earlier[-1].sentence + 1 if earlier else 0
    sentences: dict[int, list[Clause]] = {}
    for clause in earlier:
        sentences.setdefault(clause.sentence, []).append(clause)
    for clause in now:
        sentences.setdefault(clause.sentence + offset, []).append(clause)
    in_order = [sentences[index] for index in sorted(sentences)]
    first_reply = len(in_order) - len({clause.sentence for clause in now})
    for index, reply in enumerate(in_order):
        if index == 0 or index < first_reply:
            continue
        request = in_order[index - 1]
        asked = {word for clause in request for word in clause.words}
        about = frozenset[str]().union(*(clause.telling for clause in request))
        answered = frozenset[str]().union(*(clause.telling for clause in reply))
        if (
            {"you", "please"} & asked
            and set(names) <= asked
            and (not work or work & about)
            and reply[0].is_yes
            and not any(clause.is_question or clause.is_negated for clause in reply)
            and not {word for word in answered - about - DOING - _YES if not is_a_day(word)}
        ):
            return True
    return False
