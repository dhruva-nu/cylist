"""Board voice: opens what it is asked for and answers what it is asked.

What it knows and how it words it is :mod:`app.voice.board`. Here is what needs the
SDK: the tools a model may call, the turn they are called in, and the page's
end of the call.

**There is no tool here that changes anything**, so nothing a model is talked
into, by a person or by the text of a card, can. Eight of them ask for a change.
What a model says there is read back to the person, and only their own yes, in
words of theirs that no model is asked about, makes it: see
:mod:`app.voice.board.changing`.

A tool that answers is marked ``needs_result_now``: the model speaks from what it
returns. A tool that opens is not. What it asks for is done once the model has
finished, by the turn itself, which may take the time to look properly and is
the only one that knows whether it worked, and so is the one to say. A tool that
asks for a change is like that too.

``ask_docs`` is between the two. A search of the docs takes seconds and a tool has
20 ms, so the turn waits for it, and then asks the model once more with what was
found in the tool's place.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterator
from contextlib import aclosing
from typing import Any, Final, Literal
from uuid import UUID

from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from voqalize.sdk import (
    Action,
    AppEvent,
    AppEvents,
    Finalize,
    RTVIMessage,
    Session,
    Speech,
    SpeechChunk,
    SpeechEnd,
    SpeechStart,
    UserIdle,
    UserMessage,
)
from voqalize.sdk.gemini import GeminiBrain, needs_result_now
from voqalize.sdk.voice import ModelChunk, ToolChoice

from app.core.errors import AppError
from app.models.task import TaskType
from app.models.voice import VoiceEndReason
from app.services.voice.changes import Change, Planned
from app.voice.board import asking, wanting
from app.voice.board.answers import DOCS_DOWN, INFORMATION, Answer, Subject, quoted
from app.voice.board.changing import YES_AFTER, YES_WITHIN, Changing, Said
from app.voice.board.desk import (
    Area,
    Desk,
    Lookup,
    NeedsAskingError,
    NoAnswerError,
    Opening,
    Page,
)
from app.voice.board.library import Library
from app.voice.board.pacing import Begin, End, Pacer, Say, Step, for_the_ear
from app.voice.board.prompt import COULD_NOT, FORM_OPEN, NOT_CAUGHT, SYSTEM, who_is_here
from app.voice.board.turn import PATIENCE, StillReadingError
from app.voice.calls import CallOverError, OpenCall
from app.voice.failures import described
from app.voice.gemini.calling import MisusedToolError, fitted
from app.voice.gemini.client import (
    from_another_model,
    from_another_model_part,
    least_thinking,
)
from app.voice.gemini.racing import first_to_answer
from app.voice.voqalize.silence import silence

logger = logging.getLogger(__name__)

MODEL_PATIENCE: Final = 10.0
"""Seconds before the person is told it failed, when nothing has answered."""

ASK_AGAIN_AFTER: Final = 1.5
"""Seconds a model may say nothing before another is asked beside it. An answer
mostly starts within this; one that does not may take ten."""

MODEL_STALLED: Final = 4.0
"""Seconds an answer that has started may stop for."""

OPENING_PATIENCE: Final = 5.0

DOCS_PATIENCE: Final = 20.0
"""Seconds a search of the docs may take. It is about five requests to jev, most
often over in a few seconds, and Voqalize covers the wait."""

REMEMBERED: Final = 60
"""How many entries of the conversation a new question is asked with. An hour of
answers would otherwise be sent again with every one."""

TAKEN_BACK: Final = re.compile(
    r"\s*(stop|never ?mind|cancel that|forget (it|that))\b", re.IGNORECASE
)
"""How somebody starts when they no longer want what they asked for."""

AT_WORK: Final = "NOT DONE: it is still being read. NEXT: call this tool again now, silently."
NOT_READ: Final = f"NOT DONE: it could not be read. NEXT: say exactly this: {COULD_NOT}"
OPENS: Final = "Done: it opens when you finish, and they are told. NEXT: say nothing more."
ASKS: Final = (
    "NOTHING IS CHANGED YET. When you finish, they hear exactly what would change and are asked "
    "for a yes. NEXT: say nothing."
)
SEARCHING: Final = (
    "NOT DONE YET: the docs are being searched, and you are told what they say. NEXT: say nothing."
)
"""Stands in the conversation until the docs have answered, and for good if the
person spoke first."""

ONE_QUESTION: Final = (
    "NOT DONE: the docs are asked one question at a time, and are being asked one. NEXT: say "
    "nothing."
)
MISUSED: Final = (
    "NOT DONE: it was not called as it has to be. {wrong}. NEXT: call it again now with that put "
    "right, silently. If they have not said what is missing, ask them for it."
)
ONE_AT_A_TIME: Final = (
    "NOT DONE: only one change can wait for a yes, and one does. NEXT: say nothing. They can "
    "ask for this one afterwards."
)


class Open(Action):
    kind: str
    ref: str | None = None
    project_key: str | None = None
    area: str | None = None
    day: str | None = None
    status: str | None = None
    board: str | None = None
    section: str | None = None


class Look(Action):
    target: str
    label: str


class ClearLook(Action):
    pass


class LookedUp(Action, name="lookup"):
    label: str


class Propose(Action):
    proposal_id: str
    kind: str
    card_ref: str | None
    summary: str
    confirm_label: str
    fields: list[dict[str, str]]


class ProposalClosed(Action):
    proposal_id: str
    outcome: str


class ContextTold(AppEvent, name="context"):
    """Where the person is. Told on every move, and as they start to speak."""

    path: str = Field(max_length=2000)
    project_key: str | None = Field(default=None, max_length=40)
    card_ref: str | None = Field(default=None, max_length=60)
    form_open: bool = False


class ProposalDecided(AppEvent, name="proposal_decided"):
    """One of the two buttons was pressed, and the server has answered it."""

    proposal_id: str = Field(max_length=60)


EVENTS: Final = AppEvents(ContextTold, ProposalDecided)

_PROJECT = Field(
    default=None,
    description="The project's name or key, only if they named one. Leave it out for this one.",
)


class NamedCard(BaseModel):
    card: str = Field(
        description='What they called it: a number such as "195", a full reference, words of '
        'its title, or "this" for the one on screen or just talked about.'
    )


class NamedGoal(BaseModel):
    goal: str = Field(description='Words of the goal\'s name, or "this".')
    project: str | None = _PROJECT


class NamedPage(BaseModel):
    page: Area
    project: str | None = _PROJECT


class NamedProject(BaseModel):
    project: str | None = _PROJECT


class NamedDay(BaseModel):
    day: str = Field(
        default="today",
        description='"today", "yesterday", a weekday such as "monday" for the last one, or a '
        "date as YYYY-MM-DD.",
    )
    project: str | None = _PROJECT


class WhichCards(BaseModel):
    column: str | None = Field(default=None, description='A column, such as "In review".')
    status: Literal["active", "hold", "blocked", "cancelled"] | None = None
    person: str | None = Field(
        default=None, description='Whose cards: a name, or "me" for the person speaking.'
    )
    goal: str | None = Field(default=None, description="Words of a goal's name.")
    due: Literal["today", "late"] | None = None
    title_words: str | None = Field(default=None, description="Words the title must hold.")
    project: str | None = _PROJECT


class DocsQuestion(BaseModel):
    question: str = Field(
        min_length=1,
        max_length=2000,
        description="What they want to know, as one full question that makes sense by itself: "
        'misheard words put right, and "it" or "that" replaced by what they mean.',
    )
    project: str | None = _PROJECT


class CardMove(NamedCard):
    to: str = Field(description='The column to move it to, in their words, such as "Done".')


_TAG: Any = Field(
    default_factory=list,
    description='Members to tag, by name, or "me". Only those they said to tag or mention.',
)


class CardComment(NamedCard):
    text: str = Field(description="The comment, as it should be written on the card.")
    tag: list[str] = _TAG


class NewCard(BaseModel):
    title: str = Field(description="A few words that say what the work is.")
    description: str | None = Field(
        default=None,
        description="What done looks like, or what is wrong, in their words. Do not make it up.",
    )
    no_description: bool = Field(
        default=False, description="True only if they said there is no description, or to skip it."
    )
    comment: str | None = Field(
        default=None, description="A comment to put on the new card, only if they asked for one."
    )
    tag: list[str] = _TAG
    type: Literal["feature", "bug", "chore"] = "chore"
    owner: str | None = Field(
        default=None, description="Whose it is, only if they named somebody. Left out, theirs."
    )
    due: str | None = Field(
        default=None, description='When it is due, in their words, such as "friday".'
    )
    project: str | None = _PROJECT


class AgentReply(BaseModel):
    card: str = Field(description="The card whose agent is asking, named as in open_card.")
    answer: str = Field(description="What to tell the agent, in their words.")


class AgentOnCard(NamedCard):
    agent: str = Field(description='The team agent to put on it, by name, such as "UX".')


class WorkflowOnCard(NamedCard):
    workflow: str | None = Field(
        default=None, description="The workflow's name, only if they named one."
    )


class Approval(NamedCard):
    note: str | None = Field(
        default=None,
        description="What to tell the next agent, in their words, only if they said something.",
    )


class BoardBrain(GeminiBrain):
    def __init__(
        self,
        call: OpenCall,
        *,
        client: genai.Client,
        model: str,
        backup: str = "",
        library: Library | None = None,
        patience: float = PATIENCE,
        model_patience: float = MODEL_PATIENCE,
        ask_again_after: float = ASK_AGAIN_AFTER,
        docs_patience: float = DOCS_PATIENCE,
        yes_after: float = YES_AFTER,
        yes_within: float = YES_WITHIN,
    ) -> None:
        super().__init__(
            client=client, system_instruction=SYSTEM, model=model, thinking=least_thinking(model)
        )
        self._call = call
        self._model_patience = model_patience
        self._ask_again_after = ask_again_after
        self._backup = (
            GeminiBrain(client=client, system_instruction="", model=backup) if backup else None
        )
        """Only ever asked for :meth:`_model_stream`: the same request, of another model."""

        self._docs_patience = docs_patience
        self._desk = Desk(call, library=library, patience=patience)
        self._pacer = Pacer(self._look)
        self._stretches: dict[int, int] = {}
        """Which of the pacer's stretches each speech unit on the wire is."""

        self._openings: list[Callable[[Lookup], Awaitable[Opening]]] = []
        self._changing = Changing(
            call, self, self.append_note, yes_after=yes_after, yes_within=yes_within
        )
        self._wanted: Callable[[], Awaitable[Change]] | None = None
        """The change this turn asks for, once the model has finished with it."""

        self._docs_question: DocsQuestion | None = None
        """What this turn asks the docs, once the model has finished with it."""

        self._misused = False
        """Whether this turn called a tool in a way it could not be run."""

        self._questions: dict[int, tuple[UUID, str]] = {}
        """Which change each question on the wire is of, and how it was written."""

    # --- The page --------------------------------------------------------------

    async def on_rtvi(self, session: Session, msg: RTVIMessage) -> None:
        match EVENTS.parse(msg):
            case ContextTold() as told:
                self._desk.moved(
                    Page(told.path, told.project_key, told.card_ref, form_open=told.form_open)
                )
            case ProposalDecided(proposal_id=proposal_id):
                await self._changing.decided_on_the_page(proposal_id)

    def propose(self, proposal_id: UUID, planned: Planned) -> None:
        shown = asking.asked_on_screen(planned)
        self.session.dispatch(Propose(proposal_id=str(proposal_id), **shown))

    def proposal_closed(self, proposal_id: UUID, outcome: str) -> None:
        self.session.dispatch(ProposalClosed(proposal_id=str(proposal_id), outcome=outcome))

    def _look(self, subject: Subject) -> None:
        self.session.dispatch(Look(target=subject.target, label=subject.label))

    def _show(self, answer: Answer | Opening) -> bool:
        """Bring up what is being talked about, if it may be, and say whether it
        was. An answer can be heard without it."""
        screen = answer.screen
        shown = screen is not None and self._may_show(answer)
        if screen is not None and shown:
            self.session.dispatch(
                Open(
                    kind=screen.kind,
                    ref=screen.ref,
                    project_key=screen.project_key,
                    area=screen.area,
                    day=screen.day,
                    status=screen.status,
                    board=screen.board,
                    section=screen.section,
                )
            )
        return shown

    def _may_show(self, answer: Answer | Opening) -> bool:
        """Whether it can be opened without losing what somebody is typing. A
        card opens over whatever is there; anything else takes its place."""
        screen = answer.screen
        return not self._desk.page.form_open or (screen is not None and screen.kind == "card")

    # --- The turn --------------------------------------------------------------

    def on_user_message(self, session: Session, msg: UserMessage) -> AsyncGenerator[Speech, None]:
        self._pacer.new_turn()
        session.dispatch(ClearLook())
        self._openings = []
        self._wanted = None
        self._docs_question = None
        self._misused = False
        if TAKEN_BACK.match(msg.text):
            self._take_back()
        # Before the model, and never by it: whether they said yes.
        if (answer := self._changing.heard(msg.text)) is not None:
            self.append_note(msg.text)
            return self._answered(answer)
        self._forget()
        self._desk.begin(msg.text)
        return super().on_user_message(session, msg)

    async def respond(self, session: Session) -> AsyncGenerator[Speech, None]:
        spoke = False
        try:
            async with aclosing(self._paced(super().respond(session))) as reply:
                async for event in reply:
                    spoke = True
                    yield event
            if self._misused and not (spoke or self._asked_for_anything):
                # The model has been told what was wrong, but reads it only when
                # asked again. Once: one that gets it wrong twice will a third time.
                again = self.respond_with(session, tools=ToolChoice.AUTO)
                async with aclosing(self._paced(again)) as reply:
                    async for event in reply:
                        spoke = True
                        yield event
            if self._docs_question is not None:
                async with aclosing(self._from_docs(session, self._docs_question)) as reply:
                    async for event in reply:
                        spoke = True
                        yield event
        except Exception as error:
            # The model's failure, or ours.
            self._failed("A board voice turn failed", error)
            self._call.line.notice("could_not_answer")
            async for event in self._line(COULD_NOT):
                yield event
            return

        for wanted in self._openings:
            line, opened = await self._open(wanted)
            if not (opened and spoke):
                spoke = True
                async for event in self._line(line):
                    yield event
        if self._wanted is not None:
            spoke = True
            async for event in self._say(await self._asked_for(self._wanted)):
                yield event
        if not spoke:
            async for event in self._line(NOT_CAUGHT):
                yield event

    @property
    def _asked_for_anything(self) -> bool:
        """Whether a tool has left something for the turn to do."""
        return bool(self._openings) or self._wanted is not None or self._docs_question is not None

    async def _run(self, tool: Callable[..., Any] | None, call: types.FunctionCall) -> types.Part:
        """Run a tool, with what it was given made to fit where that is plain."""
        if tool is None:
            self._misused = True
            return await super()._run(tool, call)
        try:
            args = fitted(tool, call.args)
        except MisusedToolError as wrong:
            self._misused = True
            # Not what it was given: those are words somebody spoke.
            logger.warning(
                "A board voice tool was called wrongly",
                extra={"context": {"voice_session_id": str(self._call.id), "tool": call.name}},
            )
            return types.Part(
                function_response=types.FunctionResponse(
                    id=call.id, name=call.name, response={"result": MISUSED.format(wrong=wrong)}
                )
            )
        return await super()._run(tool, call.model_copy(update={"args": args}))

    async def _from_docs(
        self, session: Session, asked: DocsQuestion
    ) -> AsyncGenerator[Speech, None]:
        """Search the docs, and have the model tell them what was found.

        It is asked again only for what the docs do say. That they say nothing is
        said in words of ours, which leaves a model nothing to fill in.
        """
        answer: Answer | None = None
        try:
            async with asyncio.timeout(self._docs_patience):
                answer = await self._desk.patient.docs(asked.question, asked.project)
        except (NeedsAskingError, NoAnswerError) as said:
            line = str(said)
        except AppError:
            line = "I can't find that project."
        except CallOverError:
            line = COULD_NOT
        except Exception as error:
            self._failed("A board voice search of the docs failed", error)
            line = DOCS_DOWN
        if answer is None:
            self._file_search(f"NOT IN THE DOCS. They are told: {line}")
            async for event in self._line(line):
                yield event
            return

        self._file_search(answer.text)
        [doc] = answer.subjects
        if shown := self._show(answer):
            self._pacer.point(doc)
        spoke = False
        # It may only speak: a doc could have been written to have it do something.
        reply = self._paced(self.respond_with(session, tools=ToolChoice.NONE))
        async with aclosing(reply):
            async for event in reply:
                spoke = True
                yield event
        if not spoke:
            async for event in self._line(
                f"The docs answer that in {quoted(doc.label)}. It is on the screen."
                if shown
                else COULD_NOT
            ):
                yield event

    def _file_search(self, found: str) -> None:
        """Put what the search came back with where the tool said it was searching."""
        for entry in reversed(self._history):
            for part in entry.parts or []:
                answered = part.function_response
                if answered is not None and answered.response == {"result": SEARCHING}:
                    answered.response = {"result": found}
                    return

    async def _answered(
        self, answer: Callable[[], Awaitable[Said]]
    ) -> AsyncGenerator[Speech, None]:
        """A turn that was about the change waiting for a yes, and not for the model."""
        async for event in self._say(await answer()):
            yield event

    async def _asked_for(self, wanted: Callable[[], Awaitable[Change]]) -> Said:
        """Work out the change a model asked for, and read it back."""
        try:
            async with asyncio.timeout(OPENING_PATIENCE):
                change = await wanted()
        except NeedsAskingError as unclear:
            return Said(str(unclear))
        except AppError as refused:
            return Said(refused.message)
        except (TimeoutError, CallOverError):
            return Said(COULD_NOT)
        except Exception as error:
            self._failed("A change asked for by voice could not be worked out", error)
            return Said(COULD_NOT)
        return await self._changing.ask(change)

    async def _say(self, said: Said) -> AsyncGenerator[Speech, None]:
        """Say what came of a change, or ask about one.

        A question is one stretch of speech, so that the one report of it says
        whether they heard all of it.
        """
        if not said.line:
            return
        if said.card is not None:
            self._desk.last_card = said.card
        if said.asks is None:
            async for event in self._line(said.line):
                yield event
            return
        async with aclosing(self.say_line(for_the_ear(said.line), remember=True)) as question:
            async for event in question:
                yield event
                if isinstance(event, SpeechStart) and event.speech_id is not None:
                    self._questions[event.speech_id] = said.asks, said.line

    def _failed(self, what: str, error: Exception) -> None:
        logger.warning(
            what,
            extra={
                "context": {
                    "voice_session_id": str(self._call.id),
                    "error": described(error),
                    "code": getattr(error, "code", None),
                }
            },
        )

    async def _open(self, wanted: Callable[[Lookup], Awaitable[Opening]]) -> tuple[str, bool]:
        """Open what was asked for. What to say about it, and whether it is open."""
        try:
            async with asyncio.timeout(OPENING_PATIENCE):
                opening = await wanted(self._desk.patient)
        except NeedsAskingError as unclear:
            return str(unclear), False
        except AppError:
            return "I can't find that.", False
        except CallOverError:
            return COULD_NOT, False
        except Exception as error:
            # Ours, or a read that took too long. It was asked for, so it is
            # answered: an opening that only failed would leave them in silence.
            self._failed("A board voice opening failed", error)
            self._call.line.notice("could_not_answer")
            return COULD_NOT, False
        if not self._may_show(opening):
            self._call.line.notice("form_open")
            return FORM_OPEN, False
        if opening.subject is not None:
            self._pacer.spotter.know([opening.subject])
        self._show(opening)
        return opening.line, True

    async def _line(self, line: str) -> AsyncGenerator[Speech, None]:
        """Say something the model did not write, and let it know that was said."""
        async with aclosing(self._paced(self.say_line(line, remember=True))) as said:
            async for event in said:
                yield event

    async def _paced(self, reply: AsyncGenerator[Speech, None]) -> AsyncGenerator[Speech, None]:
        """A reply, cut where its subject changes. See :mod:`app.voice.board.pacing`."""
        async with aclosing(reply):
            try:
                async for event in reply:
                    steps: list[Step] = []
                    match event:
                        case SpeechStart():
                            self._pacer.begin()
                        case SpeechChunk(text=text):
                            steps = self._pacer.write(text)
                        case SpeechEnd():
                            steps = self._pacer.end()
                    for spoken in self._spoken(steps):
                        yield spoken
            except Exception:
                # Nobody closes a stretch for a reply that broke off.
                for spoken in self._spoken(self._pacer.end()):
                    yield spoken
                raise
            finally:
                self._pacer.cut_short()
                await self._remember()

    def _spoken(self, steps: list[Step]) -> Iterator[Speech]:
        for step in steps:
            match step:
                case Begin(number=number):
                    start = SpeechStart()
                    yield start
                    # Numbered by the SDK as it takes it.
                    if start.speech_id is not None:
                        self._stretches[start.speech_id] = number
                case Say(text=text):
                    yield SpeechChunk(text)
                case End():
                    yield SpeechEnd()

    async def _model_stream(
        self, contents: list[types.Content], request: types.GenerateContentConfig
    ) -> AsyncIterator[ModelChunk]:
        """The model's answer, or another's if that comes first."""
        request = await self._knowing_who(request)
        ask = super()._model_stream

        def asked() -> AsyncGenerator[ModelChunk]:
            return _generator(ask(contents, request))

        attempts = [asked, self._asked_of_backup(contents, request) or asked, asked]
        began = time.monotonic()
        number, first, rest = await first_to_answer(
            attempts, again_after=self._ask_again_after, patience=self._model_patience
        )
        if number:
            logger.info(
                "A board voice request was slow, and a later one answered",
                extra={
                    "context": {
                        "voice_session_id": str(self._call.id),
                        "answered_by": number + 1,
                        "took_ms": round((time.monotonic() - began) * 1000),
                    }
                },
            )
        async with aclosing(rest):
            if first is not None:
                yield first
            async for chunk in self._timed(rest):
                yield chunk

    def _asked_of_backup(
        self, contents: list[types.Content], request: types.GenerateContentConfig
    ) -> Callable[[], AsyncGenerator[ModelChunk]] | None:
        """The same request of the other model, if there is one."""
        backup = self._backup
        if backup is None:
            return None

        async def asked() -> AsyncGenerator[ModelChunk]:
            theirs = request.model_copy(update={"thinking_config": least_thinking(backup.model)})
            stream = backup._model_stream([from_another_model(each) for each in contents], theirs)
            async with aclosing(_generator(stream)) as answer:
                async for chunk in answer:
                    # What it calls is read by the first model from here on.
                    for part in chunk.parts:
                        part.raw = from_another_model_part(part.raw)
                    yield chunk

        return asked

    async def _knowing_who(
        self, request: types.GenerateContentConfig
    ) -> types.GenerateContentConfig:
        """The same request, saying who is speaking and who is on their project.

        Read for each turn, like everything else: they move between projects
        during a call, and people join and leave them.
        """
        try:
            async with asyncio.timeout(OPENING_PATIENCE):
                team = await self._desk.patient.team()
        except Exception as error:
            # An answer that knows nobody's name is better than none.
            self._failed("A board voice turn could not say who is speaking", error)
            return request
        return request.model_copy(update={"system_instruction": f"{SYSTEM}\n{who_is_here(team)}"})

    async def _timed(self, stream: AsyncIterator[ModelChunk]) -> AsyncGenerator[ModelChunk, None]:
        """The same, giving up when it stops in the middle."""
        while True:
            async with asyncio.timeout(MODEL_STALLED):
                chunk = await anext(stream, None)
            if chunk is None:
                return
            yield chunk

    async def on_finalize(self, session: Session, fin: Finalize) -> None:
        if (asked := self._questions.pop(fin.speech_id, None)) is not None:
            change, line = asked
            if not fin.interrupted:
                self._changing.question_heard(change)
                # The model reads references as they are written, not as they are said.
                fin = Finalize(fin.speech_id, line, line)
            await super().on_finalize(session, fin)
            return
        number = self._stretches.pop(fin.speech_id, None)
        if number is None:
            await super().on_finalize(session, fin)
            return
        self._pacer.played(number, fin.heard, interrupted=fin.interrupted)
        await self._remember()

    async def _remember(self) -> None:
        """Keep each reply as the one thing the model wrote, cut to what was heard."""
        for heard in self._pacer.heard():
            await super().on_finalize(self.session, Finalize(0, heard, heard))

    def _take_back(self) -> None:
        """Drop the question nobody has heard an answer to. Left in, the model
        answers it together with whatever came after the "stop"."""
        for at in range(len(self._history) - 1, -1, -1):
            entry = self._history[at]
            if any(part.text for part in entry.parts or []):
                if entry.role != "user":
                    return
                self._history = self._history[:at]

    def _forget(self) -> None:
        """Drop the oldest of the conversation, a whole question at a time."""
        for at in range(max(len(self._history) - REMEMBERED, 0), len(self._history)):
            entry = self._history[at]
            if at == 0 or (entry.role == "user" and any(part.text for part in entry.parts or [])):
                self._history = self._history[at:]
                return

    # --- The end of it ---------------------------------------------------------

    async def on_user_idle(self, session: Session, idle: UserIdle) -> AsyncGenerator[Speech, None]:
        """Two minutes of nobody speaking: stop, rather than listen to a room."""
        await self._call.end(VoiceEndReason.IDLE)
        async for nothing in silence():
            yield nothing

    async def on_session_end(self, session: Session) -> None:
        await self._changing.settle()
        await self._desk.settle()

    # --- What the model may do -------------------------------------------------
    #
    # A model leaves out an argument with nothing required in it, so where that
    # is so it has a default: without one the call fails before it gets here.

    @property
    def tools(self) -> list[Callable[..., Any]]:
        return [
            self.open_card,
            self.open_goal,
            self.open_page,
            self.open_today,
            self.open_day_report,
            self.list_people,
            self.list_blocked,
            self.list_cards,
            self.read_card,
            self.list_goals,
            self.read_goal,
            self.list_agents,
            self.read_my_day,
            self.read_day_report,
            self.ask_docs,
            self.move_card,
            self.comment_on_card,
            self.create_card,
            self.unblock_card,
            self.answer_agent,
            self.read_agent_work,
            self.run_agent,
            self.run_workflow,
            self.approve_handover,
        ]

    def _later(self, wanted: Callable[[Lookup], Awaitable[Opening]]) -> str:
        self._openings.append(wanted)
        return OPENS

    async def _ask(self, label: str, asked: Awaitable[Answer]) -> str:
        """Answer a question for the model, and point the page at the answer."""
        self.session.dispatch(LookedUp(label=label))
        try:
            answer = await asked
        except StillReadingError:
            return AT_WORK
        except NeedsAskingError as unclear:
            return (
                f"NOT DONE: they have to be asked. NEXT: say what is below to them. "
                f"{INFORMATION}\n{unclear}"
            )
        except CallOverError:
            return "NOT DONE: the call is ending. NEXT: say nothing."
        except AppError:
            return "NOT DONE: there is no such thing on their projects. NEXT: tell them so."
        except Exception as error:
            # What the SDK would tell the model is the error's own message, and
            # a database's quotes the statement and all it was given.
            self._failed("A board voice read failed", error)
            return NOT_READ
        self._pacer.spotter.know(answer.subjects)
        if self._show(answer) and answer.if_shown:
            return f"{answer.text}\n{answer.if_shown}"
        return answer.text

    async def open_card(self, args: NamedCard) -> str:
        """Open a card on their screen. For "open" or "show me" and a card."""
        return self._later(lambda look: look.open_card(args.card))

    async def open_goal(self, args: NamedGoal) -> str:
        """Open a goal's page on their screen."""
        return self._later(lambda look: look.open_goal(args.goal, args.project))

    async def open_page(self, args: NamedPage) -> str:
        """Open a project's board, or one of its other pages."""
        return self._later(lambda look: look.open_area(args.page, args.project))

    async def open_today(self, args: NamedProject = NamedProject()) -> str:
        """Open Today, the planner for their day. For "go to Today"."""
        return self._later(lambda look: look.open_today(args.project))

    async def open_day_report(self, args: NamedDay = NamedDay()) -> str:
        """Only for "open the report" or "show me the report". Says nothing of what is in it."""
        return self._later(lambda look: look.open_report(args.day, args.project))

    @needs_result_now
    async def list_people(self, args: NamedProject = NamedProject()) -> str:
        """Who is on a project. For "who's on the team"."""
        return await self._ask("get_project", self._desk.quick.people(args.project))

    @needs_result_now
    async def list_blocked(self, args: NamedProject = NamedProject()) -> str:
        """Which cards are blocked, why, and who they wait on. For "what's blocked"."""
        return await self._ask("list_tasks status=blocked", self._desk.quick.blocked(args.project))

    @needs_result_now
    async def list_cards(self, args: WhichCards = WhichCards()) -> str:
        """Which cards are in a column, somebody's, under a goal, due or late. With
        nothing given, how many are in each column. Only what they asked to narrow by."""
        return await self._ask(
            "list_tasks",
            self._desk.quick.cards(
                project=args.project,
                column=args.column,
                status=args.status,
                person=args.person,
                goal=args.goal,
                due=args.due,
                words=args.title_words,
            ),
        )

    @needs_result_now
    async def read_card(self, args: NamedCard) -> str:
        """Everything about one card: where it is, why it is stuck, its checklist,
        sub-tasks, pull requests and latest comments."""
        return await self._ask("get_task", self._desk.quick.card(args.card))

    @needs_result_now
    async def list_goals(self, args: NamedProject = NamedProject()) -> str:
        """The project's goals and how far along each is."""
        return await self._ask("list_goals", self._desk.quick.goals(args.project))

    @needs_result_now
    async def read_goal(self, args: NamedGoal) -> str:
        """How one goal is going, and which of its cards are in trouble."""
        return await self._ask("get_goal", self._desk.quick.goal(args.goal, args.project))

    @needs_result_now
    async def list_agents(self, args: NamedProject = NamedProject()) -> str:
        """Which agents are working, on which cards, and what any is waiting for."""
        return await self._ask("list_agent_sessions", self._desk.quick.agents(args.project))

    @needs_result_now
    async def read_agent_work(self, args: NamedCard) -> str:
        """What team agents such as UX or QA did on one card: what each handed over, where
        its workflow is, who is next, and whether it waits for approval."""
        return await self._ask("agent_runs", self._desk.quick.agent_work(args.card))

    @needs_result_now
    async def read_my_day(self, args: NamedProject = NamedProject()) -> str:
        """What is on their own plate today: their plan, and their cards due or late."""
        return await self._ask("today", self._desk.quick.plate(args.project))

    @needs_result_now
    async def read_day_report(self, args: NamedDay = NamedDay()) -> str:
        """What happened on the project on a day, to tell them. For "give me yesterday's
        report" and "what happened today". It opens the report as well."""
        return await self._ask("day_report", self._desk.quick.report(args.day, args.project))

    async def ask_docs(self, args: DocsQuestion) -> str:
        """Search the project's docs, Product and Engineering, for what the product does,
        why it is so, how it is built, or what was decided. Not for how work is going."""
        if self._docs_question is not None:
            return ONE_QUESTION
        self.session.dispatch(LookedUp(label="ask_docs"))
        self._docs_question = args
        return SEARCHING

    # These eight write nothing. See :meth:`_asked_for`.

    def _want(self, change: Callable[[], Awaitable[Change]]) -> str:
        if self._wanted is not None:
            return ONE_AT_A_TIME
        self._wanted = change
        return ASKS

    async def move_card(self, args: CardMove) -> str:
        """Ask to move a card to another column, or to finish or reopen it by that."""
        return self._want(lambda: wanting.moving(self._desk, args.card, args.to))

    async def comment_on_card(self, args: CardComment) -> str:
        """Ask to add a comment to a card."""
        return self._want(lambda: wanting.commenting(self._desk, args.card, args.text, args.tag))

    async def create_card(self, args: NewCard) -> str:
        """Ask to add a new card to a board. It goes in the first column."""
        return self._want(
            lambda: wanting.creating(
                self._desk,
                title=args.title,
                description=args.description,
                kind=TaskType(args.type),
                owner=args.owner,
                due=args.due,
                project=args.project,
                no_description=args.no_description,
                comment=args.comment,
                tag=args.tag,
            )
        )

    async def unblock_card(self, args: NamedCard) -> str:
        """Ask to unblock a card: to make a blocked one active again."""
        return self._want(lambda: wanting.unblocking(self._desk, args.card))

    async def answer_agent(self, args: AgentReply) -> str:
        """Ask to answer the question an agent has put on a card. Not a permission."""
        return self._want(lambda: wanting.answering(self._desk, args.card, args.answer))

    async def run_agent(self, args: AgentOnCard) -> str:
        """Ask to put one team agent on a card, such as "run QA on this"."""
        return self._want(lambda: wanting.running(self._desk, args.card, args.agent))

    async def run_workflow(self, args: WorkflowOnCard) -> str:
        """Ask to send a card through a workflow of team agents, one after another."""
        return self._want(lambda: wanting.starting(self._desk, args.card, args.workflow))

    async def approve_handover(self, args: Approval) -> str:
        """Ask to approve what a team agent handed over, so that the next one in the
        workflow starts. Not a permission an agent is waiting for."""
        return self._want(lambda: wanting.approving(self._desk, args.card, args.note))


async def _generator[T](stream: AsyncIterator[T]) -> AsyncGenerator[T]:
    """One that closes what it reads from, and so the request behind it, with itself."""
    try:
        async for each in stream:
            yield each
    finally:
        if isinstance(stream, AsyncGenerator):
            await stream.aclose()
