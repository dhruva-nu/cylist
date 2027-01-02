/**
 * A lineup to read: what comes after what, and how far a card has got in it.
 * Branches are stacked, each a row of its own.
 */

import type { FlowStep, WorkflowStep } from '../api/client'
import { Person } from './LineupRow'
import styles from './LineupRow.module.css'

type State = NonNullable<FlowStep['state']>

const MARKS: Partial<Record<State, string>> = { done: '✓', running: '●', failed: '!' }
const SPOKEN: Record<State, string> = {
  done: 'done',
  running: 'on the card now',
  waiting: 'waiting for you',
  failed: 'failed',
  stopped: 'stopped',
  ahead: 'to come',
}
const LOOKS: Record<State, string | undefined> = {
  done: styles.done,
  running: styles.now,
  waiting: styles.now,
  failed: styles.stopped,
  stopped: styles.stopped,
  ahead: styles.ahead,
}

export function StepsRow({
  steps,
  label = 'Lineup',
}: {
  steps: readonly (FlowStep | WorkflowStep)[]
  label?: string
}) {
  return (
    <ol className={styles.row} aria-label={label}>
      {steps.map((step, index) => (
        <li key={index} className={styles.item}>
          {index ? <span className={styles.arrow}>→</span> : null}
          {step.branches ? (
            <div className={styles.branches}>
              {step.branches.map((branch, at) => (
                <StepsRow key={at} steps={branch} label={`Branch ${at + 1}`} />
              ))}
            </div>
          ) : (
            <One step={step} />
          )}
        </li>
      ))}
    </ol>
  )
}

function One({ step }: { step: FlowStep | WorkflowStep }) {
  const state = 'state' in step ? step.state : null
  const human = step.kind === 'human'
  return (
    <span
      aria-current={state === 'running' || state === 'waiting' ? 'step' : undefined}
      className={`${styles.agent} ${human ? styles.human : ''} ${state ? (LOOKS[state] ?? '') : ''}`}
      title={step.note ?? undefined}
    >
      {state && MARKS[state] && !human ? <span aria-hidden="true">{MARKS[state]}</span> : null}
      {human ? (
        <>
          <Person />
          <span className="visually-hidden">Human check</span>
        </>
      ) : (
        (step.name ?? 'A deleted agent')
      )}
      {state ? <span className="visually-hidden">, {SPOKEN[state]}</span> : null}
    </span>
  )
}
