"""From what a model proposes to what the board is asked for.

Every rule a meeting has to keep is kept here, by code, whatever the model said:
a name is one member of the project or it is a question; a card is one card or it is
a question; a day is worked out and not taken on trust; a new card has somebody's
name on it; an agent is never told anything, only asked about. A quote is words of
the line, or the thing it was for did not come from this line and is not done.

**Nothing is done twice.** A sentence that goes on after a breath is a line of its
own, so a line is read beside the few before it, and a model that has just read
"Rahul will take the load test" may say so again. What an earlier line did is left
alone unless this one has something of its own to say about it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from typing import Final
from uuid import UUID

from app.models.meeting import TITLE_MAX_LENGTH, ChangeStatus, QuestionStatus
from app.services.commands.meetings import (
    AgentQuestion,
    AssigneePart,
    BlockedPart,
    CardChange,
    CardQuestion,
    ChecklistPart,
    CommentPart,
    DueDatePart,
    NewCard,
    Outcome,
    OwnerQuestion,
    Part,
    UnblockedPart,
)
from app.services.meetings.hearing import Lately
from app.services.meetings.surroundings import AgentWaiting, OpenCard, Somebody, Surroundings
from app.services.readmodels.meetings import (
    MeetingChangeRead,
    MeetingLineRead,
    MeetingQuestionRead,
    PartKind,
)
from app.voice.meeting import cards, dates, people
from app.voice.meeting.cards import Talk, Which, same_work
from app.voice.meeting.reading import Item, Kind, Reading, agent_handle, question_handle
from app.voice.meeting.words import fold, telling, tokens

_SOMEBODY_SAID: Final = (
    r"(?:said|says|say|thinks|think|mentioned|mentions|noted|notes|reported|reports|"
    r"confirmed|confirms|suggested|suggests|added|adds|asked|asks|reviewed it and said)"
)
_IN_THE_FIRST_PERSON: Final = re.compile(r"\b(i|i'm|i'll|i've|i'd|me|my|mine|myself)\b")

_NOT_FOR_A_MEETING: Final = re.compile(
    r"\b(?:delete|remove|cancel|archive|close|finish|complete|move|mark)\b\s+"
    r"(?:it|this|that|them|these|those|the card|the ticket|the task|card|ticket|[a-z]+[- ]?\d+|\d+)"
    r"(?!\s+(?:from|to) the\b)"
)
"""Moving, finishing, cancelling and deleting a card, which a meeting does not do and
does not write down on the card as something it was told either."""


@dataclass(frozen=True)
class Scene:
    """One line, with everything there is to read it by."""

    line: MeetingLineRead
    lately: Lately
    around: Surroundings
    today: date
    """Where whoever started the meeting is."""

    @cached_property
    def earlier(self) -> list[MeetingLineRead]:
        """The lines before this one. Any after it have not been said yet, as far as
        reading this one goes."""
        ids = [line.id for line in self.lately.lines]
        until = ids.index(self.line.id) if self.line.id in ids else len(ids)
        return self.lately.lines[:until]

    @cached_property
    def said(self) -> list[str]:
        return [line.text for line in [*self.earlier, self.line]]

    @cached_property
    def before(self) -> list[MeetingChangeRead]:
        """What the earlier lines did. Not what this one did when it was shorter,
        which it is being asked about again."""
        earlier = {line.id for line in self.earlier}
        return [change for change in self.lately.changes if change.line_id in earlier]

    @cached_property
    def cards(self) -> list[OpenCard]:
        """The cards something can be about: not one this very line made."""
        own = {
            change.task_id
            for change in self.lately.changes
            if change.line_id == self.line.id and change.is_new_card
        }
        return [card for card in self.around.cards if card.id not in own]

    @cached_property
    def talk(self) -> Talk:
        return Talk(
            key=self.around.key,
            lines=self.said,
            dealt_with=[
                {c.task_id for c in self.before if c.line_id == line.id and c.task_id is not None}
                for line in self.earlier
            ],
        )

    @cached_property
    def questions(self) -> list[MeetingQuestionRead]:
        """What this line could settle: the open questions, and again whatever it
        settled itself when it was shorter. Named again, that stays settled."""
        own = {
            change.question_id
            for change in self.lately.changes
            if change.line_id == self.line.id and change.question_id
        }
        ours = {asked.id for asked in self.lately.questions if asked.line_id == self.line.id}
        return [
            asked
            for asked in self.lately.questions
            if asked.line_id != self.line.id
            and (
                asked.status is QuestionStatus.OPEN
                or asked.id in own
                or (asked.status is QuestionStatus.SETTLED and asked.replaced_by in ours)
            )
        ]


def decide(scene: Scene, reading: Reading) -> list[Outcome]:
    """What a line leads to, in the order it was said."""
    return _Decision(scene, reading).outcomes()


class _Decision:
    def __init__(self, scene: Scene, reading: Reading) -> None:
        self._scene = scene
        self._items = [
            (item, quote)
            for item in reading.items
            if (quote := exactly(scene.line.text, item.quote)) is not None
        ]
        self._out: list[Outcome] = []

    def outcomes(self) -> list[Outcome]:
        does: dict[Kind, Callable[[Item, str], None]] = {
            Kind.NEW_TASK: self._task,
            Kind.WHICH_CARD: self._which_card,
            Kind.ANSWER_AGENT: self._agent,
        }
        for item, quote in self._items:
            does.get(item.kind, self._to_a_card)(item, quote)
        return self._out

    # --- A piece of work ---

    def _task(self, item: Item, quote: str) -> None:
        scene = self._scene
        asked = self._asked(item, "owner")
        if asked and item.text and asked.title and not telling(asked.title) & telling(item.text):
            asked = None  # it is another piece of work, whatever question it was tied to
        asked = asked or self._same_question(item.text)
        title = _title(asked.title if asked and asked.title else item.text)
        if not title or (asked is None and not self._was_said(title)):
            return
        person = self._person(item, quote)
        due = self._day(item)

        card = next((card for card in scene.cards if same_work(card.title, title)), None)
        if card is not None and asked is None:
            # It is on the board already, very likely because an earlier line put it there.
            parts: list[Part] = []
            if person is not None:
                parts.append(AssigneePart(person_id=person.id))
            if due is not None:
                parts.append(DueDatePart(due_date=due))
            self._change(card, parts, item, quote, None)
        elif person is not None:
            if asked is None and self._undone(title) and not self._says(title):
                return
            self._add(
                NewCard(
                    title=title,
                    assignee_id=person.id,
                    due_date=due or (asked.due_date if asked else None),
                    quote=quote,
                    settles=asked.id if asked else None,
                )
            )
        elif asked is not None:
            # Still nobody's. Worth asking again only if there is more to ask.
            if due is not None and due != asked.due_date:
                self._add(OwnerQuestion(title=title, due_date=due, quote=quote, settles=asked.id))
        elif not self._was_asked(title):
            self._add(OwnerQuestion(title=title, due_date=due, quote=quote))

    def _undone(self, title: str) -> bool:
        return any(
            change.is_new_card
            and change.status is ChangeStatus.UNDONE
            and same_work(change.task_title, title)
            for change in self._scene.before
        )

    def _was_asked(self, title: str) -> bool:
        """Whether an earlier line has asked about this, whatever came of it."""
        return any(
            asked.title and asked.line_id != self._scene.line.id and same_work(asked.title, title)
            for asked in self._scene.lately.questions
        )

    def _same_question(self, title: str) -> MeetingQuestionRead | None:
        return next(
            (
                asked
                for asked in self._scene.questions
                if asked.title and same_work(asked.title, title)
            ),
            None,
        )

    # --- A card there is ---

    def _to_a_card(self, item: Item, quote: str) -> None:
        if _NOT_FOR_A_MEETING.search(fold(quote)) and item.kind in (
            Kind.COMMENT,
            Kind.CHECKLIST_ITEM,
            Kind.BLOCK,
            Kind.UNBLOCK,
        ):
            return
        part = self._part(item, quote)
        if part is None:
            return
        which = self._which(item)
        asked = self._asked(item, "card")
        if which.sure:
            self._change(which.cards[0], [part], item, quote, asked)
            return
        if not which.cards or (item.kind is Kind.COMMENT and len(which.cards) == 1):
            # No card at all, or a remark a model has hung on one nobody mentioned.
            return
        if self._is_being_asked([part]):
            return
        question = CardQuestion(
            candidates=[card.id for card in which.cards],
            parts=[part],
            quote=quote,
            settles=asked.id if asked else None,
        )
        # Two things said of a card nobody can place are one question about it.
        same = next(
            (
                one
                for one in self._out
                if isinstance(one, CardQuestion) and set(one.candidates) == set(question.candidates)
            ),
            None,
        )
        if same is None:
            self._add(question)
        elif merged := _together(same.parts, [part]):
            self._out[self._out.index(same)] = same.model_copy(
                update={"parts": merged, "quote": self._span(same.quote, quote)}
            )

    def _part(self, item: Item, quote: str) -> Part | None:
        match item.kind:
            case Kind.COMMENT:
                text = self._comment(item.text, quote)
                return CommentPart(text=text) if text else None
            case Kind.CHECKLIST_ITEM:
                title = _title(item.text)
                return ChecklistPart(title=title) if title else None
            case Kind.DUE_DATE:
                day = self._day(item)
                return DueDatePart(due_date=day) if day else None
            case Kind.ASSIGN:
                person = self._person(item, quote)
                return AssigneePart(person_id=person.id) if person else None
            case Kind.BLOCK:
                person = self._person(item, quote)
                return BlockedPart(
                    reason=_sentence(item.text) or quote,
                    waiting_on=[person.id] if person else [],
                )
            case Kind.UNBLOCK:
                return UnblockedPart()
            case _:
                return None

    def _change(
        self,
        card: OpenCard,
        parts: Sequence[Part],
        item: Item,
        quote: str,
        asked: MeetingQuestionRead | None,
    ) -> None:
        """Write these to a card, in one block with whatever else this line says of it."""
        new = [part for part in parts if not self._is_done(card, part, item)]
        if not new:
            return
        settles = asked.id if asked else None
        for index, one in enumerate(self._out):
            if (
                isinstance(one, CardChange)
                and one.task_id == card.id
                and (settles is None or one.settles in (None, settles))
            ):
                self._out[index] = one.model_copy(
                    update={
                        "parts": _together(one.parts, new),
                        "quote": self._span(one.quote, quote),
                        "settles": one.settles or settles,
                    }
                )
                return
        self._add(CardChange(task_id=card.id, parts=new, quote=quote, settles=settles))

    def _is_done(self, card: OpenCard, part: Part, item: Item) -> bool:
        """Whether an earlier line did this, and this one only has it from there.

        Saying so again in so many words is something else: "Friday, as I said",
        after somebody has undone it, is Friday.
        """
        done = [
            row
            for change in self._scene.before
            if change.task_id == card.id
            for row in change.parts
        ]
        match part:
            case CommentPart():
                return any(
                    row.kind is PartKind.COMMENT and row.text and _alike(row.text, part.text)
                    for row in done
                )
            case ChecklistPart():
                return any(
                    row.kind is PartKind.CHECKLIST and row.text and same_work(row.text, part.title)
                    for row in done
                )
            case DueDatePart():
                return not self._says(item.when) and any(
                    row.kind is PartKind.DUE_DATE and row.after == part.due_date.isoformat()
                    for row in done
                )
            case AssigneePart():
                return not self._says(item.who) and any(
                    row.kind is PartKind.ASSIGNEE for row in done
                )
            case BlockedPart():
                return any(
                    row.kind is PartKind.STATUS and row.after == "blocked" for row in done
                ) and not self._says(part.reason)
            case UnblockedPart():
                return False

    # --- An answer to a question ---

    def _which_card(self, item: Item, quote: str) -> None:
        """ "The certificate one", to "Which card is this about?"."""
        asked = self._asked(item, "card")
        if asked is None:
            return
        which = self._which(item)
        wants = self._scene.lately.asked.get(asked.id)
        if which.sure and isinstance(wants, CardQuestion):
            self._add(
                CardChange(
                    task_id=which.cards[0].id, parts=wants.parts, quote=quote, settles=asked.id
                )
            )

    def _agent(self, item: Item, quote: str) -> None:
        """An answer for an agent. It is always asked about first."""
        agents = self._scene.around.agents
        agent = next(
            (one for index, one in enumerate(agents) if agent_handle(index) == item.question),
            None,
        )
        text = _sentence(item.text)
        if agent is None or not text:
            return
        asked = self._already_offered(agent)
        if asked is not None and _alike(asked.text, text):
            return
        self._add(
            AgentQuestion(
                task_id=agent.task_id,
                prompt_id=agent.prompt_id,
                text=text,
                quote=quote,
                settles=asked.id if asked else None,
            )
        )

    def _already_offered(self, agent: AgentWaiting) -> MeetingQuestionRead | None:
        for asked in self._scene.questions:
            wants = self._scene.lately.asked.get(asked.id)
            if isinstance(wants, AgentQuestion) and wants.prompt_id == agent.prompt_id:
                return asked
        return None

    # --- What was meant ---

    def _asked(self, item: Item, kind: str) -> MeetingQuestionRead | None:
        """The question a model says this answers, if there is one and it is that kind."""
        return next(
            (
                asked
                for index, asked in enumerate(self._scene.questions)
                if question_handle(index) == item.question and asked.kind.value == kind
            ),
            None,
        )

    def _person(self, item: Item, quote: str) -> Somebody | None:
        if not item.who or people.speaker_takes_it(self._scene.line.text, quote, item.who):
            return None
        return people.meant(item.who, self._scene.around.people, self._scene.said)

    def _day(self, item: Item) -> date | None:
        return dates.meant(item.when, self._scene.today, self._scene.said) if item.when else None

    def _which(self, item: Item) -> Which:
        besides: set[UUID] = set()
        if {"both", "all", "and"} & set(tokens(self._scene.line.text)):
            refs = {
                fold(ref) for one, _ in self._items if one.kind is item.kind for ref in one.cards
            }
            besides = {card.id for card in self._scene.cards if fold(card.reference) in refs}
        return cards.which(item.cards, self._scene.cards, self._scene.talk, besides=besides)

    def _is_being_asked(self, parts: Sequence[Part]) -> bool:
        """Whether an earlier line has asked which card this very thing is about."""
        for asked in self._scene.lately.questions:
            wants = self._scene.lately.asked.get(asked.id)
            if (
                asked.line_id != self._scene.line.id
                and isinstance(wants, CardQuestion)
                and all(part in wants.parts for part in parts)
            ):
                return True
        return False

    def _comment(self, text: str, quote: str) -> str:
        """What was said, as a statement of nobody's in particular.

        It is written under the name of whoever started the meeting, so "I reviewed
        it" would have them say so. Those are kept as the words that were heard.
        """
        text = re.sub(r"^from the meeting\b[^:]*:\s*", "", text.strip(), flags=re.IGNORECASE)
        names = {
            name
            for person in self._scene.around.people
            for name in (person.name, person.name.split()[0])
        }
        whoever = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        text = re.sub(
            rf"^(?:{whoever}|someone|somebody|they|he|she|we|i|the (?:speaker|team|group))\s+"
            rf"{_SOMEBODY_SAID}\s*(?:that\b|,|:)?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        if _IN_THE_FIRST_PERSON.search(fold(text)):
            return f"“{quote.strip()}”"
        return _sentence(text)

    def _was_said(self, title: str) -> bool:
        """Whether any of a title is out of somebody's mouth."""
        about = telling(title)
        return any(about & telling(line) for line in self._scene.said)

    def _says(self, words: str) -> bool:
        """Whether this very line says these, and not only the ones before it."""
        heard = set(tokens(self._scene.line.text))
        wanted = [word for word in tokens(words) if telling(word)] or tokens(words)
        return any(word in heard for word in wanted)

    # --- Putting it together ---

    def _add(self, outcome: Outcome) -> None:
        if outcome.settles is not None and any(one.settles == outcome.settles for one in self._out):
            outcome = outcome.model_copy(update={"settles": None})
            if isinstance(outcome, OwnerQuestion | CardQuestion | AgentQuestion):
                return
        self._out.append(outcome)

    def _span(self, one: str | None, other: str) -> str:
        """The words of the line from the first of these to the last."""
        if one is None:
            return other
        line = self._scene.line.text
        starts = [line.index(one), line.index(other)]
        ends = [line.index(one) + len(one), line.index(other) + len(other)]
        return line[min(starts) : max(ends)]


