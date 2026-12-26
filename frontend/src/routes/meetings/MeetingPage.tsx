/**
 * One meeting, for as long as it is kept: being listened to, paused, or over.
 *
 * The same page for whoever started it and for everybody else on the project.
 * What was said and done is the server's and reads the same for all of them;
 * only the controls differ, and only the tab that is listening has the
 * microphone — which is held above the pages, in `voice/meeting.ts`.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ApiError, api, type Meeting } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import {
  queryKeys,
  refreshesItself,
  useInvalidate,
  useMembers,
  usePermissionGrid,
  useVoiceOn,
} from '../../api/queries'
import { announce } from '../../components/announcements'
import { DialogActions, Modal, ModalBody } from '../../components/Modal'
import { OpenCard } from '../../components/OpenCard'
import { SegmentedChoice } from '../../components/SegmentedChoice'
import { Avatar, Button, EmptyState, ErrorBanner, ErrorNotice } from '../../components/ui'
import { MEETING_LABELS, meetingLostLine } from '../../voice/copy'
import { MeetingClock } from '../../voice/MeetingClock'
import { useMeetingVoice } from '../../voice/meetingContext'
import { isLive } from '../../voice/session'
import { VoiceBars } from '../../voice/VoiceBars'
import { usePermissions } from '../usePermissions'
import { useViewerId } from '../useViewerId'
import { CardRail } from './CardRail'
import { MeetingLines } from './MeetingLines'
import { MeetingPageContext, type MeetingPageValue } from './meetingPageContext'
import { MeetingRecap } from './MeetingRecap'
import styles from './Meetings.module.css'
import { peopleNames, whenLong } from './meetingText'
import { MeetingTroubleBanner } from './MeetingTroubleBanner'
import { useAnnounceNews } from './useAnnounceNews'
import { useLastingError } from './useLastingError'
import { rememberMeeting, useMeeting, useMeetingRecord } from './useMeetings'

/** As many faces as fit beside a title. */
const FACES = 5

export function MeetingPage() {
  const { projectKey, meetingId } = useParams({ from: '/p/$projectKey/meetings/$meetingId' })
  const read = useMeeting(meetingId, projectKey)
  const { data: meeting, dataUpdatedAt } = read
  const error = useLastingError(read)
  const navigate = useNavigate()

  // A meeting is found by its id alone, so an address can name the wrong
  // project. The tabs, the members and the cards would all be that one's.
  const elsewhere =
    meeting !== undefined && meeting.project_key !== projectKey ? meeting.project_key : null
  useEffect(() => {
    if (elsewhere === null) return
    void navigate({
      to: '/p/$projectKey/meetings/$meetingId',
      params: { projectKey: elsewhere, meetingId },
      replace: true,
    })
  }, [elsewhere, meetingId, navigate])

  if (error instanceof ApiError && error.code === 'not_found') {
    return (
      <EmptyState>
        This meeting doesn’t exist, or you can’t see it.{' '}
        <Link to="/p/$projectKey/meetings" params={{ projectKey }}>
          All meetings
        </Link>
      </EmptyState>
    )
  }
  if (meeting === undefined || elsewhere !== null) {
    return error ? <ErrorNotice error={error} /> : <EmptyState>Loading the meeting…</EmptyState>
  }
  return <MeetingView key={meeting.id} meeting={meeting} asOf={dataUpdatedAt} />
}

