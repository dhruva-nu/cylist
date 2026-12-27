/** The agents a card goes through, in order: edited here, for a saved workflow or one card. */

import type { TeamAgent, WorkflowStepInput } from '../api/client'
import styles from './AgentSteps.module.css'
import { Button } from './ui'

const MOST = 10
const APPROVE = 'Wait for approval'

export function AgentSteps({
  agents,
  steps,
  onChange,
}: {
  agents: readonly TeamAgent[]
  steps: readonly WorkflowStepInput[]
  onChange: (steps: WorkflowStepInput[]) => void
}) {
  function patch(index: number, change: Partial<WorkflowStepInput>) {
    onChange(steps.map((step, at) => (at === index ? { ...step, ...change } : step)))
  }
  function swap(index: number) {
    const next = [...steps]
    next.splice(index - 1, 2, steps[index]!, steps[index - 1]!)
    onChange(next)
  }

  return (
    <div className={styles.steps}>
      {steps.map((step, index) => (
        <div key={index} className={styles.step}>
          <span className={styles.number}>{index + 1}</span>
          <select
            aria-label={`Step ${index + 1}`}
            value={step.agent_id}
            onChange={(event) => patch(index, { agent_id: event.target.value })}
          >
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
          {index < steps.length - 1 ? (
            <label className={styles.approve}>
              <input
                type="checkbox"
                checked={step.approve}
                onChange={() => patch(index, { approve: !step.approve })}
              />
              {APPROVE}
            </label>
          ) : (
            <span className={`${styles.approve} ${styles.none}`} aria-hidden="true">
              <input type="checkbox" disabled />
              {APPROVE}
            </span>
          )}
          <Button
            small
            disabled={index === 0}
            aria-label={`Move step ${index + 1} up`}
            onClick={() => swap(index)}
          >
            ↑
          </Button>
          <Button
            small
            aria-label={`Remove step ${index + 1}`}
            onClick={() => onChange(steps.filter((_, at) => at !== index))}
          >
            ×
          </Button>
        </div>
      ))}
      <div className={styles.add}>
        <Button
          small
          disabled={!agents.length || steps.length >= MOST}
          onClick={() => onChange([...steps, { agent_id: nextOf(agents, steps), approve: false }])}
        >
          + Add a step
        </Button>
      </div>
    </div>
  )
}

/** The first agent not in it yet, which is the likeliest one wanted. */
function nextOf(agents: readonly TeamAgent[], steps: readonly WorkflowStepInput[]): string {
  const used = new Set(steps.map((step) => step.agent_id))
  return (agents.find((agent) => !used.has(agent.id)) ?? agents[0])!.id
}
