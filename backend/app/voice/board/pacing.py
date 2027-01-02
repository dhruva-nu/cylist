"""Pointing at each thing as it is spoken about.

A command to the page takes effect when it lands, seconds before the words it
belongs with are heard. The one clock there is runs the other way: Voqalize
reports each stretch of speech once it has been *played*. So a reply is cut into
stretches where its subject changes, and the page is pointed at a subject when
the stretch before it is over.

What a stretch is about is read from the words themselves, against what the
answers of the call were of. A model asked to announce what it is about to
mention forgets to, or announces one thing and says another.

The model's side sees none of this. It wrote one reply, and is told what was
heard of that one reply once the last stretch of it has played.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.voice.board.answers import Subject
from app.voice.board.hearing import words_of

_SENTENCE_END: Final = re.compile(r"(?<=[.!?…])[\"')\]]*\s+|\n+")
_CLAUSE_END: Final = re.compile(r"[,;:]\s+|\s+(?=and\s)")
_REFERENCE: Final = re.compile(r"\b([A-Z][A-Z0-9]*)-(G)?(\d+)(?:-(\d+))?\b")
_MARKS: Final = re.compile(r"[*_`#]+")
_SHORTEST_NAME: Final = 4
"""Characters. A card called "UI" is found by its number and not by its name."""

REMEMBERED: Final = 120
"""How many subjects of a call may still be recognised."""


@dataclass(frozen=True)
class Begin:
    """Open a stretch of speech."""

    number: int
    """Which one, counted through the call."""


@dataclass(frozen=True)
class Say:
    text: str


@dataclass(frozen=True)
class End:
    """Close it."""


type Step = Begin | Say | End


def for_the_ear(text: str) -> str:
    """A reply as it should be read out: ``CYLIST-195`` is "Cylist 195", a key that
    is no word is spelled, and marks made for the eye are dropped."""

    def spoken(found: re.Match[str]) -> str:
        key, goal, number, sub = found.groups()
        word = re.search(r"[AEIOUY]", key) and key.isalpha() and len(key) > 3
        said = key.capitalize() if word else " ".join(key)
        return f"{said} {'goal ' if goal else ''}{number}{f' dash {sub}' if sub else ''}"

    return _MARKS.sub("", _REFERENCE.sub(spoken, text))


def _plain(text: str) -> str:
    return f" {' '.join(words_of(text))} "


class Spotter:
    """Finds what a stretch of text is about among what the call has read."""

    def __init__(self) -> None:
        self._known: dict[str, Subject] = {}

    def know(self, subjects: Iterable[Subject]) -> None:
        for subject in subjects:
            # The latest reading of a card says where it is drawn now.
            name = subject.reference or subject.target
            self._known.pop(name, None)
            self._known[name] = subject
        while len(self._known) > REMEMBERED:
            del self._known[next(iter(self._known))]

    def in_order(self, text: str) -> list[tuple[int, Subject]]:
        """Each subject the text names and where, in words, it first does."""
        plain = _plain(text)
        found = []
        for subject in self._known.values():
            at = [plain.find(f" {name} ") for name in self._names(subject)]
            if first := [place for place in at if place >= 0]:
                found.append((min(first), subject))
        # Two that begin at one place are a name inside a longer one.
        found.sort(key=lambda entry: (entry[0], -max(map(len, entry[1].names))))
        kept: list[tuple[int, Subject]] = []
        for place, subject in found:
            if not kept or kept[-1][0] != place:
                kept.append((place, subject))
        return [(plain[:place].count(" "), subject) for place, subject in kept]

    @staticmethod
    def _names(subject: Subject) -> Iterable[str]:
        for name in subject.names:
            if len(plain := _plain(name).strip()) >= _SHORTEST_NAME:
                yield plain
        if subject.reference is not None:
            yield _plain(subject.reference).strip()
            yield _plain(for_the_ear(subject.reference)).strip()
            _, _, number = subject.reference.partition("-")
            yield _plain(f"card {number}").strip()


def sentences(text: str) -> tuple[list[str], str]:
    """The finished sentences of ``text``, spaces and all, and what follows them."""
    done, start = [], 0
    for end in _SENTENCE_END.finditer(text):
        done.append(text[start : end.end()])
        start = end.end()
    return done, text[start:]


def by_subject(sentence: str, spotter: Spotter) -> list[tuple[str, Subject | None]]:
    """A sentence cut where it moves on to another subject.

    At a comma, a colon or an "and", since a stretch is spoken as a unit and
    one that ended mid-phrase would sound like it. Where there is no such place
    the two stay together under the first.
    """
    pieces: list[tuple[str, Subject | None]] = []
    rest = sentence
    while True:
        named = spotter.in_order(rest)
        if not named:
            return [*pieces, (rest, None)] if rest else pieces
        cut = _cut_between(rest, spotter) if len(named) > 1 else None
        if cut is None:
            return [*pieces, (rest, named[0][1])]
        pieces.append((rest[:cut], named[0][1]))
        rest = rest[cut:]


def _cut_between(text: str, spotter: Spotter) -> int | None:
    """The last place to pause that still has only the first subject before it."""
    best = None
    for pause in _CLAUSE_END.finditer(text):
        before = spotter.in_order(text[: pause.end()])
        if len(before) > 1:
            break
        if before and spotter.in_order(text[pause.end() :]):
            best = pause.end()
    return best


@dataclass
class _Reply:
    """One reply of the model's, and the stretches it was cut into."""

    unplayed: int = 0
    heard: list[str] = field(default_factory=list)
    over: bool = False


