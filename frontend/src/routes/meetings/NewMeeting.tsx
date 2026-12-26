/**
 * Before a meeting: what it is called, who is here, and what will happen.
 *
 * Nothing on this page has been created. The meeting begins to exist when the
 * microphone is on and the server has answered, and the page then gives way to
 * the meeting's own, in the same place in the history.
 */

import { Link, useNavigate, useParams } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { useMembers, useProject, useVoiceOn } from '../../api/queries'
import { localZone } from '../../components/dates'
import { Avatar, Button, EmptyState, ErrorNotice } from '../../components/ui'
import { MEETING_LABELS } from '../../voice/copy'
import type { MeetingVoice } from '../../voice/meeting'
import { useMeetingVoice } from '../../voice/meetingContext'
import { useViewerId } from '../useViewerId'
import styles from './Meetings.module.css'
import { MeetingTroubleBanner } from './MeetingTroubleBanner'

const EXAMPLES = [
  {
    said: 'Rahul will take the load test, Tuesday.',
    does: 'Creates the card',
    how: 'With the person who was named and the date they gave.',
  },
  {
    said: 'The scrape interval is good, I only want it in the docs.',
    does: 'Comments on the card',
    how: 'On the card that was named. Nobody has to say its number.',
  },
  {
    said: 'Two panels left, it’ll slip to Monday.',
    does: 'Updates the card',
    how: 'Due date, blocked or unblocked.',
  },
  {
    said: 'Someone should check the staging certificate.',
    does: 'Asks you on screen',
    how: 'Also when someone says “I’ll take it”: it cannot tell voices apart. Nothing is added until you answer.',
  },
]

/** The server's own limit. */
const TITLE_MAX = 200

export function NewMeeting() {
  const { projectKey } = useParams({ from: '/p/$projectKey/meetings/new' })
  const voiceOn = useVoiceOn()
  const { voice } = useMeetingVoice()

  if (voiceOn && voice) return <Before key={projectKey} projectKey={projectKey} voice={voice} />
  return (
    <EmptyState>
      Voice isn’t available here, so a meeting can’t be started.{' '}
      <Link to="/p/$projectKey/meetings" params={{ projectKey }}>
        See the meetings there have been
      </Link>
    </EmptyState>
  )
}

function Before({ projectKey, voice }: { projectKey: string; voice: MeetingVoice }) {
  const navigate = useNavigate()
  const { state } = useMeetingVoice()
  const { meeting, phase, trouble } = state
  const project = useProject(projectKey)
  const members = useMembers(projectKey)
  const viewerId = useViewerId()

  // Null until touched, so that both can be filled in by what is still loading.
  const [typed, setTyped] = useState<string | null>(null)
  const [picked, setPicked] = useState<ReadonlySet<string> | null>(null)
  const suggested = `${project.data?.name ?? projectKey} meeting`.slice(0, TITLE_MAX)
  const title = typed ?? suggested
  const here = picked ?? new Set(viewerId === null ? [] : [viewerId])
  // One being created has no meeting yet, and so belongs to this page.
  const starting = phase !== 'idle' && meeting === null

  useEffect(() => {
    voice.dismissTrouble()
    // Leaving calls it off: nobody is looking at a page that would say it began.
    return () => {
      if (voice.state().meeting === null) voice.letGo()
    }
  }, [voice])

  // It exists. Only ever the one started here: another would have kept this
  // page from starting anything.
  const [asked, setAsked] = useState(false)
  useEffect(() => {
    if (!asked || meeting === null || !state.joined) return
    void navigate({
      to: '/p/$projectKey/meetings/$meetingId',
      params: { projectKey: meeting.project_key, meetingId: meeting.id },
      replace: true,
    })
  }, [asked, meeting, navigate, state.joined])

  function start() {
    // In the order the page lists them, and only those still on the project.
    const people = (members.data?.members ?? []).map(({ id }) => id).filter((id) => here.has(id))
    setAsked(phase === 'idle')
    voice.start(projectKey, { title: title.trim(), people, timezone: localZone() })
  }

  function toggle(id: string) {
    const next = new Set(here)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
  }

  return (
    <form
      className={styles.page}
      onSubmit={(event) => {
        event.preventDefault()
        if (!starting && title.trim() !== '') start()
      }}
    >
      <div className={styles.head}>
        <h1 className="visually-hidden">New meeting</h1>
        <input
          className={styles.titleInput}
          aria-label="Meeting title"
          value={title}
          maxLength={TITLE_MAX}
          readOnly={starting}
          onChange={(event) => setTyped(event.target.value)}
        />
        <div className={styles.controls} data-meeting-controls="">
          {starting ? (
            <>
              <span className={styles.status}>{MEETING_LABELS.connecting}</span>
              <Button className={styles.control} onClick={() => voice.letGo()}>
                Cancel
              </Button>
            </>
          ) : (
            <Button
              type="submit"
              variant="go"
              className={styles.control}
              disabled={title.trim() === '' || members.isPending}
            >
              Start listening
            </Button>
          )}
        </div>
      </div>

      {trouble && !starting ? <MeetingTroubleBanner trouble={trouble} /> : null}

      <div className={styles.scrolls}>
        <fieldset className={styles.here} disabled={starting}>
          <legend>Who is here</legend>
          <ErrorNotice error={members.error} />
          <div className={styles.people}>
            {members.data?.members.map((member) => (
              <button
                key={member.id}
                type="button"
                className={styles.person}
                aria-pressed={here.has(member.id)}
                onClick={() => toggle(member.id)}
              >
                <Avatar small name={member.name} colour={member.colour} />
                <span>{member.name}</span>
              </button>
            ))}
          </div>
        </fieldset>

        <table className={styles.examples}>
          <thead>
            <tr>
              <th scope="col">When someone says</th>
              <th scope="col">Cylist</th>
            </tr>
          </thead>
          <tbody>
            {EXAMPLES.map(({ said, does, how }) => (
              <tr key={does}>
                <td>“{said}”</td>
                <td>
                  <b>{does}</b>
                  <span>{how}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className={styles.promises}>
          <p>
            It never speaks during the meeting. Tell the room it is listening. You can undo anything
            it adds.
          </p>
          <p>
            Speech is turned into text by Voqalize and read by Gemini. No audio is kept. Everyone on
            this project can read the transcript, which is deleted after 90 days.
          </p>
        </div>
      </div>
    </form>
  )
}
