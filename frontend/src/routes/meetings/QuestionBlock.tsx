/** Something Cylist would not do without asking, and the answers it takes. */

import { useMutation } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  api,
  errorMessage,
  type MeetingAnswer,
  type MeetingPerson,
  type MeetingQuestion,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { refreshesItself } from '../../api/queries'
import { announce } from '../../components/announcements'
import { ErrorNotice } from '../../components/ui'
import { ChangeRows, changeId } from './ChangeBlock'
import { mayAnswer, useMeetingPage, useRefreshMeeting } from './meetingPageContext'
import styles from './Meetings.module.css'
import { addLine, rowOf } from './meetingText'

/** What says no to each kind. */
const LEAVE_OUT: Record<MeetingQuestion['kind'], string> = {
  owner: 'Not a task',
  card: 'None of these',
  agent: 'Not now',
}

export const questionId = (id: string) => `meeting-question-${id}`

/**
 * One question, through everything that can become of it.
 *
 * It stays the same component when it is answered, because the news can be bad:
 * somebody else got there first, and the one who pressed second has to be told,
 * in the place they pressed. `children` is the change that came of it, which
 * takes the question's place.
 */
export function QuestionBlock({
  question,
  wide = false,
  children,
}: {
  question: MeetingQuestion
  /** Across the page, as in the recap: the question on the left and its answers on the right. */
  wide?: boolean
  children?: ReactNode
}) {
  const refresh = useRefreshMeeting()
  const box = useRef<HTMLDivElement>(null)
  const act = useMutation({
    meta: { ...handlesOwnErrors, ...refreshesItself },
    mutationFn: (answer: MeetingAnswer | 'ask again') =>
      answer === 'ask again'
        ? api.askMeetingQuestionAgain(question.id)
        : api.answerMeetingQuestion(question.id, answer),
    onSuccess: (now) => announce(outcomeOf(now)),
    onError: (error) => announce(errorMessage(error)),
    onSettled: refresh,
  })

  // The button that was pressed goes away with the question, and focus with it.
  // What came instead is where it belongs: the change's Undo, or "Change".
  const pressed = useRef(false)
  useEffect(() => {
    if (!pressed.current) return
    pressed.current = false
    if (document.activeElement !== document.body) return
    const next = box.current?.querySelector<HTMLElement>('button, [tabindex]')
    next?.focus()
  }, [question.status])

  function answer(given: MeetingAnswer | 'ask again') {
    if (act.isPending) return
    pressed.current = true
    act.mutate(given)
  }

  function body(): ReactNode {
    const { status } = question
    switch (status) {
      case 'open':
        return (
          <OpenQuestion question={question} wide={wide} busy={act.isPending} onAnswer={answer} />
        )
      case 'left_out':
        return (
          <LeftOut
            question={question}
            named={wide}
            busy={act.isPending}
            onChange={() => answer('ask again')}
          />
        )
      case 'answered':
        return children ?? <Answered question={question} />
      case 'settled':
        return <Settled question={question} named={wide} />
      default:
        return status satisfies never
    }
  }

  return (
    <div ref={box} id={questionId(question.id)} className={styles.slot}>
      <ErrorNotice error={act.error} />
      {body()}
    </div>
  )
}

/** What came of an answer, or of asking again. */
function outcomeOf(question: MeetingQuestion): string {
  const { status } = question
  switch (status) {
    case 'open':
      return 'Asked again.'
    case 'left_out':
      return 'Left out.'
    case 'answered':
      return question.kind === 'agent'
        ? 'Sent to the agent.'
        : `Answered: ${question.answer ?? ''}.`
    case 'settled':
      return settledLine(question)
    default:
      return status satisfies never
  }
}

function OpenQuestion({
  question,
  wide,
  busy,
  onAnswer,
}: {
  question: MeetingQuestion
  wide: boolean
  busy: boolean
  onAnswer: (answer: MeetingAnswer) => void
}) {
  const { may, openCard } = useMeetingPage()
  const { kind, cards, parts } = question
  const [about] = cards

  return (
    <div className={styles.question} data-wide={wide || undefined} aria-busy={busy}>
      <div className={styles.asks}>
        {kind === 'owner' ? <p className={styles.kicker}>Nobody took this one</p> : null}
        {kind === 'agent' && about ? (
          <button type="button" className={styles.about} onClick={() => openCard(about.reference)}>
            <span className={styles.ref}>{about.reference}</span> {about.title}
          </button>
        ) : null}
        <p className={styles.asked}>{kind === 'owner' ? addLine(question) : question.text}</p>
        {parts.length > 0 ? <ChangeRows rows={parts.map(rowOf)} /> : null}
      </div>
      {mayAnswer(may, question) ? (
        <div className={styles.answers} role="group" aria-label="Answers">
          <Choices question={question} busy={busy} onAnswer={onAnswer} />
          <Choice busy={busy} onPick={() => onAnswer({ choice: 'leave_out' })}>
            {LEAVE_OUT[kind]}
          </Choice>
        </div>
      ) : (
        <p className={styles.why}>Your role on this project can’t answer this.</p>
      )}
    </div>
  )
}