function MeetingView({
  meeting,
  asOf,
}: {
  meeting: Meeting
  /** When the server last said so, for the clock to count on from. */
  asOf: number
}) {
  const { id: meetingId, project_key: projectKey, phase } = meeting
  const viewerId = useViewerId()
  const may = usePermissions(projectKey)
  const members = useMembers(projectKey).data
  const record = useMeetingRecord(meetingId, projectKey, phase)
  const { lines, changes, questions } = record
  const [card, setCard] = useState<string | null>(null)
  const [view, setView] = useState<'changes' | 'transcript'>('changes')
  /** The line to show, once: a line asked for twice has to be gone to twice. */
  const [goTo, setGoTo] = useState<{ lineId: string } | null>(null)
  const { state } = useMeetingVoice()
  useAnnounceNews(viewerId, changes, questions)

  const page = useMemo<MeetingPageValue>(
    () => ({
      meetingId,
      projectKey,
      viewerId,
      members: members?.members ?? [],
      may,
      openCard: setCard,
    }),
    [meetingId, projectKey, viewerId, members, may],
  )
  const toLine = useCallback((lineId: string) => {
    setView('transcript')
    setGoTo({ lineId })
  }, [])

  const ended = phase === 'ended'
  const deleted = meeting.transcript_deleted_at !== null
  const trouble = state.trouble?.meeting?.id === meetingId && !ended ? state.trouble : null
  const notice = state.meeting?.id === meetingId ? state.notice : null
  const told = trouble ? (
    <MeetingTroubleBanner trouble={trouble} />
  ) : notice ? (
    <p className={styles.notice}>{notice}</p>
  ) : phase === 'paused' && meeting.pause_reason && meeting.pause_reason !== 'pressed' ? (
    <ErrorBanner>{meetingLostLine(meeting.pause_reason)}</ErrorBanner>
  ) : null
  const loading = lines === undefined || changes === undefined || questions === undefined

  return (
    <MeetingPageContext.Provider value={page}>
      <div className={styles.page}>
        <Header
          meeting={meeting}
          asOf={asOf}
          view={view}
          onView={(next) => {
            setGoTo(null)
            setView(next)
          }}
        />
        {told ? (
          <div className={styles.told} data-meeting-told="">
            {told}
          </div>
        ) : null}
        <ErrorNotice error={record.error} />

        {loading ? (
          record.error ? null : (
            <EmptyState>Loading…</EmptyState>
          )
        ) : ended && view === 'changes' ? (
          <MeetingRecap
            meeting={meeting}
            changes={changes}
            questions={questions}
            onHeardAt={deleted ? null : toLine}
          />
        ) : (
          <div className={styles.talk}>
            <MeetingLines
              meeting={meeting}
              lines={lines}
              changes={changes}
              questions={questions}
              goTo={goTo}
            />
            <CardRail meeting={meeting} changes={changes} questions={questions} />
          </div>
        )}
      </div>
      {card ? (
        <OpenCard
          projectKey={projectKey}
          reference={card}
          onOpen={setCard}
          onClose={() => setCard(null)}
        />
      ) : null}
    </MeetingPageContext.Provider>
  )
}

function Header({
  meeting,
  asOf,
  view,
  onView,
}: {
  meeting: Meeting
  asOf: number
  view: 'changes' | 'transcript'
  onView: (view: 'changes' | 'transcript') => void
}) {
  const viewerId = useViewerId()
  const mayManage = usePermissionGrid(meeting.project_key).data?.may_manage === true
  const heading = useRef<HTMLHeadingElement>(null)
  const { phase, people, started_by: starter } = meeting
  const started = starter !== null && starter.id === viewerId
  const ended = phase === 'ended'

  // Ending it took the button that was pressed, and focus with it.
  const wasEnded = useRef(ended)
  useEffect(() => {
    if (ended && !wasEnded.current && !document.activeElement?.closest('main, [role="dialog"]')) {
      heading.current?.focus()
    }
    wasEnded.current = ended
  }, [ended])

  return (
    <div className={styles.head}>
      <h1 ref={heading} tabIndex={-1} title={meeting.title}>
        {meeting.title}
      </h1>
      <span className={styles.when}>{whenLong(meeting.started_at)}</span>
      {people.length > 0 ? (
        <div
          className={styles.faces}
          role="img"
          aria-label={`Marked as here: ${peopleNames(people)}`}
        >
          {people.slice(0, FACES).map((person) => (
            <Avatar key={person.id} name={person.name} colour={person.colour} />
          ))}
          {people.length > FACES ? <span>+{people.length - FACES}</span> : null}
        </div>
      ) : null}
      {starter && !started ? <span className={styles.when}>Started by {starter.name}</span> : null}
      {ended ? (
        <div className={styles.controls}>
          {started || mayManage ? <DeleteMeeting meeting={meeting} /> : null}
          <SegmentedChoice
            label="What to show"
            options={[
              { value: 'changes', label: 'Changes' },
              { value: 'transcript', label: 'Transcript' },
            ]}
            value={view}
            onChange={onView}
          />
        </div>
      ) : (
        <Controls meeting={meeting} asOf={asOf} started={started} mayManage={mayManage} />
      )}
    </div>
  )
}

