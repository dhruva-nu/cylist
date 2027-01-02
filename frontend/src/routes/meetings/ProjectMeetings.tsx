/** A project's meetings, newest first, and the way to start another. */

import { Link, useNavigate, useParams } from '@tanstack/react-router'
import type { Meeting } from '../../api/client'
import { useVoiceOn } from '../../api/queries'
import { PageHead } from '../../components/Shell'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { countsLine, lengthOf, questionsForYou, whenShort } from './meetingText'
import styles from './Meetings.module.css'
import { useMeetingList } from './useMeetings'

export function ProjectMeetings() {
  const { projectKey } = useParams({ from: '/p/$projectKey/meetings' })
  const voiceOn = useVoiceOn()
  const navigate = useNavigate()
  const list = useMeetingList(projectKey)
  const meetings = list.data?.pages.flatMap((page) => page.items)

  return (
    <>
      <PageHead
        title="Meetings"
        actions={
          voiceOn ? (
            <Button
              variant="go"
              onClick={() =>
                void navigate({ to: '/p/$projectKey/meetings/new', params: { projectKey } })
              }
            >
              + New meeting
            </Button>
          ) : null
        }
      >
        Cylist listens to the conversation and keeps the cards up to date.
      </PageHead>

      <ErrorNotice error={list.error} />
      {meetings === undefined ? (
        list.isPending ? (
          <EmptyState>Loading meetings…</EmptyState>
        ) : null
      ) : meetings.length === 0 ? (
        <EmptyState>No meetings yet.</EmptyState>
      ) : (
        <ul className={styles.meetings}>
          {meetings.map((meeting) => (
            <MeetingRow key={meeting.id} meeting={meeting} />
          ))}
        </ul>
      )}
      {list.hasNextPage ? (
        <div className={styles.more}>
          <Button disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>
            {list.isFetchingNextPage ? 'Loading…' : 'Show more meetings'}
          </Button>
        </div>
      ) : null}
    </>
  )
}

function MeetingRow({ meeting }: { meeting: Meeting }) {
  const { phase, open_question_count: questions } = meeting
  return (
    <li>
      <Link
        to="/p/$projectKey/meetings/$meetingId"
        params={{ projectKey: meeting.project_key, meetingId: meeting.id }}
        className={styles.meeting}
      >
        <span className={styles.meetingTitle}>{meeting.title}</span>
        <span className={styles.meetingFacts}>
          {[
            whenShort(meeting.started_at),
            // A list is read once and a live meeting goes on: no length until it stops.
            ...(phase === 'live' ? [] : [lengthOf(meeting.listened_ms)]),
            countsLine(meeting),
          ].join(' · ')}
        </span>
        <span className={styles.meetingState}>
          {questions > 0 ? <span data-tone="hold">{questionsForYou(questions)}</span> : null}
          {phase === 'live' ? <span data-tone="voice">Listening</span> : null}
          {phase === 'paused' ? <span>Paused</span> : null}
        </span>
      </Link>
    </li>
  )
}
