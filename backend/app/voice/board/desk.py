"""Everything board voice can look up or open, however it was asked for.

A :class:`Desk` is one call's: what the page says it is showing, what was last
talked about, and the reads of the turn under way. It works out what a request
means against real cards, answers it, and says what the page should show. It
never writes, and holds nothing that could.

Where the person has to be asked something, that is a :class:`NeedsAskingError`, in
words that can be said to them as they stand.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Final, Literal, Protocol

from app.core.clock import today
from app.core.errors import NotFoundError
from app.services import references
from app.voice.board import answers, facts, hearing
from app.voice.board.answers import Answer, Screen, Subject, quoted
from app.voice.board.facts import Asker, BoardFact, CardDetail, GoalFact, Team
from app.voice.board.library import Library
from app.voice.board.turn import PATIENCE, TurnReads

Area = Literal[
    "board",
    "goals",
    "docs",
    "people",
    "roles",
    "hooks",
    "agents",
    "files",
    "vault",
    "meetings",
]
"""The areas of a project, by the last word of their address."""

GUESSES: Final = 3
"""How many cards named in passing are read before a model asks for any."""

NAMED: Final = 4
"""How many a person is asked to choose between."""

_GOAL_PAGE: Final = re.compile(r"/goals/([A-Za-z0-9]+-[Gg]\d{1,9})(?:/|$)")
_DAY_WORDS: Final = frozenset({"today", "plate", "due", "late", "overdue", "planner", "day"})
_REPORT_WORDS: Final = frozenset({"report", "yesterday", "happened", "standup"})


class NeedsAskingError(Exception):
    """It is not clear what was meant. The message is what to say about it."""


class NoAnswerError(Exception):
    """There is nothing to answer from. The message is what to say about it."""


@dataclass(frozen=True)
class Page:
    """What the browser says it is showing.

    The browser's word and no more: it says which card is meant by "this", and
    the card is then looked up as the person like any other.
    """

    path: str = "/"
    project_key: str | None = None
    card_ref: str | None = None
    form_open: bool = False
    """Something typed there is not saved, so the page must not be moved."""


@dataclass(frozen=True)
class Opening:
    """A thing to put on screen, and what to say when nothing else was."""

    screen: Screen
    line: str
    subject: Subject | None = None


class Get(Protocol):
    """How a read is come by: collected if ready, or waited for."""

    async def __call__[T](self, name: Hashable, read: Callable[[], Awaitable[T]]) -> T: ...


class Desk:
    def __init__(
        self, person: Asker, *, library: Library | None = None, patience: float = PATIENCE
    ) -> None:
        self._person = person
        self.library = library or Library()
        self._patience = patience
        self._reads = TurnReads(patience)
        self._last_project: str | None = None
        self.page = Page()
        self.last_card: str | None = None
        self.last_goal: str | None = None

    def moved(self, page: Page) -> None:
        """The person went somewhere, or opened or closed something."""
        self.page = page
        self._last_project = page.project_key or self._last_project

    def begin(self, said: str) -> None:
        """A question: start reading what it is likely to need."""
        self._reads = TurnReads(self._patience)
        self._reads.start("anticipated", partial(self._anticipate, self._reads, said))

    async def settle(self) -> None:
        await self._reads.settle()

    @property
    def quick(self) -> Lookup:
        """For a model's tool: what is ready, or ``StillReadingError``."""
        return Lookup(self, self._reads.collect)

    @property
    def patient(self) -> Lookup:
        """For the turn itself, which may wait."""
        return Lookup(self, self._reads.wait)

    async def _anticipate(self, reads: TurnReads, said: str) -> None:
        look = Lookup(self, reads.wait)
        start = reads.start
        person = self._person
        here = self._last_project
        if here is not None:
            start(("board", here), partial(facts.board, person, here))
        if self.page.card_ref is not None:
            start(("card", self.page.card_ref), partial(facts.card, person, self.page.card_ref))
        start(("team", here), partial(facts.team, person, here))
        mine = await look.projects()
        here = here or (next(iter(mine)) if len(mine) == 1 else None)
        named = hearing.projects_in(said, mine)[:1]
        for key in named or ([here] if here else []):
            start(("board", key), partial(facts.board, person, key))
            words = set(hearing.words_of(said))
            if words & _DAY_WORDS:
                start(("plan", key), partial(facts.plan, person, key))
            if words & _REPORT_WORDS:
                day = hearing.day_named(said, self.today) or self.today
                start(("report", key, day), partial(facts.report, person, key, day))
        for reference in (
            hearing.written_references(said, mine, here)
            + hearing.spoken_references(said, mine, here)
        )[:GUESSES]:
            start(("card", reference), partial(facts.card, person, reference))

    @property
    def person(self) -> Asker:
        return self._person

    @property
    def last_project(self) -> str | None:
        return self._last_project

    @property
    def today(self) -> date:
        return today(self._person.zone)


