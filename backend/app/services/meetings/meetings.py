"""One meeting: starting it, stopping it, its clock, and who may do which."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, Integer, Select, exists, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal, Via, in_meeting
from app.core.clock import now
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, Reason
from app.core.ids import uuid7
from app.core.timezones import zone_for
from app.db import Database, flush_or_refuse, lock_row, publish_into
from app.models.activity import Channel, EntityType, Verb
from app.models.meeting import (
    ChangeStatus,
    Meeting,
    MeetingChange,
    MeetingPhase,
    MeetingQuestion,
    PauseReason,
    QuestionStatus,
)
from app.models.person import Person
from app.models.project import Project, ProjectMember
from app.realtime.events import MeetingChanged
from app.services import activity, projects, roles
from app.services.commands.meetings import MeetingStart
from app.services.meetings.voice import MeetingVoiceSessions
from app.services.paging import PageRequest, keyset
from app.services.readmodels.meetings import MeetingPersonRead, MeetingRead, MeetingStarted
from app.services.voice.gateway import LONGEST_SESSION

logger = logging.getLogger(__name__)

FORGOTTEN_AFTER = timedelta(hours=12)
"""How long a meeting may stay paused before it is taken to be over."""

LISTENS_FOR = LONGEST_SESSION
"""The longest a meeting is listened to without being resumed, which is the longest
a voice session lasts. Its clock counts no further."""

OVERDUE_AFTER = LISTENS_FOR + timedelta(minutes=5)
"""When a meeting still live has been left that way: the voice session it is heard
through has been over for minutes, and whoever should have said so has gone."""


# --- Finding one ---------------------------------------------------------------


async def reachable(session: AsyncSession, principal: Principal, meeting_id: UUID) -> Meeting:
    """A meeting by id, if the caller may see its project.

    Raises:
        NotFoundError: if there is none, or it is on a project out of reach. The
            two are one answer, as they are for a project.
    """
    refusal = NotFoundError("No meeting with that id.")
    meeting = await session.get(Meeting, meeting_id)
    if meeting is None:
        raise refusal
    await projects.require_reachable(session, meeting.project_id, principal, refusal)
    return meeting


async def lock(session: AsyncSession, meeting_id: UUID, *, adding_card: bool = False) -> Meeting:
    """A meeting read fresh, and held until this transaction ends.

    Everything done to a meeting takes turns on this row, which is what lets each
    check that nothing has happened since — a pause, an answer, an undo — and
    then act on it. The project is taken first, for the reason in the package's
    note: gently, so that nobody else's writes wait, unless a card is about to be
    numbered, which needs it outright. A transaction that took it gently and
    wanted it outright later could deadlock with another doing the same, so
    whoever adds a card says so here.

    Raises:
        NotFoundError: if the meeting has been deleted.
    """
    await session.flush()
    project_id = await session.scalar(select(Meeting.project_id).where(Meeting.id == meeting_id))
    if project_id is not None:
        if adding_card:
            await lock_row(session, Project, project_id)
        else:
            await session.execute(
                select(Project.id)
                .where(Project.id == project_id)
                .with_for_update(read=True, key_share=True)
            )
        meeting = await session.get(
            Meeting, meeting_id, with_for_update=True, populate_existing=True
        )
        if meeting is not None:
            return meeting
    raise NotFoundError("No meeting with that id.")


async def live_for(session: AsyncSession, person_id: UUID) -> Meeting | None:
    """The meeting this person is being listened to in, wherever it is.

    There is at most one. Whoever starts any other voice session asks this first.
    One on a project they have been taken off is not theirs to be told about, and
    nothing said in it is being written down any more, so it does not count.
    """
    found: Meeting | None = await session.scalar(
        select(Meeting).where(
            Meeting.started_by_id == person_id,
            Meeting.phase == MeetingPhase.LIVE,
            _is_on_its_project(person_id),
        )
    )
    return found


def _is_on_its_project(person_id: UUID) -> ColumnElement[bool]:
    return exists().where(
        ProjectMember.project_id == Meeting.project_id, ProjectMember.person_id == person_id
    )


def provenance(meeting: Meeting) -> Via:
    """What the trail says about anything done in this meeting, or to its changes."""
    return in_meeting(meeting.id, meeting.title)


def announce(session: AsyncSession, meeting: Meeting) -> None:
    """Tell whoever has this meeting open that something in it is different."""
    publish_into(session, MeetingChanged(project_id=meeting.project_id, meeting_id=meeting.id))


# --- The clock -----------------------------------------------------------------


def listened_ms(meeting: Meeting, at: datetime) -> int:
    """Where the meeting's clock stood at a moment, counting only time listened.

    For a moment before listening last stopped it runs backwards from there, which
    is where words that arrive just after a pause belong. It never goes below zero,
    and a meeting left live counts no more than the hour it can have been heard for.
    """
    if meeting.listening_since is not None:
        since = _ms(min(at - meeting.listening_since, LISTENS_FOR))
    elif meeting.stopped_at is not None and at < meeting.stopped_at:
        since = -_ms(meeting.stopped_at - at)
    else:
        since = 0
    return max(0, meeting.listened_ms + since)


def _ms(span: timedelta) -> int:
    return round(span.total_seconds() * 1000)


def _stop_listening(meeting: Meeting, at: datetime) -> None:
    if meeting.listening_since is None:
        return
    at = min(at, meeting.listening_since + LISTENS_FOR)
    meeting.listened_ms = listened_ms(meeting, at)
    meeting.listening_since = None
    meeting.stopped_at = at


# --- Starting and stopping -----------------------------------------------------


async def start(
    database: Database,
    session: AsyncSession,
    principal: Principal,
    project: Project,
    voice: MeetingVoiceSessions,
    data: MeetingStart,
) -> MeetingStarted:
    """Create a meeting that is already being listened to.

    The voice session comes first and the row second. A meeting exists because it
    is being heard, so one whose microphone could not be put through never did.

    Raises:
        ForbiddenError: if nobody in the directory is asking.
        UnprocessableRequestError: if somebody named is not on the project, or the
            time zone is not one.
        ConflictError: if this person is already being listened to in a meeting.
        ServiceUnavailableError: if voice is off, or cannot be reached.
    """
    person_id = _somebody(principal)
    people = await projects.require_members(session, project.id, list(dict.fromkeys(data.people)))
    zone = zone_for(data.timezone).key
    await _refuse_second(database, session, voice, person_id)

    meeting_id = uuid7()
    connection = await voice.open(
        database,
        session,
        principal,
        project_id=project.id,
        meeting_id=meeting_id,
        timezone=zone,
    )
    try:
        began = now()
        meeting = Meeting(
            id=meeting_id,
            project_id=project.id,
            title=data.title,
            started_by_id=person_id,
            timezone=zone,
            phase=MeetingPhase.LIVE,
            voice_session_id=connection.voice_session_id,
            started_at=began,
            listened_ms=0,
            listening_since=began,
            line_counter=0,
            change_counter=0,
            people=people,
        )
        session.add(meeting)
        await flush_or_refuse(session, already_listening())
        await session.refresh(meeting, ["project", "started_by", "people"])
        await _record(session, principal, Verb.MEETING_STARTED, meeting)
        announce(session, meeting)
        read_back = await read(session, meeting)
    except BaseException:
        await _hang_up(database, voice, connection.voice_session_id)
        raise
    return MeetingStarted(meeting=read_back, voice=connection)


async def resume(
    database: Database,
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    voice: MeetingVoiceSessions,
) -> MeetingStarted:
    """Listen again, through a new voice session, with the clock where it stood.

    Raises:
        ForbiddenError: if anybody but whoever started it asks.
        ConflictError: if it has ended, is still being listened to, or this person
            is being listened to in another one.
        ServiceUnavailableError: if voice is off, or cannot be reached.
    """
    person_id = _somebody(principal)
    _only_the_starter(principal, meeting, "resume")
    _refuse_unpaused(meeting)
    await _refuse_second(database, session, voice, person_id)

    connection = await voice.open(
        database,
        session,
        principal,
        project_id=meeting.project_id,
        meeting_id=meeting.id,
        timezone=meeting.timezone,
    )
    try:
        # Read again under the lock: opening a voice session waits on somebody
        # else's network, and the meeting may have been ended in the meantime.
        meeting = await lock(session, meeting.id)
        _refuse_unpaused(meeting)
        meeting.phase = MeetingPhase.LIVE
        meeting.voice_session_id = connection.voice_session_id
        meeting.listening_since = now()
        meeting.stopped_at = None
        meeting.paused_at = None
        meeting.pause_reason = None
        await flush_or_refuse(session, already_listening())
        announce(session, meeting)
        read_back = await read(session, meeting)
    except BaseException:
        await _hang_up(database, voice, connection.voice_session_id)
        raise
    return MeetingStarted(meeting=read_back, voice=connection)


async def pause(
    session: AsyncSession, principal: Principal, meeting: Meeting, voice: MeetingVoiceSessions
) -> MeetingRead:
    """Stop listening until it is resumed. Not something the trail records.

    Raises:
        ForbiddenError: if anybody but whoever started it asks.
    """
    _only_the_starter(principal, meeting, "pause")
    meeting = await lock(session, meeting.id)
    if meeting.phase is MeetingPhase.LIVE:
        await _close_voice(session, meeting, voice)
        await _pause(session, meeting, PauseReason.PRESSED)
    elif meeting.pause_reason is PauseReason.CONNECTION_LOST:
        # The page lets go of the microphone before it says Pause, and the call was
        # seen to close first. It was not lost: they stopped it.
        meeting.pause_reason = PauseReason.PRESSED
        await session.flush()
        announce(session, meeting)
    return await read(session, meeting)


async def voice_ended(
    session: AsyncSession, voice_session_id: UUID, reason: PauseReason
) -> Meeting | None:
    """The voice session a meeting was heard through has gone: pause the meeting.

    For the voice services, which say so in the transaction that ends the session —
    a dropped connection, a closed page, the longest a session may last. They hold
    the meeting (:func:`lock`) before the session, which is the order a pause or an
    end pressed at the same moment takes the two in. Nobody's request, so nobody is
    checked. Does nothing for a session no meeting is listening through any more,
    which is every one that ended because its meeting was paused.
    """
    meeting_id = await session.scalar(
        select(Meeting.id).where(Meeting.voice_session_id == voice_session_id)
    )
    if meeting_id is None:
        return None
    meeting = await lock(session, meeting_id)
    if meeting.phase is not MeetingPhase.LIVE or meeting.voice_session_id != voice_session_id:
        return None
    await _pause(session, meeting, reason)
    return meeting


async def end(
    session: AsyncSession, principal: Principal, meeting: Meeting, voice: MeetingVoiceSessions
) -> MeetingRead:
    """End a meeting for good.

    Raises:
        ForbiddenError: if the caller neither started it nor administers the project.
    """
    await _starter_or_admin(session, principal, meeting, "end")
    meeting = await lock(session, meeting.id)
    if meeting.phase is not MeetingPhase.ENDED:
        await _close_voice(session, meeting, voice)
        await _end(session, principal, meeting)
    return await read(session, meeting)


async def pause_overdue(database: Database, *, at: datetime | None = None) -> int:
    """Pause every meeting still live after its voice session must have ended.

    Whoever notices a voice session ending says so (:func:`voice_ended`), unless
    their process has died. Its meeting would then be live for good: never ended,
    its words never deleted, and in the way of the next one. Returns how many.
    """
    since = (at or now()) - OVERDUE_AFTER

    async def act(session: AsyncSession, meeting: Meeting) -> bool:
        if meeting.listening_since is None or meeting.listening_since > since:
            return False
        await _pause(session, meeting, PauseReason.TIME_LIMIT)
        return True

    overdue = select(Meeting.id).where(
        Meeting.phase == MeetingPhase.LIVE, Meeting.listening_since <= since
    )
    return await _one_by_one(database, overdue, act)


async def end_forgotten(database: Database, *, at: datetime | None = None) -> int:
    """End every meeting that has been paused for twelve hours. Returns how many.

    Recorded under whoever started it, since the trail names a person for
    everything on a project, in a sentence that says it ended itself.
    """
    since = (at or now()) - FORGOTTEN_AFTER

    async def act(session: AsyncSession, meeting: Meeting) -> bool:
        if meeting.paused_at is None or meeting.paused_at > since:
            return False
        await _end(session, _as_the_starter(meeting), meeting, forgotten=True)
        return True

    forgotten = select(Meeting.id).where(
        Meeting.phase == MeetingPhase.PAUSED, Meeting.paused_at <= since
    )
    return await _one_by_one(database, forgotten, act)


async def _one_by_one(
    database: Database,
    which: Select[tuple[UUID]],
    act: Callable[[AsyncSession, Meeting], Awaitable[bool]],
) -> int:
    """Do something to each of these meetings nobody is looking after.

    A transaction each, so that no two are held at once and one that fails is
    tried again next time without keeping the rest. ``act`` is given the meeting
    held and read again, and says whether it still wanted doing: somebody may
    have come back to it at this moment.
    """
    async with database.session() as session:
        found = list(await session.scalars(which))
    done = 0
    for meeting_id in found:
        try:
            async with database.session() as session:
                done += await act(session, await lock(session, meeting_id))
        except NotFoundError:
            continue
        except Exception:
            logger.exception(
                "A meeting left behind could not be stopped",
                extra={"context": {"meeting_id": str(meeting_id)}},
            )
    return done


async def delete(
    session: AsyncSession, principal: Principal, meeting: Meeting, voice: MeetingVoiceSessions
) -> None:
    """Delete a meeting with everything said, changed and asked in it.

    The cards are not touched: what it did to them is theirs now, and their
    histories still say which meeting it was.

    Raises:
        ForbiddenError: if the caller neither started it nor administers the project.
    """
    await _starter_or_admin(session, principal, meeting, "delete")
    meeting = await lock(session, meeting.id)
    await _close_voice(session, meeting, voice)
    await _record(session, principal, Verb.MEETING_DELETED, meeting)
    announce(session, meeting)
    await session.delete(meeting)
    await session.flush()


async def _pause(session: AsyncSession, meeting: Meeting, reason: PauseReason) -> None:
    moment = now()
    _stop_listening(meeting, moment)
    meeting.phase = MeetingPhase.PAUSED
    meeting.paused_at = moment
    meeting.pause_reason = reason
    await session.flush()
    announce(session, meeting)


async def _end(
    session: AsyncSession, principal: Principal, meeting: Meeting, *, forgotten: bool = False
) -> None:
    moment = now()
    _stop_listening(meeting, moment)
    meeting.phase = MeetingPhase.ENDED
    meeting.ended_at = moment
    meeting.paused_at = None
    meeting.pause_reason = None
    await session.flush()
    await _record(
        session, principal, Verb.MEETING_ENDED, meeting, {"forgotten": True} if forgotten else None
    )
    announce(session, meeting)


async def _close_voice(
    session: AsyncSession, meeting: Meeting, voice: MeetingVoiceSessions
) -> None:
    if meeting.phase is MeetingPhase.LIVE and meeting.voice_session_id is not None:
        await voice.close(session, meeting.voice_session_id)


async def _hang_up(database: Database, voice: MeetingVoiceSessions, voice_session_id: UUID) -> None:
    """Close a voice session no meeting came of, in a transaction of its own: the
    one it was opened for is on its way to being rolled back."""
    async with database.session() as session:
        await voice.close(session, voice_session_id)


async def _record(
    session: AsyncSession,
    principal: Principal,
    verb: Verb,
    meeting: Meeting,
    detail: dict[str, bool] | None = None,
) -> None:
    # The name and nothing that was said. The trail is kept for a year and read
    # by anybody on the project; what was said is kept for as long as they were told.
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.MEETING,
        entity_id=meeting.id,
        project_id=meeting.project_id,
        payload={"title": meeting.title, **(detail or {})},
    )


# --- Who may -------------------------------------------------------------------


def _somebody(principal: Principal) -> UUID:
    if principal.person_id is None:
        raise ForbiddenError("Voice needs an account. Sign in as somebody to use it.")
    return principal.person_id


def _only_the_starter(principal: Principal, meeting: Meeting, act: str) -> None:
    if principal.person_id is None or principal.person_id != meeting.started_by_id:
        raise ForbiddenError(
            f"Only {_starter_name(meeting)} can {act} this meeting.",
            log_message=f"Only whoever started meeting {meeting.id} can {act} it.",
        )


async def _starter_or_admin(
    session: AsyncSession, principal: Principal, meeting: Meeting, act: str
) -> None:
    if principal.person_id is not None and principal.person_id == meeting.started_by_id:
        return
    if not await roles.may_administer(session, meeting.project, principal):
        raise ForbiddenError(
            f"Only {_starter_name(meeting)} or an admin of {meeting.project.key} "
            f"can {act} this meeting.",
            log_message=f"Only its starter or an admin can {act} meeting {meeting.id}.",
        )


def _starter_name(meeting: Meeting) -> str:
    return meeting.started_by.name if meeting.started_by else "whoever started it"


def _as_the_starter(meeting: Meeting) -> Principal:
    """Whoever started a meeting, for a line on the trail nobody pressed anything
    for. No scopes: it is a name on a record, not somebody acting."""
    return Principal(
        token_id=None,
        person_id=meeting.started_by_id,
        label=meeting.started_by.name if meeting.started_by else "Cylist",
        scopes=frozenset(),
        channel=Channel.API,
    )


def _refuse_unpaused(meeting: Meeting) -> None:
    if meeting.phase is MeetingPhase.ENDED:
        raise ConflictError(
            "This meeting has ended.",
            details={"meeting_id": str(meeting.id)},
            reason=Reason.MEETING_ENDED,
        )
    if meeting.phase is MeetingPhase.LIVE:
        raise still_listening(meeting)


async def _refuse_second(
    database: Database, session: AsyncSession, voice: MeetingVoiceSessions, person_id: UUID
) -> None:
    """Refuse somebody who is being listened to in a meeting already.

    Raises:
        ConflictError: naming the meeting, which is one they can see and stop.
    """
    live = await live_for(session, person_id)
    if live is not None:
        raise still_listening(live)
    # One on a project they have been taken off they can neither see nor stop, so
    # it is stopped for them.
    left = await session.scalar(
        select(Meeting.id).where(
            Meeting.started_by_id == person_id, Meeting.phase == MeetingPhase.LIVE
        )
    )
    if left is not None:
        await _let_go(database, voice, left, person_id)


async def _let_go(
    database: Database, voice: MeetingVoiceSessions, meeting_id: UUID, person_id: UUID
) -> None:
    """Pause a meeting whose starter is not on its project any more, in a transaction
    of its own: nothing may be held or unsaved while a voice session is opened."""
    async with database.session() as session:
        try:
            meeting = await lock(session, meeting_id)
        except NotFoundError:
            return
        if meeting.phase is MeetingPhase.LIVE and not await projects.is_member(
            session, meeting.project_id, person_id
        ):
            await _close_voice(session, meeting, voice)
            await _pause(session, meeting, PauseReason.CONNECTION_LOST)


def still_listening(meeting: Meeting) -> ConflictError:
    """The refusal of anything else to say while a meeting listens. It names the
    meeting, so it is only for somebody :func:`live_for` says may be told of it."""
    return ConflictError(
        f"'{meeting.title}' is still listening. Pause or end it first.",
        details={
            "meeting_id": str(meeting.id),
            "title": meeting.title,
            "project_key": meeting.project.key,
        },
        log_message=f"Meeting {meeting.id} is still listening.",
        reason=Reason.MEETING_LIVE,
    )


def already_listening() -> ConflictError:
    """The same refusal for two starts at once, when there is no meeting to name yet:
    the other one's is only being put through."""
    return ConflictError(
        "You are already being listened to in a meeting. Pause or end it first.",
        reason=Reason.MEETING_LIVE,
    )