/** Listening, or not, and what this reader may do about it. */
function Controls({
  meeting,
  asOf,
  started,
  mayManage,
}: {
  meeting: Meeting
  asOf: number
  started: boolean
  mayManage: boolean
}) {
  const voiceOn = useVoiceOn()
  const { voice, state } = useMeetingVoice()
  const row = useRef<HTMLDivElement>(null)
  const held = state.meeting?.id === meeting.id
  const micPhase = held ? state.phase : 'idle'
  const here = micPhase !== 'idle'
  // Cut off, and the server has not noticed yet. Nobody is being heard.
  const lost = held && !here
  const live = meeting.phase === 'live' && !lost

  // Come from pressing Start, whose page has gone and taken focus with it.
  useEffect(() => {
    if (here && document.activeElement === document.body) {
      row.current?.querySelector('button')?.focus()
    }
  }, [here])

  const label =
    micPhase !== 'idle'
      ? MEETING_LABELS[micPhase]
      : !live
        ? 'Paused, not listening'
        : started
          ? 'Listening in another tab'
          : 'Listening'

  return (
    <div ref={row} className={styles.controls} data-meeting-controls="">
      <span className={styles.status}>
        {voice && isLive(micPhase) ? <VoiceBars phase={micPhase} level={voice.level} /> : null}
        {label}
      </span>
      <MeetingClock
        listenedMs={meeting.listened_ms}
        asOf={asOf}
        counting={meeting.phase === 'live'}
        running={live && micPhase !== 'connecting'}
      />
      {started && voiceOn && voice ? (
        <Button
          className={styles.control}
          onClick={() => {
            if (here || live) void voice.pause(meeting)
            else voice.resume(meeting)
          }}
        >
          {micPhase === 'connecting' ? 'Cancel' : here || live ? 'Pause' : 'Resume'}
        </Button>
      ) : null}
      {started || mayManage ? <EndMeeting meeting={meeting} /> : null}
    </div>
  )
}

/** Asked first, because it cannot be taken back: an ended meeting is not resumed. */
function EndMeeting({ meeting }: { meeting: Meeting }) {
  const queryClient = useQueryClient()
  const { voice, state } = useMeetingVoice()
  const [asking, setAsking] = useState(false)
  const end = useMutation({
    meta: { ...handlesOwnErrors, ...refreshesItself },
    mutationFn: async () => {
      // Off at once. What was said before this was pressed has been sent.
      if (state.meeting?.id === meeting.id) voice?.letGo()
      await rememberMeeting(queryClient, await api.endMeeting(meeting.id))
      voice?.settle(meeting.id)
    },
    onSuccess: () => {
      announce('The meeting has ended.')
      void queryClient.invalidateQueries({ queryKey: queryKeys.meeting(meeting.id) })
      setAsking(false)
    },
  })

  return (
    <>
      <Button className={styles.control} aria-label="End meeting" onClick={() => setAsking(true)}>
        <span>
          End<span className={styles.whole}> meeting</span>
        </span>
      </Button>
      {asking ? (
        <Confirm
          title="End the meeting?"
          submitLabel="End meeting"
          pendingLabel="Ending…"
          action={end}
          onClose={() => setAsking(false)}
        >
          Cylist stops listening, and the meeting can’t be resumed. You can still undo changes and
          answer questions.
        </Confirm>
      ) : null}
    </>
  )
}

function DeleteMeeting({ meeting }: { meeting: Meeting }) {
  const { id, project_key: projectKey } = meeting
  const queryClient = useQueryClient()
  const invalidate = useInvalidate()
  const navigate = useNavigate()
  const [asking, setAsking] = useState(false)
  const remove = useMutation({
    meta: { ...handlesOwnErrors, ...refreshesItself },
    mutationFn: () => api.deleteMeeting(id),
    onSuccess: async () => {
      announce('The meeting has been deleted.')
      void invalidate(queryKeys.meetings(projectKey))
      await navigate({
        to: '/p/$projectKey/meetings',
        params: { projectKey },
        replace: true,
      })
      queryClient.removeQueries({ queryKey: queryKeys.meeting(id) })
    },
  })

  return (
    <>
      <Button variant="ghost" danger className={styles.control} onClick={() => setAsking(true)}>
        Delete
      </Button>
      {asking ? (
        <Confirm
          title="Delete this meeting?"
          submitLabel="Delete meeting"
          pendingLabel="Deleting…"
          danger
          action={remove}
          onClose={() => setAsking(false)}
        >
          Its transcript and list of changes are deleted for everybody. The cards keep what was
          done.
        </Confirm>
      ) : null}
    </>
  )
}

function Confirm({
  title,
  submitLabel,
  pendingLabel,
  danger = false,
  action,
  onClose,
  children,
}: {
  title: string
  submitLabel: string
  pendingLabel: string
  danger?: boolean
  action: { mutate: () => void; isPending: boolean; error: unknown }
  onClose: () => void
  children: ReactNode
}) {
  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel={submitLabel}
          pendingLabel={pendingLabel}
          pending={action.isPending}
          danger={danger}
          onSubmit={() => action.mutate()}
          onCancel={onClose}
        />
      }
    >
      <ModalBody>
        <p>{children}</p>
        <ErrorNotice error={action.error} />
      </ModalBody>
    </Modal>
  )
}
