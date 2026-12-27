/**
 * The team agents that have been put on a card, and putting one on.
 *
 * What an agent is doing right now is the agent panel's, which every session
 * reports to. This is the part around it: who was sent, whether a runner has
 * picked it up, and what it handed over.
 */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type AgentRun, type AgentRunState } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { usePermissions } from '../../routes/usePermissions'
import { useViewerId } from '../../routes/useViewerId'
import { formatStamp } from '../format'
import { Markdown } from '../Markdown'
import { Button, ErrorNotice } from '../ui'
import shared from './shared.module.css'
import styles from './TeamAgentRuns.module.css'

const STATES: Record<AgentRunState, string> = {
  queued: 'Waiting for a runner',
  running: 'Running',
  done: 'Done',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

const POLL_MS = 10_000

export function TeamAgentRuns({
  projectKey,
  taskRef,
  announce,
}: {
  projectKey: string
  taskRef: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  const viewerId = useViewerId()
  const [chosen, setChosen] = useState('')
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const runs = useQuery({
    queryKey: queryKeys.agentRuns(taskRef),
    queryFn: ({ signal }) => api.listAgentRuns(taskRef, signal),
    // A runner claiming a run is not news on the board's socket.
    refetchInterval: (query) => (query.state.data?.some(isOpen) ? POLL_MS : false),
  })
  const queue = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.agentRuns) },
    mutationFn: (agentId: string) => api.queueAgentRun(taskRef, agentId),
    onSuccess: (run) => {
      setChosen('')
      announce(`${run.agent_name} is on ${taskRef}.`)
    },
  })
  const cancel = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.agentRuns) },
    mutationFn: (run: AgentRun) => api.cancelAgentRun(run.id),
    onSuccess: (run) => announce(`${run.agent_name} cancelled.`),
  })

  const mayRun = may('tasks')
  const open = runs.data?.some(isOpen) ?? false

  if (runs.data?.length === 0 && (!mayRun || !agents.data?.length)) {
    return (
      <span className={shared.empty}>None. Add the team&apos;s agents on the Agents page.</span>
    )
  }

  return (
    <div className={styles.runs}>
      <ErrorNotice error={runs.error ?? agents.error ?? queue.error ?? cancel.error} />
      {runs.data?.map((run) => (
        <div key={run.id} className={styles.run}>
          <div className={styles.head}>
            <span>
              <b>{run.agent_name}</b> {STATES[run.state]}{' '}
              <span className={shared.aside}>
                · {formatStamp(run.finished_at ?? run.started_at ?? run.created_at)}
                {run.requested_by_name ? ` · asked by ${run.requested_by_name}` : null}
              </span>
            </span>
            {isOpen(run) && mayRun ? (
              <Button small disabled={cancel.isPending} onClick={() => cancel.mutate(run)}>
                Cancel
              </Button>
            ) : null}
          </div>
          {run.state === 'queued' ? (
            <span className={shared.empty}>
              {run.requested_by === viewerId ? (
                <>
                  Starts when <code>cylist runner {projectKey}</code> is running on your machine.
                </>
              ) : (
                `Starts when ${run.requested_by_name ?? 'somebody'}'s runner is on.`
              )}
            </span>
          ) : null}
          {run.error ? <span className={styles.error}>{run.error}</span> : null}
          {run.handover ? (
            <details>
              <summary>Handover</summary>
              <Markdown source={run.handover} />
            </details>
          ) : null}
        </div>
      ))}
      {mayRun && agents.data?.length && !open ? (
        <div className={shared.composer}>
          <select
            aria-label="Agent to run"
            value={chosen}
            onChange={(event) => setChosen(event.target.value)}
          >
            <option value="">Choose an agent…</option>
            {agents.data.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </select>
          <Button small disabled={!chosen || queue.isPending} onClick={() => queue.mutate(chosen)}>
            {queue.isPending ? 'Starting…' : 'Run agent'}
          </Button>
        </div>
      ) : null}
    </div>
  )
}

function isOpen(run: AgentRun): boolean {
  return run.state === 'queued' || run.state === 'running'
}
