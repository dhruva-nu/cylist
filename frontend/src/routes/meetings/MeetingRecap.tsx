/** What a meeting came to: its changes by card, and what is still being asked. */

import { useState } from 'react'
import type { Meeting, MeetingChange, MeetingQuestion } from '../../api/client'
import { useBoard, useTasks } from '../../api/queries'
import { RecapChange } from './ChangeBlock'
import { useMeetingPage } from './meetingPageContext'
import styles from './Meetings.module.css'
import { byCard, cardState, changesOnCards } from './meetingText'
import { QuestionBlock } from './QuestionBlock'

export function MeetingRecap({
  meeting,
  changes,
  questions,
  onHeardAt,
}: {
  meeting: Meeting
  changes: MeetingChange[]
  questions: MeetingQuestion[]
  /** Go to a line in the transcript. Null when it has been deleted. */
  onHeardAt: ((lineId: string) => void) | null
}) {
  const { projectKey, openCard } = useMeetingPage()
  const tasks = useTasks(projectKey).data?.tasks ?? []
  const columns = useBoard(projectKey).data?.columns ?? []
  const cards = byCard(changes)

  // One answered here stays here, saying what came of it, until the page is
  // left. Otherwise pressing a button would make the button's block vanish,
  // and a refusal with it.
  const [asked, setAsked] = useState<ReadonlySet<string>>(new Set())
  const newlyAsked = questions.filter(
    ({ id, status }) => (status === 'open' || status === 'left_out') && !asked.has(id),
  )
  if (newlyAsked.length > 0) setAsked(new Set([...asked, ...newlyAsked.map(({ id }) => id)]))
  const shown = questions.filter(({ id }) => asked.has(id))

  return (
    <div className={styles.recap}>
      <h2>{changesOnCards(meeting)}</h2>
      {shown.map((question) => (
        <QuestionBlock key={question.id} question={question} wide>
          {question.change_id === null ? undefined : (
            <p className={styles.answered}>
              Answered: {question.answer}. What it changed is listed below.
            </p>
          )}
        </QuestionBlock>
      ))}
      {changes.length === 0 ? (
        <p className={styles.quietNote}>
          {onHeardAt
            ? 'The transcript has everything that was said.'
            : 'Its transcript was deleted.'}
        </p>
      ) : null}
      <div className={styles.recapCards}>
        {cards.map((card) => {
          const task = tasks.find(({ id }) => id === card.taskId)
          const state = task ? cardState(task, columns) : null
          const { reference } = card
          const title = task?.title ?? card.title
          return (
            <section key={card.key} className={styles.recapCard} aria-label={title}>
              <div className={styles.recapHead}>
                <h3>
                  {reference && card.taskId ? (
                    <button type="button" onClick={() => openCard(reference)}>
                      {title}
                    </button>
                  ) : (
                    title
                  )}
                </h3>
                {state ? <span data-tone={state.tone}>{state.text}</span> : null}
                {reference ? <span className={styles.ref}>{reference}</span> : null}
              </div>
              {card.changes.map((change) => (
                <RecapChange key={change.id} change={change} onHeardAt={onHeardAt} />
              ))}
            </section>
          )
        })}
      </div>
      {onHeardAt === null && changes.length > 0 ? (
        <p className={styles.quietNote}>
          The transcript was deleted, as every transcript is after a time.
        </p>
      ) : null}
    </div>
  )
}
