/** What a meeting draws over the app, whichever page is showing: the light, and the bar. */

import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { ApiError } from '../api/http'
import type { Meeting } from '../api/meetingTypes'
import { queryKeys } from '../api/queries'
import { Overlay } from '../components/Overlay'
import { Button } from '../components/ui'
import { useMeeting } from '../routes/meetings/useMeetings'
import { MEETING_LABELS, meetingLostLine } from './copy'
import type { HeldMeeting, MeetingVoice } from './meeting'
import { MeetingClock } from './MeetingClock'
import { useCorner, useMeetingVoice, useShowingMeeting } from './meetingContext'
import styles from './MeetingLayer.module.css'
import { isLive } from './session'
import { VoiceBars } from './VoiceBars'
import { useBesideDialogs } from './VoiceDock'
import { VoiceGlow } from './VoiceGlow'

export function MeetingLayer({ voice }: { voice: MeetingVoice }) {
  const { state } = useMeetingVoice()
  const corner = useCorner()
  const { meeting, phase } = state
  useLeavePrompt(phase !== 'idle')

  // The meeting's page says what went wrong too. Having been read there, it
  // does not follow its reader about the rest of the app: not even where
  // another meeting is being listened to, whose bar it would turn up in.
  const showing = useShowingMeeting()
  useEffect(() => {
    if (showing === null) return
    return () => {
      if (voice.state().trouble?.meeting?.id === showing) voice.dismissTrouble()
    }
  }, [showing, voice])

  return (
    <>
      <Overlay>
        <VoiceGlow phase={phase} level={voice.level} />
      </Overlay>
      {meeting ? <KeepInStep key={meeting.id} meeting={meeting} voice={voice} /> : null}
      <TroubleWatch voice={voice} />
      {corner === 'meeting' ? <MeetingBar voice={voice} /> : null}
    </>
  )
}

/** Have the browser ask before a tab that is listening is closed or reloaded. */
function useLeavePrompt(listening: boolean): void {
  useEffect(() => {
    if (!listening) return
    const ask = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [listening])
}

/**
 * Hold this tab to what the server says of the meeting.
 *
 * It can be paused from another tab and ended by an admin, and the hour can run
 * out. The microphone goes off as soon as any of that is known, without waiting
 * for the line to be cut.
 *
 * So the server is asked, and asked while nobody is looking at the tab: the
 * socket holds its nudges back from a hidden one, and says nothing at all to
 * somebody who has been taken off the project.
 */
function KeepInStep({ meeting, voice }: { meeting: HeldMeeting; voice: MeetingVoice }) {
  const queryClient = useQueryClient()
  const { state } = useMeetingVoice()
  const listening = state.phase !== 'idle'
  const { data, error } = useMeeting(meeting.id, meeting.project_key, { watched: listening })
  const gone = error instanceof ApiError && error.code === 'not_found'

  useEffect(() => {
    if (gone) {
      if (listening) voice.stoppedElsewhere('This meeting is no longer there to listen to.')
      voice.settle(meeting.id)
      return
    }
    // Read from the cache and not from `data`: the answer that says it is live
    // is put there before `joined` is said, and reaches this component after.
    const now = queryClient.getQueryData<Meeting>(queryKeys.meeting(meeting.id))
    if (now === undefined || now.phase === 'live') return
    if (listening && state.joined) voice.stoppedElsewhere(whyStopped(now))
    else if (!listening) voice.settle(meeting.id)
  }, [data, gone, listening, meeting.id, queryClient, state.joined, voice])

  return null
}

/** Take back what is said to be wrong once it no longer is. */
function TroubleWatch({ voice }: { voice: MeetingVoice }) {
  const { state } = useMeetingVoice()
  const { meeting: held, trouble } = state
  if (trouble?.inTheWay) {
    const { id } = trouble.inTheWay
    return <DismissOnce key={id} meeting={trouble.inTheWay} is="stopped" voice={voice} />
  }
  // One still held has not been found to be paused yet, and may only seem live.
  if (trouble?.stopped && trouble.meeting && trouble.meeting.id !== held?.id) {
    return (
      <DismissOnce key={trouble.meeting.id} meeting={trouble.meeting} is="live" voice={voice} />
    )
  }
  return null
}

function DismissOnce({
  meeting,
  is,
  voice,
}: {
  meeting: Pick<HeldMeeting, 'id' | 'project_key'>
  is: 'live' | 'stopped'
  voice: MeetingVoice
}) {
  // Only what is said from now on: what is cached may be from before the trouble.
  const { data, error, isFetchedAfterMount } = useMeeting(meeting.id, meeting.project_key)
  const gone = error instanceof ApiError && error.code === 'not_found'
  const live = !gone && data?.phase === 'live'
  const over = isFetchedAfterMount && (is === 'live' ? live : gone || (data !== undefined && !live))
  useEffect(() => {
    if (over) voice.dismissTrouble()
  }, [over, voice])
  return null
}

function whyStopped({ phase, pause_reason: reason }: Meeting): string {
  if (phase === 'ended') return 'The meeting was ended.'
  return reason === null || reason === 'pressed'
    ? 'It was paused in another tab.'
    : meetingLostLine(reason)
}

/**
 * The meeting's controls, away from its page: what is listening, and the way to
 * stop it. It stays, saying why, if listening stops by itself.
 */
function MeetingBar({ voice }: { voice: MeetingVoice }) {
  const { state } = useMeetingVoice()
  const { phase, trouble, notice } = state
  const bar = useRef<HTMLDivElement>(null)
  useBesideDialogs(bar)

  const listening = phase !== 'idle'
  const meeting = listening ? state.meeting : (trouble?.meeting ?? null)
  if (meeting === null) return null
  const title = <b title={meeting.title}>{meeting.title}</b>

  return (
    <Overlay>
      <div
        ref={bar}
        className={styles.bar}
        role="region"
        aria-label="Meeting"
        data-voice-dock=""
        data-trouble={listening ? undefined : ''}
      >
        <div className={styles.head}>
          {phase !== 'idle' ? (
            <>
              <span className={styles.label}>
                {MEETING_LABELS[phase]}
                <span className={styles.title}>: {title}</span>
              </span>
              <VoiceBars phase={phase} level={voice.level} />
            </>
          ) : (
            <>
              <span className={`${styles.label} ${styles.title}`}>{title}</span>
              <Button
                small
                variant="ghost"
                aria-label="Dismiss"
                onClick={() => voice.dismissTrouble()}
              >
                ✕
              </Button>
            </>
          )}
        </div>
        {listening ? null : <p className={styles.line}>{trouble?.line}</p>}
        {listening && notice ? <p className={styles.line}>{notice}</p> : null}
        <div className={styles.actions}>
          <Link
            to="/p/$projectKey/meetings/$meetingId"
            params={{ projectKey: meeting.project_key, meetingId: meeting.id }}
            className={styles.back}
          >
            Back to the meeting
          </Link>
          {listening ? (
            <>
              <BarClock meeting={meeting} running={isLive(phase)} />
              <Button small onClick={() => void voice.pause(meeting)}>
                Pause
              </Button>
            </>
          ) : null}
        </div>
      </div>
    </Overlay>
  )
}

function BarClock({ meeting, running }: { meeting: HeldMeeting; running: boolean }) {
  const { data, dataUpdatedAt } = useMeeting(meeting.id, meeting.project_key)
  if (!data) return null
  return (
    <MeetingClock
      listenedMs={data.listened_ms}
      asOf={dataUpdatedAt}
      counting={data.phase === 'live'}
      running={running}
    />
  )
}
