/**
 * The team agents that have been put on a card, and putting one on.
 *
 * What an agent is doing right now is the agent panel's, which every session
 * reports to. This is the part around it: who was sent, whether a runner has
 * picked it up, and what it handed over.
 */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  api,
  type AgentFlow,
  type AgentRun,
  type AgentRunState,
  type WorkflowStepInput,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { usePermissions } from '../../routes/usePermissions'
import { useViewerId } from '../../routes/useViewerId'
import { AgentSteps } from '../AgentSteps'
import { formatStamp } from '../format'
import { Markdown } from '../Markdown'
import { Button, ErrorNotice } from '../ui'
import { AgentFlowPanel } from './AgentFlowPanel'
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

/** The picker's value for "these steps, for this card alone". */
const OWN_STEPS = 'steps'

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
  /** `agent:<id>`, `workflow:<id>`, {@link OWN_STEPS}, or nothing yet. */
  const [chosen, setChosen] = useState('')
  const [steps, setSteps] = useState<WorkflowStepInput[]>([])
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const workflows = useQuery({
    queryKey: queryKeys.agentWorkflows(projectKey),
    queryFn: ({ signal }) => api.listAgentWorkflows(projectKey, signal),
  })
  const flows = useQuery({
    queryKey: queryKeys.agentFlows(taskRef),
    queryFn: ({ signal }) => api.listAgentFlows(taskRef, signal),
    refetchInterval: (query) => (query.state.data?.some(isMoving) ? POLL_MS : false),
  })
  const runs = useQuery({
    queryKey: queryKeys.agentRuns(taskRef),
    queryFn: ({ signal }) => api.listAgentRuns(taskRef, signal),
    // A runner claiming a run is not news on the board's socket.
    refetchInterval: (query) => (query.state.data?.some(isOpen) ? POLL_MS : false),
  })
  const queue = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.agentRuns) },
    mutationFn: async () => {
      const [kind, id = ''] = chosen.split(':')
      if (kind === 'agent') return (await api.queueAgentRun(taskRef, id)).agent_name
      const input = kind === 'workflow' ? { workflow_id: id } : { steps }
      return (await api.startAgentFlow(taskRef, input)).steps[0]?.agent_name
    },
    onSuccess: (name) => {
      setChosen('')
      setSteps([])
      announce(`${name ?? 'The agent'} is on ${taskRef}.`)
    },
  })
  const cancel = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.agentRuns) },
    mutationFn: (run: AgentRun) => api.cancelAgentRun(run.id),
    onSuccess: (run) => announce(`${run.agent_name} cancelled.`),
  })

  const mayRun = may('tasks')
  const live = flows.data?.filter(isLive) ?? []
  // What failed last can be run again, until something else has been started.
  const [latest] = flows.data ?? []
  const shown = latest?.state === 'failed' && !live.length ? [latest] : live
  const open = (runs.data?.some(isOpen) ?? false) || live.length > 0
  // The newest run is the step somebody has to approve, so it is shown opened.
  const deciding = live.some((flow) => flow.state === 'waiting') ? runs.data?.[0]?.id : undefined
  const ready = chosen === OWN_STEPS ? steps.length > 0 : chosen !== ''

  if (runs.data?.length === 0 && (!mayRun || !agents.data?.length)) {
    return (
      <span className={shared.empty}>None. Add the team&apos;s agents on the Agents page.</span>
    )
  }

  return (
    <div className={styles.runs}>
      <ErrorNotice
        error={
          runs.error ??
          flows.error ??
          agents.error ??
          workflows.error ??
          queue.error ??
          cancel.error
        }
      />
      {shown.map((flow) => (
        <AgentFlowPanel key={flow.id} flow={flow} mayRun={mayRun} announce={announce} />
      ))}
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
            {isOpen(run) && mayRun && !run.flow_id ? (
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
          {run.note ? <span className={shared.empty}>Told: {run.note}</span> : null}
          {run.error ? <span className={styles.error}>{run.error}</span> : null}
          {run.handover ? (
            <details open={run.id === deciding}>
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
            <optgroup label="One agent">
              {agents.data.map((agent) => (
                <option key={agent.id} value={`agent:${agent.id}`}>
                  {agent.name}
                </option>
              ))}
            </optgroup>
            <optgroup label="One after another">
              {workflows.data?.map((workflow) => (
                <option key={workflow.id} value={`workflow:${workflow.id}`}>
                  {workflow.name}
                </option>
              ))}
              <option value={OWN_STEPS}>Steps for this card…</option>
            </optgroup>
          </select>
          <Button small disabled={!ready || queue.isPending} onClick={() => queue.mutate()}>
            {queue.isPending ? 'Starting…' : chosen.startsWith('agent:') ? 'Run agent' : 'Start'}
          </Button>
        </div>
      ) : null}
      {chosen === OWN_STEPS && agents.data && !open ? (
        <AgentSteps agents={agents.data} steps={steps} onChange={setSteps} />
      ) : null}
    </div>
  )
}

/** On the card, or about to be. */
function isLive(flow: AgentFlow): boolean {
  return isMoving(flow) || flow.state === 'waiting'
}

/** Changes without anybody here doing anything. */
function isMoving(flow: AgentFlow): boolean {
  return flow.state === 'pending' || flow.state === 'running'
}

function isOpen(run: AgentRun): boolean {
  return run.state === 'queued' || run.state === 'running'
}