/** The answers that do something, which differ by what was asked. */
function Choices({
  question,
  busy,
  onAnswer,
}: {
  question: MeetingQuestion
  busy: boolean
  onAnswer: (answer: MeetingAnswer) => void
}) {
  switch (question.kind) {
    case 'owner':
      return <People here={question.people} busy={busy} onAnswer={onAnswer} />
    case 'card':
      return question.cards.map((card) => (
        <Choice
          key={card.id}
          busy={busy}
          title={card.title}
          onPick={() => onAnswer({ choice: 'card', task_id: card.id })}
        >
          <span className={styles.ref}>{card.reference}</span>
          <span className={styles.choiceTitle}>{card.title}</span>
        </Choice>
      ))
    case 'agent':
      return (
        <Choice busy={busy} onPick={() => onAnswer({ choice: 'send' })}>
          Send
        </Choice>
      )
  }
}

function People({
  here,
  busy,
  onAnswer,
}: {
  here: MeetingPerson[]
  busy: boolean
  onAnswer: (answer: MeetingAnswer) => void
}) {
  const { viewerId, members } = useMeetingPage()
  const [others, setOthers] = useState(false)
  const pick = (person: string) => onAnswer({ choice: 'person', person_id: person })
  const youFirst = [...here].sort((a, b) => Number(b.id === viewerId) - Number(a.id === viewerId))
  const elsewhere = members.filter((member) => !here.some((person) => person.id === member.id))

  return (
    <>
      {youFirst.map((person) => (
        <Choice key={person.id} busy={busy} onPick={() => pick(person.id)}>
          {person.name}
        </Choice>
      ))}
      {elsewhere.length === 0 ? null : others ? (
        <SomeoneElse people={elsewhere} busy={busy} onPick={pick} />
      ) : (
        <Choice busy={busy} onPick={() => setOthers(true)}>
          Someone else…
        </Choice>
      )}
    </>
  )
}

/**
 * A list of everybody else, and a button of its own to say yes with. Choosing
 * from the list does nothing yet: moving through one with the arrow keys
 * chooses each name on the way.
 */
function SomeoneElse({
  people,
  busy,
  onPick,
}: {
  people: { id: string; name: string }[]
  busy: boolean
  onPick: (personId: string) => void
}) {
  const [chosen, setChosen] = useState('')
  const list = useRef<HTMLSelectElement>(null)
  useEffect(() => list.current?.focus(), [])

  return (
    <span className={styles.someone}>
      <select
        ref={list}
        aria-label="Someone else"
        value={chosen}
        onChange={(event) => setChosen(event.target.value)}
      >
        <option value="" disabled>
          Choose a person
        </option>
        {people.map((person) => (
          <option key={person.id} value={person.id}>
            {person.name}
          </option>
        ))}
      </select>
      <Choice busy={busy || chosen === ''} onPick={() => onPick(chosen)}>
        Add the card
      </Choice>
    </span>
  )
}

function Choice({
  busy,
  title,
  onPick,
  children,
}: {
  busy: boolean
  title?: string
  onPick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      className={styles.choice}
      title={title}
      // Held and not disabled: a disabled button drops the focus it has.
      aria-disabled={busy}
      onClick={() => {
        if (!busy) onPick()
      }}
    >
      {children}
    </button>
  )
}

function LeftOut({
  question,
  named,
  busy,
  onChange,
}: {
  question: MeetingQuestion
  /** Say what was left out, where the line it was heard in is not beside it. */
  named: boolean
  busy: boolean
  onChange: () => void
}) {
  const { may } = useMeetingPage()
  const what = question.kind === 'owner' ? question.title : question.text
  return (
    <div className={styles.leftOut}>
      <span>Left out{named && what ? `: ${what}` : ''}</span>
      {mayAnswer(may, question) ? (
        <button
          type="button"
          className={styles.quiet}
          aria-label={`Change: ${what ?? 'left out'}`}
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onChange()
          }}
        >
          Change
        </button>
      ) : null}
    </div>
  )
}

const settledLine = ({ answer }: MeetingQuestion) =>
  `Settled by what was said later${answer === null ? '' : `: ${answer}`}.`

/**
 * Decided by somebody going on talking. Nobody pressed anything, so nobody is
 * named; and there is nothing to change here, because the change that came of
 * it stands by the line that decided it, with an Undo of its own.
 */
function Settled({
  question,
  named,
}: {
  question: MeetingQuestion
  /** Say what was asked, where the line it was heard in is not beside it. */
  named: boolean
}) {
  const { change_id: change } = question
  const what = question.kind === 'owner' ? question.title : question.text
  return (
    <div className={styles.leftOut} tabIndex={-1}>
      <span>
        {named && what ? `“${what}” ` : ''}
        {settledLine(question)}
        {change === null ? ' The card already said so.' : ''}
      </span>
      {change === null ? null : (
        <button
          type="button"
          className={styles.quiet}
          onClick={() => {
            const block = document.getElementById(changeId(change))
            block?.scrollIntoView({ block: 'center', behavior: 'instant' })
            block?.focus({ preventScroll: true })
          }}
        >
          Show the change
        </button>
      )}
    </div>
  )
}

/** Answered, with nothing to undo beside it: an agent was told, or its change is elsewhere. */
function Answered({ question }: { question: MeetingQuestion }) {
  const who = question.answered_by?.name
  return (
    <p className={styles.answered} tabIndex={-1}>
      {question.kind === 'agent'
        ? `Sent to the agent${who ? ` by ${who}` : ''}. It can’t be undone.`
        : `Answered${who ? ` by ${who}` : ''}: ${question.answer ?? ''}.`}
      {question.kind === 'agent' ? <span className={styles.sent}>{question.text}</span> : null}
    </p>
  )
}