class Lookup:
    """One way of getting at a :class:`Desk`'s reads."""

    def __init__(self, desk: Desk, get: Get) -> None:
        self._desk = desk
        self._get = get

    # --- The reads -------------------------------------------------------------

    async def projects(self) -> Mapping[str, str]:
        return await self._get("projects", partial(facts.my_projects, self._desk.person))

    async def _board(self, key: str) -> BoardFact:
        return await self._get(("board", key), partial(facts.board, self._desk.person, key))

    async def _card(self, reference: str) -> CardDetail:
        return await self._get(
            ("card", reference), partial(facts.card, self._desk.person, reference)
        )

    async def team(self, project: str | None = None) -> Team:
        """Who is speaking, and who is on the project named, or the one they are on."""
        key = await self.project(project) if project else await self._here()
        return await self._get(("team", key), partial(facts.team, self._desk.person, key))

    # --- What was meant --------------------------------------------------------

    async def project(self, named: str | None = None) -> str:
        """The project somebody named, or the one they are on."""
        mine = await self.projects()
        if named and not hearing.is_this(named):
            said = hearing.projects_in(named, mine) or hearing.titled(
                named, [entry for key, name in mine.items() for entry in ((key, name), (key, key))]
            )
            match list(dict.fromkeys(said)):
                case [key]:
                    return key
                case []:
                    raise NeedsAskingError("I can't find a project of yours by that name.")
                case several:
                    names = _choice([quoted(mine[key]) for key in several[:NAMED]])
                    raise NeedsAskingError(f"Which project do you mean: {names}?")
        here = self._desk.last_project
        if here is not None and here in mine:
            return here
        if len(mine) == 1:
            return next(iter(mine))
        if not mine:
            raise NeedsAskingError("You are not on any project yet.")
        raise NeedsAskingError("Which project do you mean?")

    async def _here(self) -> str | None:
        try:
            return await self.project()
        except NeedsAskingError:
            return None

    async def card_meant(self, said: str) -> CardDetail:
        """The one card somebody named, by number, by title or as "this"."""
        if hearing.is_this(said):
            reference = self._desk.page.card_ref or self._desk.last_card
            if reference is None or references.task_reference(reference) is None:
                raise NeedsAskingError("Which card do you mean?")
            return await self._card(reference)

        mine, here = await self.projects(), await self._here()
        if written := hearing.written_references(said, mine, None):
            return await self._one_of(await self._existing(written))

        titles: dict[str, str] = {}
        named = hearing.projects_in(said, mine)[:1]
        for key in named or ([here] if here else []):
            titles |= {card.reference: card.title for card in (await self._board(key)).cards}
        number = hearing.by_number(said, mine, here)
        numbered = await self._existing(number.references)
        among = titles.items()

        if numbered and not number.rest:
            # Nothing but a number: a reference, unless it is somebody's title too.
            also = hearing.titled(said, among, at_least=hearing.IN_FULL)
            also += hearing.titled(number.loosely, among)
            return await self._one_of(numbered | {card: titles[card] for card in also})

        # "The two cards" and "the one" say how many or that there is one, and not which.
        says_which = number.numbers or number.rest
        fits = hearing.titled(
            said, among, at_least=hearing.GOOD_ENOUGH if says_which else hearing.IN_FULL
        )
        if number.numbers and not fits:
            # The number may be what no title answers to.
            fits = hearing.titled(number.rest, among)
        if not fits and not numbered and says_which:
            raise _which({card: titles[card] for card in hearing.perhaps(said, among)})
        if number.one:
            # "The pager one" says no number, and "phase one" does. So a title
            # with a one in it is meant, and one with another number is not sure to be.
            ones = [card for card in fits if 1 in hearing.numbers_in(titles[card])]
            if not ones and any(hearing.numbers_in(titles[card]) for card in fits):
                raise _which({card: titles[card] for card in fits})
            fits = ones or fits
        if number.numbers:
            told = [card for card in fits if number.numbers <= hearing.numbers_in(titles[card])]
            told = told or [card for card in fits if card in numbered]
            if not told:
                # The words say one card and the number another, or only one of them says any.
                fits = fits or hearing.perhaps(number.rest, among)
                raise _which({card: titles[card] for card in fits} | numbered)
            fits = told
        return await self._one_of({card: titles[card] for card in fits})

    async def _existing(self, likely: Sequence[str]) -> dict[str, str]:
        """The title of each of these cards that there is."""
        found = {}
        for reference in likely[:GUESSES]:
            try:
                about = (await self._card(reference)).card
            except NotFoundError:
                continue
            found[about.reference] = about.title
        return found

    async def _one_of(self, found: Mapping[str, str]) -> CardDetail:
        if len(found) != 1:
            raise _which(found)
        return await self._card(next(iter(found)))

    async def goal_meant(self, said: str, project: str | None = None) -> tuple[BoardFact, GoalFact]:
        """The one goal somebody named, on the project they are on or named."""
        if hearing.is_this(said):
            on_page = _GOAL_PAGE.search(self._desk.page.path)
            reference = on_page.group(1).upper() if on_page else self._desk.last_goal
            if reference is None:
                raise NeedsAskingError("Which goal do you mean?")
            board = await self._board(await self.project(facts.key_of(reference)))
            found = [goal for goal in board.goals if goal.reference == reference]
        else:
            named = project or next(iter(hearing.projects_in(said, await self.projects())), None)
            board = await self._board(await self.project(named))
            found = [goal for goal in board.goals if goal.reference.lower() in said.lower()]
            names = [(goal, goal.name) for goal in board.goals]
            found = found or hearing.titled(said, names)
            if not found and (near := hearing.perhaps(said, names)):
                raise _which_goal(near)
        if len(found) == 1:
            return board, found[0]
        if not found:
            raise NeedsAskingError("I can't find that goal. What is it called?")
        raise _which_goal(found)

    # --- Asking ----------------------------------------------------------------

    async def people(self, project: str | None) -> Answer:
        return answers.people(await self.team(await self.project(project)))

    async def blocked(self, project: str | None) -> Answer:
        return answers.blocked(await self._board(await self.project(project)))

    async def cards(
        self,
        *,
        project: str | None,
        column: str | None,
        status: str | None,
        person: str | None,
        goal: str | None,
        due: Literal["today", "late"] | None,
        words: str | None,
    ) -> Answer:
        board = await self._board(await self.project(project))
        if column is not None:
            fits = hearing.titled(column, [(name, name) for name, _ in board.columns])
            if len(fits) != 1:
                names = ", ".join(quoted(name) for name, _ in board.columns)
                raise NeedsAskingError(f"I can't find that column. The columns are {names}.")
            column = fits[0]
        if goal is not None:
            goal = (await self.goal_meant(goal, board.key))[1].name
        mine = person is not None and hearing.compact(person) in ("me", "my", "mine", "i", "myself")
        return answers.cards(
            board,
            column=column,
            status=status,
            person=person,
            mine=self._desk.person.person_id if mine else None,
            goal=goal,
            due=due,
            words=words,
        )

    async def card(self, said: str) -> Answer:
        found = await self.card_meant(said)
        self._desk.last_card = found.card.reference
        return answers.card(found)

    async def agent_work(self, said: str) -> Answer:
        reference = (await self.card_meant(said)).card.reference
        self._desk.last_card = reference
        return answers.agent_work(
            await self._get(
                ("agent work", reference), partial(facts.agent_work, self._desk.person, reference)
            )
        )

    async def goal(self, said: str, project: str | None) -> Answer:
        board, found = await self.goal_meant(said, project)
        self._desk.last_goal = found.reference
        return answers.goal(board, found)

    async def goals(self, project: str | None) -> Answer:
        return answers.goals(await self._board(await self.project(project)))

    async def agents(self, project: str | None) -> Answer:
        return answers.agents(await self._board(await self.project(project)))

    async def plate(self, project: str | None) -> Answer:
        key = await self.project(project)
        plan = await self._get(("plan", key), partial(facts.plan, self._desk.person, key))
        return answers.plate(plan, await self._board(key), self._desk.person.person_id)

    async def report(self, said: str, project: str | None) -> Answer:
        key, day = await self.project(project), self._day(said)
        found = await self._get(
            ("report", key, day), partial(facts.report, self._desk.person, key, day)
        )
        return answers.report(found, self._desk.today)

    async def docs(self, question: str, project: str | None) -> Answer:
        """What the project's docs say to a question. Takes seconds.

        Raises:
            NoAnswerError: if they do not say, or could not be asked.
        """
        key = await self.project(project)
        found = await self._get(
            ("docs", key, question),
            partial(self._desk.library.ask, self._desk.person, key, question),
        )
        if not found.passages:
            raise NoAnswerError(answers.not_in_the_docs(found))
        return answers.from_the_docs(found)

    def _day(self, said: str) -> date:
        day = hearing.day_named(said, self._desk.today) if said else self._desk.today
        if day is None:
            raise NeedsAskingError("Which day do you mean?")
        if day > self._desk.today:
            raise NeedsAskingError("That day hasn't happened yet.")
        return day

    # --- Opening ---------------------------------------------------------------

    async def open_card(self, said: str) -> Opening:
        about = (await self.card_meant(said)).card
        self._desk.last_card = about.reference
        return Opening(
            Screen("card", ref=about.reference),
            f"Here is {about.reference}, {quoted(about.title)}.",
            answers.card_subject(about.reference, about.title),
        )

    async def open_goal(self, said: str, project: str | None) -> Opening:
        _, about = await self.goal_meant(said, project)
        self._desk.last_goal = about.reference
        return Opening(
            Screen("goal", ref=about.reference),
            f"Here is the goal {quoted(about.name)}.",
            answers.goal_subject(about),
        )

    async def open_area(self, area: Area, project: str | None) -> Opening:
        key = await self.project(project)
        name = quoted((await self.projects())[key])
        if area == "board":
            return Opening(Screen("board", project_key=key), f"Here is the {name} board.")
        if area == "vault":
            line = "Here is the vault. I can't read out what is in it."
            return Opening(Screen("area", project_key=key, area=area), line)
        return Opening(Screen("area", project_key=key, area=area), f"Here is {area} for {name}.")

    async def open_today(self, project: str | None) -> Opening:
        key = await self.project(project)
        return Opening(Screen("today", project_key=key), "Here is today.")

    async def open_report(self, said: str, project: str | None) -> Opening:
        key, day = await self.project(project), self._day(said)
        spoken = answers.day_said(day, self._desk.today)
        return Opening(
            Screen("report", project_key=key, day=day.isoformat()),
            f"Here is the report for {spoken}.",
        )


def _which(found: Mapping[str, str]) -> NeedsAskingError:
    """What to ask when it is not certain that one of these cards was meant."""
    if not found:
        return NeedsAskingError("I can't find that card. What is its number, or its title?")
    names = _choice([f"{card}, {quoted(title)}" for card, title in list(found.items())[:NAMED]])
    several = "More than one card fits. " if len(found) > 1 else ""
    return NeedsAskingError(f"{several}Do you mean {names}?")


def _which_goal(found: Sequence[GoalFact]) -> NeedsAskingError:
    names = _choice([quoted(goal.name) for goal in found[:NAMED]])
    return NeedsAskingError(f"Do you mean {names}?")


def _choice(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