@dataclass
class _Stretch:
    number: int
    reply: _Reply
    subject: Subject | None
    """What to point at as it starts, if that is not where it already points."""


class Pacer:
    """Cuts replies into stretches, and says when to look where."""

    def __init__(self, look: Callable[[Subject], None]) -> None:
        self._look = look
        self.spotter = Spotter()
        self._replies: deque[_Reply] = deque()
        self._unplayed: deque[_Stretch] = deque()
        """In the order they were opened. The first is playing."""

        self._opened = 0
        self._held = ""
        self._open = False
        self._about: Subject | None = None

    def new_turn(self) -> None:
        """Whatever was still to be pointed at belongs to an answer nobody is
        listening to any more."""
        self._point_at_nothing_more()
        self._about = None

    def point(self, subject: Subject) -> None:
        """Look at what the whole answer is about, named in it or not."""
        self.spotter.know([subject])
        self._about = subject
        self._look(subject)

    def _point_at_nothing_more(self) -> None:
        for stretch in self._unplayed:
            stretch.subject = None

    # --- One reply, as it is written -------------------------------------------

    def begin(self) -> None:
        self._replies.append(_Reply())
        self._held, self._open = "", False

    def write(self, text: str) -> list[Step]:
        done, self._held = sentences(self._held + text)
        return [step for sentence in done for step in self._sentence(sentence)]

    def end(self) -> list[Step]:
        rest, self._held = self._held, ""
        steps = self._sentence(rest) if rest.strip() else []
        if self._open:
            steps.append(End())
        self.cut_short()
        return steps

    def cut_short(self) -> None:
        """No more of this reply is coming, whether or not it was finished."""
        self._held, self._open = "", False
        if self._replies:
            self._replies[-1].over = True

    def _sentence(self, sentence: str) -> list[Step]:
        steps: list[Step] = []
        for text, subject in by_subject(sentence, self.spotter):
            moved_on = subject is not None and subject != self._about
            if self._open and moved_on:
                steps.append(End())
                self._open = False
            if not self._open:
                steps.append(self._begin(subject if moved_on else None))
                self._open = True
            if moved_on:
                self._about = subject
            steps.append(Say(for_the_ear(text)))
        return steps

    def _begin(self, subject: Subject | None) -> Begin:
        self._opened += 1
        reply = self._replies[-1]
        reply.unplayed += 1
        self._unplayed.append(_Stretch(self._opened, reply, subject))
        if len(self._unplayed) == 1 and subject is not None:
            self._look(subject)
        return Begin(self._opened)

    # --- As it is heard --------------------------------------------------------

    def played(self, number: int, heard: str, *, interrupted: bool) -> None:
        """One stretch has been played, or as much of it as anybody let it.

        They are reported in the order they were opened, so any before this one
        that was not reported was not heard.
        """
        while self._unplayed and self._unplayed[0].number <= number:
            stretch = self._unplayed.popleft()
            stretch.reply.unplayed -= 1
            if stretch.number == number:
                stretch.reply.heard.append(heard)
        if interrupted:
            self._point_at_nothing_more()
        elif self._unplayed and (following := self._unplayed[0].subject) is not None:
            self._look(following)

    def heard(self) -> Sequence[str]:
        """What was heard of each reply that is over and played, once each."""
        finished = []
        while self._replies and self._replies[0].over and not self._replies[0].unplayed:
            finished.append("".join(self._replies.popleft().heard))
        return finished