def exactly(line: str, quote: str) -> str | None:
    """The words of ``line`` that ``quote`` stands for, exactly as the line has them.

    A model will tidy a capital or a comma. What it hands over with most of its
    words elsewhere is not from this line.
    """
    wanted = quote.strip()
    if wanted and wanted in line:
        return wanted
    words = [re.escape(word) for word in re.findall(r"\w+", wanted)]
    if not words:
        return None
    loosely = re.search(r"\W+".join(words), line, flags=re.IGNORECASE)
    if loosely:
        return loosely.group()
    heard = set(tokens(line))
    here = [word for word in tokens(wanted) if word in heard]
    return line.strip() if len(here) * 5 >= len(tokens(wanted)) * 4 and here else None


def _together(parts: Sequence[Part], more: Sequence[Part]) -> list[Part]:
    """One block of both. Where they set the same thing it is the later that was
    meant: "Tuesday. No, Wednesday."."""
    kept = [part for part in parts if not any(_replaces(new, part) for new in more)]
    return [*kept, *more]


def _replaces(new: Part, old: Part) -> bool:
    if new == old:
        return True
    status = {"blocked", "unblocked"}
    if new.kind in status and old.kind in status:
        return True
    return new.kind == old.kind and new.kind in ("due_date", "assignee")


def _alike(one: str, other: str) -> bool:
    """Whether one of two remarks has nearly everything the other says."""
    a, b = telling(one), telling(other)
    return bool(a and b) and len(a & b) * 5 >= min(len(a), len(b)) * 4


def _title(text: str) -> str:
    text = " ".join(text.split()).strip(" .\"'“”\u2018\u2019")
    return (text[:1].upper() + text[1:])[:TITLE_MAX_LENGTH].strip()


def _sentence(text: str) -> str:
    return " ".join(text.split()).strip(' "“”')
