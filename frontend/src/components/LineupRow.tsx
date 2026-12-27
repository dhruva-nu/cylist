/**
 * The agents a card goes through, as one row: built here, for a card or a saved
 * lineup, and read here once it is running.
 *
 * Between two agents is how the second one starts: straight on, or once a
 * human has looked, which shows as a step of its own. Click an arrow to put
 * one there.
 */

import { useState, type DragEvent, type KeyboardEvent } from 'react'
import type { AgentWorkflow, TeamAgent, WorkflowStepInput } from '../api/client'
import styles from './LineupRow.module.css'
import { SegmentedChoice } from './SegmentedChoice'
import { Button } from './ui'

const MOST = 10

export type StepState = 'done' | 'now' | 'stopped' | 'ahead'

const MARKS: Record<StepState, string> = { done: '✓', now: '●', stopped: '!', ahead: '' }
const SPOKEN: Record<StepState, string> = {
  done: 'done',
  now: 'on the card now',
  stopped: 'stopped',
  ahead: 'to come',
}

export function LineupRow({
  agents,
  steps,
  onChange,
  states,
  names,
  saved = [],
  onPick,
}: {
  agents: readonly TeamAgent[]
  steps: readonly WorkflowStepInput[]
  /** Left out, the row is only read. */
  onChange?: (steps: WorkflowStepInput[]) => void
  states?: readonly StepState[]
  /** What each step was called when it started, which outlives its agent. */
  names?: readonly string[]
  /** Lineups to fill the row from, offered above the agents. */
  saved?: readonly AgentWorkflow[]
  onPick?: (lineup: AgentWorkflow) => void
}) {
  const [adding, setAdding] = useState(false)
  const [tab, setTab] = useState<'lineups' | 'agents'>('lineups')
  // Saved lineups fill an empty row, so with agents in it there is one list.
  const tabbed = saved.length > 0 && steps.length === 0
  const showing = tabbed ? tab : 'agents'
  const [dragged, setDragged] = useState<number | null>(null)
  const name = (index: number) =>
    names?.[index] ??
    agents.find((agent) => agent.id === steps[index]?.agent_id)?.name ??
    'A deleted agent'

  function move(from: number, to: number) {
    if (!onChange || from === to || to < 0 || to >= steps.length) return
    // Approval belongs to the gap, not the agent: it stays where it is.
    const ids = steps.map((step) => step.agent_id)
    ids.splice(to, 0, ...ids.splice(from, 1))
    onChange(steps.map((step, index) => ({ ...step, agent_id: ids[index]! })))
  }

  function wait(index: number, approve: boolean) {
    onChange?.(steps.map((step, at) => (at === index ? { ...step, approve } : step)))
  }

  function onKey(event: KeyboardEvent, index: number) {
    if (event.key === 'ArrowLeft') move(index, index - 1)
    if (event.key === 'ArrowRight') move(index, index + 1)
  }

  function drop(event: DragEvent, index: number) {
    event.preventDefault()
    if (dragged !== null) move(dragged, index)
    setDragged(null)
  }

  function add(agentId: string) {
    onChange?.([...steps, { agent_id: agentId, approve: false }])
    setAdding(false)
  }

  return (
    <div className={styles.lineup}>
      <ol className={styles.row} aria-label="Lineup">
        {steps.map((step, index) => {
          const state = states?.[index]
          const approve = step.approve
          // Done, with nothing started after it: the lineup is waiting on the human.
          const waiting = approve && state === 'done' && states?.[index + 1] === 'ahead'
          return (
            <li key={index} className={styles.item} aria-current={state === 'now' && 'step'}>
              <span
                className={`${styles.agent} ${state ? styles[state] : ''}`}
                draggable={Boolean(onChange)}
                tabIndex={onChange ? 0 : undefined}
                title={onChange ? 'Drag, or use the arrow keys, to reorder' : undefined}
                onDragStart={() => setDragged(index)}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => drop(event, index)}
                onKeyDown={(event) => onKey(event, index)}
              >
                {state && MARKS[state] ? <span aria-hidden="true">{MARKS[state]}</span> : null}
                {name(index)}
                {state ? <span className="visually-hidden">, {SPOKEN[state]}</span> : null}
                {onChange ? (
                  <button
                    type="button"
                    className={styles.remove}
                    aria-label={`Remove ${name(index)}`}
                    onClick={() => onChange(steps.filter((_, at) => at !== index))}
                  >
                    ×
                  </button>
                ) : null}
              </span>
              {index === steps.length - 1 ? null : approve ? (
                <>
                  <span className={styles.arrow}>→</span>
                  <span
                    title="A human checks here"
                    className={`${styles.agent} ${styles.human} ${
                      waiting ? styles.now : state === 'done' ? styles.done : ''
                    }`}
                  >
                    <Person />
                    <span className="visually-hidden">Human check</span>
                    {waiting ? <span className="visually-hidden">, waiting for you</span> : null}
                    {onChange ? (
                      <button
                        type="button"
                        className={styles.remove}
                        aria-label={`Remove the human after ${name(index)}`}
                        onClick={() => wait(index, false)}
                      >
                        ×
                      </button>
                    ) : null}
                  </span>
                  <span className={styles.arrow}>→</span>
                </>
              ) : onChange ? (
                <button
                  type="button"
                  className={styles.gap}
                  aria-label={`Add a human after ${name(index)}`}
                  title="Add a human check here"
                  onClick={() => wait(index, true)}
                >
                  →
                </button>
              ) : (
                <span className={styles.arrow}>→</span>
              )}
            </li>
          )
        })}
        {onChange && steps.length < MOST ? (
          <li className={styles.item}>
            <Button small aria-expanded={adding} onClick={() => setAdding(!adding)}>
              {steps.length ? '+' : '+ Add agent'}
            </Button>
          </li>
        ) : null}
      </ol>
      {adding && onChange ? (
        <div className={styles.menu}>
          {tabbed ? (
            <SegmentedChoice
              label="Add from"
              options={[
                { value: 'lineups', label: 'Lineups' },
                { value: 'agents', label: 'Agents' },
              ]}
              value={tab}
              onChange={setTab}
            />
          ) : null}
          <div
            className={styles.options}
            role="group"
            aria-label={showing === 'lineups' ? 'Saved lineups' : 'Agents'}
          >
            {showing === 'lineups'
              ? saved.map((lineup) => (
                  <button
                    key={lineup.id}
                    type="button"
                    onClick={() => {
                      onPick?.(lineup)
                      setAdding(false)
                    }}
                  >
                    {lineup.name}
                    <span className={styles.quiet}>
                      {lineup.steps.map((step) => step.agent_name).join(', ')}
                    </span>
                  </button>
                ))
              : agents.map((agent) => (
                  <button key={agent.id} type="button" onClick={() => add(agent.id)}>
                    {agent.name}
                  </button>
                ))}
          </div>
        </div>
      ) : null}
      {onChange && steps.length > 1 ? (
        <span className={styles.quiet}>
          Click an arrow to have a human check before the next agent.
        </span>
      ) : null}
    </div>
  )
}

export function Person() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21c0-4 4-6 8-6s8 2 8 6" />
    </svg>
  )
}
