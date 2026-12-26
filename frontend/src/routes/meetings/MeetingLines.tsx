/** What was said, down the left, and what came of it, down the right. */

import { memo, useEffect, useMemo, useRef } from 'react'
import type { Meeting, MeetingChange, MeetingLine, MeetingQuestion } from '../../api/client'
import { ChangeBlock } from './ChangeBlock'
import styles from './Meetings.module.css'
import { byLine, clock, marked, type LineNotes } from './meetingText'
import { QuestionBlock } from './QuestionBlock'
import { useFollow } from './useFollow'

const NOTHING: LineNotes = { changes: [], questions: [] }

/** How long a line that was asked for stays picked out. */
const SHOWN_MS = 2_000

export function MeetingLines({
  meeting,
  lines,
  changes,
  questions,
  goTo,
}: {
  meeting: Meeting
  lines: MeetingLine[]
  changes: MeetingChange[]
  questions: MeetingQuestion[]
  /** The line to show. A new object each time it is asked for. */
  goTo: { lineId: string } | null
}) {
  const rows = useRef<HTMLDivElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const { behind, catchUp } = useFollow(rows, end, meeting.phase !== 'ended')
  const notes = useMemo(() => byLine(changes, questions), [changes, questions])

  useEffect(() => {
    const row = goTo ? document.getElementById(lineId(goTo.lineId)) : null
    if (!row) return
    // At once: gliding past an hour of lines is no way to find one of them.
    row.scrollIntoView({ block: 'center', behavior: 'instant' })
    row.focus({ preventScroll: true })
    row.toggleAttribute('data-shown', true)
    const timer = setTimeout(() => row.removeAttribute('data-shown'), SHOWN_MS)
    return () => {
      clearTimeout(timer)
      row.removeAttribute('data-shown')
    }
  }, [goTo])

  if (meeting.transcript_deleted_at !== null) {
    return (
      <p className={styles.quietNote}>
        The transcript was deleted, as every transcript is after a time. What was changed is still
        listed under Changes.
      </p>
    )
  }

  return (
    <div className={styles.table}>
      <div className={styles.columns} aria-hidden="true">
        <span>What was said</span>
        <span>What Cylist added</span>
      </div>
      <div
        className={styles.lines}
        role="region"
        aria-label="What was said, and what Cylist added"
        tabIndex={0}
      >
        <div ref={rows}>
          {lines.length === 0 ? (
            <p className={styles.quietNote}>
              {meeting.phase === 'live' ? 'Nothing has been said yet.' : 'Nothing was said.'}
            </p>
          ) : (
            lines.map((line) => (
              <Row key={line.id} line={line} notes={notes.get(line.id) ?? NOTHING} />
            ))
          )}
          <div ref={end} className={styles.end} />
        </div>
      </div>
      {behind ? (
        <button type="button" className={styles.behind} onClick={catchUp}>
          New lines below
        </button>
      ) : null}
    </div>
  )
}

export const lineId = (id: string) => `meeting-line-${id}`

/** Hundreds of them, and a nudge with every line: only what is new is drawn. */
const Row = memo(
  function Row({ line, notes }: { line: MeetingLine; notes: LineNotes }) {
    const { changes, questions } = notes
    const quotes = [...changes, ...questions].map(({ quote }) => quote)
    const nothing = changes.length === 0 && questions.length === 0
    return (
      <div id={lineId(line.id)} className={styles.line} tabIndex={-1}>
        <div className={styles.said}>
          <span className={styles.time}>{clock(line.heard_ms)}</span>
          <p data-led={!nothing || undefined}>
            {marked(line.text, quotes).map((stretch, index) =>
              stretch.marked ? (
                <mark key={index}>{stretch.text}</mark>
              ) : (
                <span key={index}>{stretch.text}</span>
              ),
            )}
          </p>
        </div>
        <div className={styles.did}>
          {questions.map((question) => {
            const change = changes.find((change) => answers(change, question))
            return (
              <QuestionBlock key={question.id} question={question}>
                {change ? <ChangeBlock change={change} /> : undefined}
              </QuestionBlock>
            )
          })}
          {changes
            .filter((change) => !questions.some((question) => answers(change, question)))
            .map((change) => (
              <ChangeBlock key={change.id} change={change} />
            ))}
          {line.state === 'checking' ? <p className={styles.checking}>Checking…</p> : null}
          {line.state === 'not_checked' ? <p className={styles.checking}>Not checked</p> : null}
        </div>
      </div>
    )
  },
  (before, after) =>
    before.line === after.line &&
    sameItems(before.notes.changes, after.notes.changes) &&
    sameItems(before.notes.questions, after.notes.questions),
)

/**
 * Whether the change stands where its question was. One that settled a question
 * was heard in a line of its own, which may be the same line, and stands there.
 */
function answers(change: MeetingChange, question: MeetingQuestion): boolean {
  return question.status === 'answered' && change.question_id === question.id
}

/** The things themselves are kept from one read to the next where they have not changed. */
function sameItems<T>(a: readonly T[], b: readonly T[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index])
}
