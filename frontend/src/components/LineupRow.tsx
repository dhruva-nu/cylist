/**
 * The agents a card goes through, as one row, to build on the card itself. Once
 * it is running, or saved, it is read in `StepsRow`.
 *
 * Between two agents is how the second one starts: straight on, or once a
 * human has looked, which shows as a step of its own. Click an arrow to put
 * one there.
 */

import { useState, type DragEvent, type KeyboardEvent } from 'react'
import type { AgentWorkflow, RowStep, TeamAgent } from '../api/client'
import styles from './LineupRow.module.css'
import { leaves } from './lineupSteps'
import { SegmentedChoice } from './SegmentedChoice'
import { Button } from './ui'

const MOST = 10

export function LineupRow({
  agents,
  steps,
  onChange,
  saved = [],
  onPick,
}: {
  agents: readonly TeamAgent[]
  steps: readonly RowStep[]
  onChange: (steps: RowStep[]) => void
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
    agents.find((agent) => agent.id === steps[index]?.agent_id)?.name ?? 'A deleted agent'

  function move(from: number, to: number) {
    if (from === to || to < 0 || to >= steps.length) return
    // Approval belongs to the gap, not the agent: it stays where it is.
    const ids = steps.map((step) => step.agent_id)
    ids.splice(to, 0, ...ids.splice(from, 1))
    onChange(steps.map((step, index) => ({ ...step, agent_id: ids[index]! })))
  }

  function wait(index: number, approve: boolean) {
    onChange(steps.map((step, at) => (at === index ? { ...step, approve } : step)))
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
    onChange([...steps, { agent_id: agentId, approve: false }])
    setAdding(false)
  }

  return (
    <div className={styles.lineup}>
      <ol className={styles.row} aria-label="Lineup">
        {steps.map((step, index) => {
          return (
            <li key={index} className={styles.item}>
              <span
                className={styles.agent}
                draggable
                tabIndex={0}
                title="Drag, or use the arrow keys, to reorder"
                onDragStart={() => setDragged(index)}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => drop(event, index)}
                onKeyDown={(event) => onKey(event, index)}
              >
                {name(index)}
                <button
                  type="button"
                  className={styles.remove}
                  aria-label={`Remove ${name(index)}`}
                  onClick={() => onChange(steps.filter((_, at) => at !== index))}
                >
                  ×
                </button>
              </span>
              {index === steps.length - 1 ? null : step.approve ? (
                <>
                  <span className={styles.arrow}>→</span>
                  <span title="A human checks here" className={`${styles.agent} ${styles.human}`}>
                    <Person />
                    <span className="visually-hidden">Human check</span>
                    <button
                      type="button"
                      className={styles.remove}
                      aria-label={`Remove the human after ${name(index)}`}
                      onClick={() => wait(index, false)}
                    >
                      ×
                    </button>
                  </span>
                  <span className={styles.arrow}>→</span>
                </>
              ) : (
                <button
                  type="button"
                  className={styles.gap}
                  aria-label={`Add a human after ${name(index)}`}
                  title="Add a human check here"
                  onClick={() => wait(index, true)}
                >
                  →
                </button>
              )}
            </li>
          )
        })}
        {steps.length < MOST ? (
          <li className={styles.item}>
            <Button small aria-expanded={adding} onClick={() => setAdding(!adding)}>
              {steps.length ? '+' : '+ Add agent'}
            </Button>
          </li>
        ) : null}
      </ol>
      {adding ? (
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
                      {leaves(lineup.steps)
                        .flatMap((step) => step.name ?? [])
                        .join(', ')}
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
      {steps.length > 1 ? (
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
