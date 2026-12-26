"""What a line says, a clause at a time.

A model picks the words it quotes, so they are where to look and never all there is
to look at: "take the load test" is a different thing with "I'll" in front of it.
What decides is the clause those words are in, whole.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from app.voice.meeting.words import fold, telling, tokens

_SENTENCE_ENDS: Final = re.compile(r"[.!?]+(?=\s|$)|\n")
_CLAUSE_ENDS: Final = re.compile(
    r"[,;:](?=\s|$)|(?<!hundred )\b(?:and|but|so|because|while)\b", re.IGNORECASE
)
_NOT: Final = re.compile(r"\b(?:not|never|cannot|without|nor|\w+n't)\b|\bno\s+\w")


@dataclass(frozen=True)
class Clause:
    text: str
    start: int
    sentence: int
    """Which sentence of the line it is part of, counted from nought."""
    is_question: bool
    """That sentence ends in a question mark."""
    end: int
    joined_by: str
    """What is between it and the clause before: a comma, or a word like "and"."""

    @cached_property
    def words(self) -> list[str]:
        return tokens(self.text)

    @cached_property
    def telling(self) -> frozenset[str]:
        return telling(self.text)

    @cached_property
    def is_negated(self) -> bool:
        return negated(self.text)


def clauses(line: str) -> list[Clause]:
    found: list[Clause] = []
    start = 0
    ends = [(end.start(), end.end(), end.group()) for end in _SENTENCE_ENDS.finditer(line)]
    for sentence, (stop, after, mark) in enumerate([*ends, (len(line), len(line), "")]):
        begin, joined_by = start, ""
        cuts = [(cut.start(), cut.end()) for cut in _CLAUSE_ENDS.finditer(line, start, stop)]
        for cut, following in [*cuts, (stop, stop)]:
            if text := line[begin:cut].strip():
                found.append(Clause(text, begin, sentence, "?" in mark, cut, joined_by))
            begin, joined_by = following, line[cut:following].lower()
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
