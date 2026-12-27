/** Where a card is in its workflow, and the decision it may be waiting for. */

import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type AgentFlow } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { Button, ErrorNotice } from '../ui'
import shared from './shared.module.css'
import styles from './TeamAgentRuns.module.css'

export function AgentFlowPanel({
  flow,
  mayRun,
  announce,
}: {
  flow: AgentFlow
  mayRun: boolean
  announce: (message: string) => void
}) {
  const [note, setNote] = useState('')
  // A failure blocked the card and running it again unblocks it, so the card is read again too.
  const meta = {
    ...handlesOwnErrors,
    ...invalidates(...affects.agentRuns, queryKeys.allBoardCards, queryKeys.allTasks),
  }
  const resume = useMutation({
    meta,
    mutationFn: (again: boolean) =>
      api.resumeAgentFlow(flow.id, { again, note: note.trim() || null }),
    onSuccess: (sent) => {
      setNote('')
      announce(`${sent.steps[sent.position]?.agent_name ?? 'The next agent'} is next.`)
    },
  })
  const cancel = useMutation({
    meta,
    mutationFn: () => api.cancelAgentFlow(flow.id),
    onSuccess: () => announce(`${flow.name} cancelled.`),
  })
  const current = flow.steps[flow.position]?.agent_name ?? 'The agent'
  const next = flow.steps[flow.position + 1]?.agent_name
  const decides = flow.state === 'waiting' || flow.state === 'failed'
  const busy = resume.isPending || cancel.isPending

  return (
    <div className={styles.flow}>
      <ErrorNotice error={resume.error ?? cancel.error} />
      <div className={styles.head}>
        <span>
          <b>{flow.name}</b>{' '}
          <span className={shared.aside}>
            {flow.triggered ? '· started by a trigger · ' : '· '}
            {says(flow, current)}
          </span>
        </span>
        {mayRun && flow.state !== 'failed' ? (
          <Button small disabled={busy} onClick={() => cancel.mutate()}>
            Cancel
          </Button>
        ) : null}
      </div>
      {flow.steps.length > 1 ? (
        <ol className={styles.steps} aria-label="Steps">
          {flow.steps.map((step, index) => (
            <li
              key={index}
              className={index > flow.position ? styles.ahead : undefined}
              aria-current={index === flow.position ? 'step' : undefined}
            >
              {step.agent_name}
            </li>
          ))}
        </ol>
      ) : null}
      {decides && mayRun ? (
        <>
          <input
            aria-label="Note for the agent"
            value={note}
            maxLength={5000}
            placeholder="Anything to tell the agent (optional)"
            onChange={(event) => setNote(event.target.value)}
          />
          <div className={styles.decide}>
            {flow.state === 'waiting' && next ? (
              <Button small variant="go" disabled={busy} onClick={() => resume.mutate(false)}>
                Approve, on to {next}
              </Button>
            ) : null}
            <Button small disabled={busy} onClick={() => resume.mutate(true)}>
              Run {current} again
            </Button>
          </div>
        </>
      ) : null}
    </div>
  )
}

function says(flow: AgentFlow, current: string): string {
  switch (flow.state) {
    case 'pending':
      return 'starts when the agent on the card is done'
    case 'waiting':
      return `${current} is done. Read its handover below`
    case 'failed':
      return `stopped at ${current}`
    default:
      return `step ${flow.position + 1} of ${flow.steps.length}`
  }
}
