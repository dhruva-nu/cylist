/** The project's cards beside a meeting, those it has changed first. */

import { Link } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import type { Meeting, MeetingChange, MeetingQuestion, Task } from '../../api/client'
import { useBoard, useTasks } from '../../api/queries'
import { useMeetingPage } from './meetingPageContext'
import styles from './Meetings.module.css'
import { cardState, changedCards, questionsForYou } from './meetingText'
import { questionId } from './QuestionBlock'

/** How many cards it has not touched are listed. The board has the rest. */
const OTHERS = 20

/** How long a card is outlined for having just changed. */
const RING_MS = 1_100

export function CardRail({
  meeting,
  changes,
  questions,
}: {
  meeting: Meeting
  changes: MeetingChange[]
  questions: MeetingQuestion[]
}) {
  const { projectKey } = useMeetingPage()
  const board = useBoard(projectKey).data
  const cards = useTasks(projectKey).data
  const [open, setOpen] = useState(false)
  const changed = changedCards(changes)
  const ringed = useJustChanged(changes)

  const columns = board?.columns ?? []
  const last = columns.at(-1)?.id
  const tasks = cards?.tasks ?? []
  const others = tasks.filter(
    (task) =>
      task.column_id !== last &&
      task.finished_at === null &&
      task.status !== 'cancelled' &&
      !changed.some(({ taskId }) => taskId === task.id),
  )
  const more = others.length > OTHERS || cards?.columns.some(({ next }) => next !== null)

  return (
    <aside className={styles.rail} aria-label="Cards" data-open={open || undefined}>
      <QuestionsButton count={meeting.open_question_count} questions={questions} />
      <button
        type="button"
        className={styles.railToggle}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        Cards
      </button>
      <div className={styles.railList}>
        {changed.length > 0 ? (
          <>
            <h2>Changed in this meeting</h2>
            <ul>
              {changed.map((card) => (
                <RailCard
                  key={card.taskId}
                  card={card}
                  task={tasks.find(({ id }) => id === card.taskId)}
                  ringed={ringed === card.taskId}
                />
              ))}
            </ul>
          </>
        ) : null}
        <h2>{changed.length > 0 ? 'Not changed' : 'Open cards it knows about'}</h2>
        {cards && others.length === 0 ? (
          <p className={styles.railEmpty}>
            {changed.length > 0
              ? 'No other open cards.'
              : 'No open cards yet. The first one will show up here.'}
          </p>
        ) : null}
        <ul>
          {others.slice(0, OTHERS).map((task) => (
            <RailCard key={task.id} card={task} task={task} ringed={false} />
          ))}
        </ul>
        {more ? (
          <Link to="/p/$projectKey/board" params={{ projectKey }} className={styles.railMore}>
            More cards on the board
          </Link>
        ) : null}
      </div>
    </aside>
  )
}

function RailCard({
  card,
  task,
  ringed,
}: {
  card: { reference: string; title: string }
  /** Missing while the board is read, and for a card further down than it was. */
  task: Task | undefined
  ringed: boolean
}) {
  const { projectKey, openCard } = useMeetingPage()
  const columns = useBoard(projectKey).data?.columns ?? []
  const state = task ? cardState(task, columns) : null
  const title = task?.title ?? card.title
  return (
    <li>
      <button
        type="button"
        className={styles.railCard}
        title={title}
        data-voice-looking={ringed ? '' : undefined}
        onClick={() => openCard(card.reference)}
      >
        <span className={styles.railTitle}>{title}</span>
        <span className={styles.railFacts}>
          <span className={styles.ref}>{card.reference}</span>
          {state ? <span data-tone={state.tone}>{state.text}</span> : null}
        </span>
      </button>
    </li>
  )
}

/**
 * The card a change has just landed on, for as long as it is outlined.
 *
 * By changes never seen before: the latest that stands is another one as soon
 * as the latest is undone, and nothing has just happened to that one's card.
 */
function useJustChanged(changes: MeetingChange[]): string | null {
  const seen = useRef<ReadonlySet<string> | null>(null)
  const [ringed, setRinged] = useState<{ taskId: string } | null>(null)
  useEffect(() => {
    const before = seen.current
    seen.current = new Set(changes.map(({ id }) => id))
    if (before === null) return
    const news = changes.filter(({ id, status }) => status === 'applied' && !before.has(id))
    const taskId = news.at(-1)?.task_id
    if (taskId) setRinged({ taskId })
  }, [changes])
  useEffect(() => {
    if (ringed === null) return
    const timer = setTimeout(() => setRinged(null), RING_MS)
    return () => clearTimeout(timer)
  }, [ringed])
  return ringed?.taskId ?? null
}

/** How many questions wait, by the server's count, and the way to the first of them. */
function QuestionsButton({ count, questions }: { count: number; questions: MeetingQuestion[] }) {
  const first = questions.find(({ status }) => status === 'open')
  if (count === 0 || !first) return null
  return (
    <button
      type="button"
      className={styles.waiting}
      onClick={() => {
        const block = document.getElementById(questionId(first.id))
        block?.scrollIntoView({ block: 'center', behavior: 'instant' })
        block?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true })
      }}
    >
      {questionsForYou(count)}
    </button>
  )
}