# --- Reading -------------------------------------------------------------------


async def page(
    session: AsyncSession, project: Project, request: PageRequest
) -> tuple[list[MeetingRead], UUID | None]:
    """A page of a project's meetings, newest first."""
    window = await keyset(
        session,
        select(Meeting).where(Meeting.project_id == project.id),
        keys=(Meeting.started_at, Meeting.id),
        page=request,
        descending=True,
    )
    return await _read_all(session, window.rows), window.next


async def read(session: AsyncSession, meeting: Meeting) -> MeetingRead:
    """One meeting, with its clock and what came of it so far."""
    return (await _read_all(session, [meeting]))[0]


async def _read_all(session: AsyncSession, found: list[Meeting]) -> list[MeetingRead]:
    if not found:
        return []
    ids = [meeting.id for meeting in found]
    # A new card is one part however many fields it was given, so the parts of
    # what stands are exactly the changes a reader would count.
    stood = {
        meeting_id: (changes, cards)
        for meeting_id, changes, cards in (
            await session.execute(
                select(
                    MeetingChange.meeting_id,
                    sql_cast(func.sum(func.jsonb_array_length(MeetingChange.parts)), Integer),
                    # By reference and not by id: a card somebody has since deleted
                    # has no id here any more, and was still a card.
                    func.count(MeetingChange.task_reference.distinct()),
                )
                .where(
                    MeetingChange.meeting_id.in_(ids),
                    MeetingChange.status == ChangeStatus.APPLIED,
                )
                .group_by(MeetingChange.meeting_id)
            )
        ).tuples()
    }
    open_questions = await session.execute(
        select(MeetingQuestion.meeting_id, func.count())
        .where(MeetingQuestion.meeting_id.in_(ids), MeetingQuestion.status == QuestionStatus.OPEN)
        .group_by(MeetingQuestion.meeting_id)
    )
    waiting = dict(open_questions.tuples().all())
    moment = now()
    return [
        MeetingRead(
            id=meeting.id,
            project_id=meeting.project_id,
            project_key=meeting.project.key,
            title=meeting.title,
            phase=meeting.phase,
            pause_reason=meeting.pause_reason,
            started_by=person_read(meeting.started_by),
            people=[MeetingPersonRead.model_validate(person) for person in meeting.people],
            timezone=meeting.timezone,
            started_at=meeting.started_at,
            ended_at=meeting.ended_at,
            listened_ms=listened_ms(meeting, moment),
            change_count=stood.get(meeting.id, (0, 0))[0],
            card_count=stood.get(meeting.id, (0, 0))[1],
            open_question_count=waiting.get(meeting.id, 0),
            transcript_deleted_at=meeting.transcript_deleted_at,
        )
        for meeting in found
    ]


def person_read(person: Person | None) -> MeetingPersonRead | None:
    return MeetingPersonRead.model_validate(person) if person is not None else None
