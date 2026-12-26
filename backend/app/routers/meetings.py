"""Meetings: starting and stopping them, reading them, and correcting what they did.

Who may do what is the services' to say, because half of it is not a role's: only
whoever started a meeting may pause it, whatever they are on the project. What
every route here shares is the first fence — a meeting on a project the caller is
not on is a 404 in the words of one that does not exist.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import resolved_project
from app.api.meeting_deps import (
    meeting_voice,
    resolved_meeting,
    resolved_meeting_change,
    resolved_meeting_question,
)
from app.api.paging import PageQuery
from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.db import Database, SessionDependency, database_of
from app.models.meeting import Meeting, MeetingChange, MeetingQuestion
from app.models.project import Project
from app.schemas.common import Acknowledged
from app.schemas.meetings import (
    MeetingAnswer,
    MeetingChangePage,
    MeetingChangeRead,
    MeetingLinePage,
    MeetingPage,
    MeetingQuestionPage,
    MeetingQuestionRead,
    MeetingRead,
    MeetingStart,
    MeetingStarted,
)
from app.services.meetings import changes, lines, meetings, questions
from app.services.meetings.voice import MeetingVoiceSessions
from app.services.paging import PageRequest

router = APIRouter(tags=["meetings"])

type _Responses = dict[int | str, dict[str, Any]]

_NOT_YOURS: _Responses = {403: {"description": "The caller did not start this meeting."}}
_NOT_YOURS_OR_ADMINS: _Responses = {
    403: {"description": "The caller neither started this meeting nor administers the project."}
}
_NO_VOICE: _Responses = {
    409: {"description": "The caller is already being listened to in a meeting."},
    503: {"description": "Voice is not set up here (`voice_off`), or cannot be reached."},
}


@router.get(
    "/projects/{project_ref}/meetings",
    response_model=MeetingPage,
    summary="List a project's meetings",
)
async def list_meetings(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> MeetingPage:
    """Newest first, a page at a time, each with its length and what came of it.

    Meetings can be read whether or not voice is set up.
    """
    items, after = await meetings.page(session, project, page)
    return MeetingPage(items=items, next=after)


@router.post(
    "/projects/{project_ref}/meetings",
    response_model=MeetingStarted,
    status_code=status.HTTP_201_CREATED,
    summary="Start a meeting",
    responses=_NO_VOICE,
)
async def start_meeting(
    body: MeetingStart,
    response: Response,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    voice: MeetingVoiceSessions = Depends(meeting_voice),
    database: Database = Depends(database_of),
) -> MeetingStarted:
    """Create a meeting and begin listening to it.

    Anyone on the project may, and there is no meeting until this is called: ask
    for the microphone first, so that a refused one leaves nothing behind.
    `voice.connection` is what the voice client connects with.
    """
    response.headers["Cache-Control"] = "no-store"  # it carries a short-lived credential
    return await meetings.start(database, session, principal, project, voice, body)


@router.get("/meetings/{meeting_id}", response_model=MeetingRead, summary="Get a meeting")
async def get_meeting(
    meeting: Meeting = Depends(resolved_meeting),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> MeetingRead:
    """One meeting, with its clock and its counts. A board socket says
    `meeting.changed` with this id when anything in it changes."""
    return await meetings.read(session, meeting)


@router.delete(
    "/meetings/{meeting_id}",
    response_model=Acknowledged,
    summary="Delete a meeting",
    responses=_NOT_YOURS_OR_ADMINS,
)
async def delete_meeting(
    meeting: Meeting = Depends(resolved_meeting),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    voice: MeetingVoiceSessions = Depends(meeting_voice),
) -> Acknowledged:
    """Delete its transcript, its list of changes and its questions.

    The cards keep everything that was done to them. Whoever started it may, and
    so may an admin of the project."""
    await meetings.delete(session, principal, meeting, voice)
    return Acknowledged()


@router.post(
    "/meetings/{meeting_id}/pause",
    response_model=MeetingRead,
    summary="Stop listening for now",
    responses=_NOT_YOURS,
)
async def pause_meeting(
    meeting: Meeting = Depends(resolved_meeting),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    voice: MeetingVoiceSessions = Depends(meeting_voice),
) -> MeetingRead:
    """End the voice session and stop the clock. Only whoever started the meeting
    may. Pausing one already paused changes nothing."""
    return await meetings.pause(session, principal, meeting, voice)


@router.post(
    "/meetings/{meeting_id}/resume",
    response_model=MeetingStarted,
    summary="Listen again",
    responses=_NOT_YOURS | _NO_VOICE,
)
async def resume_meeting(
    response: Response,
    meeting: Meeting = Depends(resolved_meeting),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    voice: MeetingVoiceSessions = Depends(meeting_voice),
    database: Database = Depends(database_of),
) -> MeetingStarted:
    """Start a new voice session on a paused meeting: the same transcript, and the
    clock from where it stood. Only whoever started the meeting may."""
    response.headers["Cache-Control"] = "no-store"
    return await meetings.resume(database, session, principal, meeting, voice)


@router.post(
    "/meetings/{meeting_id}/end",
    response_model=MeetingRead,
    summary="End a meeting",
    responses=_NOT_YOURS_OR_ADMINS,
)
async def end_meeting(
    meeting: Meeting = Depends(resolved_meeting),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    voice: MeetingVoiceSessions = Depends(meeting_voice),
) -> MeetingRead:
    """End it for good. Whoever started it may, and so may an admin of the project.

    Its changes can still be undone and its questions answered, with no time
    limit. Ending one already ended changes nothing."""
    return await meetings.end(session, principal, meeting, voice)


@router.get(
    "/meetings/{meeting_id}/lines",
    response_model=MeetingLinePage,
    summary="Read what was said",
)
async def list_meeting_lines(
    meeting: Meeting = Depends(resolved_meeting),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> MeetingLinePage:
    """In the order it was said, a page at a time. New lines are only ever added
    after the last, so `after` with the last one's id reads just what is new.

    A line's `text` and `state` can still change after it first appears: a stretch
    of speech that went on is the same line with more in it."""
    items, after = await lines.page(session, meeting, page)
    return MeetingLinePage(items=items, next=after)


@router.get(
    "/meetings/{meeting_id}/changes",
    response_model=MeetingChangePage,
    summary="Read what a meeting changed",
)
async def list_meeting_changes(
    meeting: Meeting = Depends(resolved_meeting),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> MeetingChangePage:
    """In the order the words behind them were heard, undone and refused ones among them."""
    items, after = await changes.page(session, meeting, page)
    return MeetingChangePage(items=items, next=after)


@router.get(
    "/meetings/{meeting_id}/questions",
    response_model=MeetingQuestionPage,
    summary="Read what a meeting asked",
)
async def list_meeting_questions(
    meeting: Meeting = Depends(resolved_meeting),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> MeetingQuestionPage:
    """In the order the words behind them were heard, answered ones among them."""
    items, after = await questions.page(session, meeting, page)
    return MeetingQuestionPage(items=items, next=after)


@router.post(
    "/meeting-changes/{change_id}/undo",
    response_model=MeetingChangeRead,
    summary="Undo a change a meeting made",
    responses={
        403: {"description": "The caller's role does not allow making this change by hand."},
        409: {
            "description": (
                "Nothing was undone: somebody has changed the same thing since "
                "(`changed_since`), a later change in this meeting has to be undone "
                "first (`later_change_first`), or whoever the card was assigned to before "
                "is no longer on the project (`assignee_gone`)."
            )
        },
    },
)
async def undo_meeting_change(
    change: MeetingChange = Depends(resolved_meeting_change),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> MeetingChangeRead:
    """Take back one block, all of it or none of it.

    A comment or checklist item is removed, a date, assignee or status goes back to
    what it was, and a new card is deleted with this meeting's later changes to it.
    An ordinary write by whoever asks, so it needs the permissions the write would.
    Undoing what is already undone changes nothing."""
    return await changes.undo(session, principal, change)


@router.post(
    "/meeting-changes/{change_id}/put-back",
    response_model=MeetingChangeRead,
    summary="Put back a change that was undone",
    responses={
        403: {"description": "The caller's role does not allow making this change by hand."},
        409: {
            "description": (
                "Nothing was put back: the card has gone or its own change is undone "
                "(`card_gone`), or whoever this gave a card to is no longer on the project "
                "(`assignee_gone`)."
            )
        },
    },
)
async def put_back_meeting_change(
    change: MeetingChange = Depends(resolved_meeting_change),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> MeetingChangeRead:
    """Apply the same block again, all of it or none of it.

    A new card comes back as a new card with a **new reference**, and with the
    changes that were struck through with it. Putting back what already stands
    changes nothing."""
    return await changes.put_back(session, principal, change)


@router.post(
    "/meeting-questions/{question_id}/answer",
    response_model=MeetingQuestionRead,
    summary="Answer a meeting's question",
    responses={
        403: {"description": "The caller's role does not allow making this change by hand."},
        409: {
            "description": (
                "Somebody has answered it already, or something said later has settled it "
                "(`question_answered`), or the agent has stopped waiting (`prompt_closed`)."
            )
        },
    },
)
async def answer_meeting_question(
    body: MeetingAnswer,
    question: MeetingQuestion = Depends(resolved_meeting_question),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> MeetingQuestionRead:
    """Do what was asked about, or leave it out. The first answer wins.

    `change_id` is the change that came of it, which has an Undo like any other.
    Sending an answer to an agent makes none: it cannot be taken back."""
    return await questions.answer(session, principal, question, body)


@router.post(
    "/meeting-questions/{question_id}/ask-again",
    response_model=MeetingQuestionRead,
    summary="Ask a question that was left out again",
    responses={
        403: {"description": "The caller's role does not allow making this change by hand."},
        409: {"description": "It was answered or settled, not left out (`question_answered`)."},
    },
)
async def ask_meeting_question_again(
    question: MeetingQuestion = Depends(resolved_meeting_question),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> MeetingQuestionRead:
    """What **Change** does beside "Left out". Asking one still open changes nothing."""
    return await questions.ask_again(session, principal, question)
