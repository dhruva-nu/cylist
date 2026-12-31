/**
 * The team agents on a card: one row to line them up, the same row to watch
 * them go, and below it what each has handed over.
 *
 * What an agent is doing right now is the agent panel's, which every session
 * reports to.
 */

import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  api,
  type AgentFlow,
  type AgentRun,
  type AgentRunState,
  type AgentWorkflow,
  type RunPlace,
  type WorkflowStepInput,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys, useProjectServer } from '../../api/queries'
import { readStored, writeStored } from '../../storage'
import { usePermissions } from '../../routes/usePermissions'
import { useViewerId } from '../../routes/useViewerId'
import { formatStamp } from '../format'
import { LineupRow, type StepState } from '../LineupRow'
import { ServerRefusal } from '../ServerRefusal'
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

/** Where this reader last started an agent, which is where the next one starts. */
const PLACE_KEY = 'cylist.agents.place'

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
  const [steps, setSteps] = useState<WorkflowStepInput[]>([])
  /** The saved lineup the row was filled from, until it is changed. */
  const [picked, setPicked] = useState<AgentWorkflow | null>(null)
  const [saveAs, setSaveAs] = useState<string | null>(null)
  /** The note to send the agent back with, while one is being written. */
  const [note, setNote] = useState<string | null>(null)

  const [chosen, setChosen] = useState<RunPlace>(() =>
    readStored(PLACE_KEY) === 'server' ? 'server' : 'machine',
  )
  const server = useProjectServer(projectKey)
  // Only a choice where there is one: a project that has not turned its server on has runners.
  const hasServer = server.data?.enabled ?? false
  const place: RunPlace = hasServer ? chosen : 'machine'

  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const lineups = useQuery({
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

  // A failure blocked the card and running it again unblocks it, so the card is read again too.
  const meta = {
    ...handlesOwnErrors,
    ...invalidates(...affects.agentRuns, queryKeys.allBoardCards, queryKeys.allTasks),
  }
  const start = useMutation({
    meta,
    mutationFn: async () => {
      if (picked) await api.startAgentFlow(taskRef, { workflow_id: picked.id, place })
      else if (steps.length === 1) await api.queueAgentRun(taskRef, steps[0]!.agent_id, place)
      else await api.startAgentFlow(taskRef, { steps, place })
    },
    onSuccess: () => {
      clear()
      announce(`Agents are on ${taskRef}.`)
    },
  })
  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: (name: string) => api.createAgentWorkflow(projectKey, { name, steps }),
    onSuccess: (lineup) => {
      setSaveAs(null)
      setPicked(lineup)
      announce(`${lineup.name} saved.`)
    },
  })
  const resume = useMutation({
    meta,
    mutationFn: ({ flow, again }: { flow: AgentFlow; again: boolean }) =>
      api.resumeAgentFlow(flow.id, { again, note: (again && note?.trim()) || null }),
    onSuccess: (sent) => {
      setNote(null)
      announce(`${sent.steps[sent.position]?.agent_name ?? 'The next agent'} is next.`)
    },
  })
  const stopFlow = useMutation({
    meta,
    mutationFn: (flow: AgentFlow) => api.cancelAgentFlow(flow.id),
    onSuccess: (_sent, flow) => announce(`${flow.name} removed.`),
  })
  const stopRun = useMutation({
    meta,
    mutationFn: (run: AgentRun) => api.cancelAgentRun(run.id),
    onSuccess: (run) => announce(`${run.agent_name} removed.`),
  })

  function clear() {
    setSteps([])
    setPicked(null)
    setSaveAs(null)
  }

  const mayRun = may('tasks')
  const live = flows.data?.filter(isLive) ?? []
  // What failed last can be run again, until something else has been started.
  const [latest] = flows.data ?? []
  const shown = latest?.state === 'failed' && !live.length ? [latest] : live
  // An agent put on by itself, outside any lineup.
  const alone = runs.data?.find((run) => isOpen(run) && !run.flow_id)
  const open = (runs.data?.some(isOpen) ?? false) || live.length > 0
  const queued = runs.data?.find((run) => run.state === 'queued')
  // The newest run is the step somebody has to approve, so it is shown opened.
  const deciding = live.some((flow) => flow.state === 'waiting') ? runs.data?.[0]?.id : undefined

  if (runs.data?.length === 0 && !flows.data?.length && (!mayRun || !agents.data?.length)) {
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
          lineups.error ??
          save.error ??
          stopFlow.error ??
          stopRun.error
        }
      />
      <ServerRefusal projectKey={projectKey} error={start.error ?? resume.error} />

      {alone ? (
        <div className={styles.line}>
          <LineupRow
            agents={agents.data ?? []}
            steps={[{ agent_id: alone.agent_id ?? '', approve: false }]}
            names={[alone.agent_name]}
            states={['now']}
          />
          {mayRun ? (
            <Button small disabled={stopRun.isPending} onClick={() => stopRun.mutate(alone)}>
              Remove
            </Button>
          ) : null}
        </div>
      ) : null}

      {shown.map((flow) => {
        const current = flow.steps[flow.position]?.agent_name ?? 'The agent'
        const next = flow.steps[flow.position + 1]?.agent_name
        const decides = flow.state === 'waiting' || flow.state === 'failed'
        return (
          <div key={flow.id} className={styles.flow}>
            <div className={styles.line}>
              <LineupRow
                agents={agents.data ?? []}
                steps={flow.steps}
                names={flow.steps.map((step) => step.agent_name)}
                states={flow.steps.map((_, index) => stateOf(flow, index))}
              />
              {mayRun ? (
                <Button small disabled={stopFlow.isPending} onClick={() => stopFlow.mutate(flow)}>
                  Remove
                </Button>
              ) : null}
            </div>
            <span className={shared.empty}>{says(flow, current)}</span>
            {decides && mayRun ? (
              <div className={styles.decide}>
                {flow.state === 'waiting' && next ? (
                  <Button
                    small
                    variant="go"
                    disabled={resume.isPending}
                    onClick={() => resume.mutate({ flow, again: false })}
                  >
                    Approve → {next}
                  </Button>
                ) : null}
                {note === null ? (
                  <Button small onClick={() => setNote('')}>
                    {flow.state === 'failed' ? `Run ${current} again…` : 'Send back…'}
                  </Button>
                ) : (
                  <>
                    <input
                      aria-label="Note for the agent"
                      autoFocus
                      value={note}
                      maxLength={5000}
                      placeholder={`What should ${current} change? (optional)`}
                      onChange={(event) => setNote(event.target.value)}
                    />
                    <Button
                      small
                      disabled={resume.isPending}
                      onClick={() => resume.mutate({ flow, again: true })}
                    >
                      Run {current} again
                    </Button>
                    <Button small onClick={() => setNote(null)}>
                      Never mind
                    </Button>
                  </>
                )}
              </div>
            ) : null}
          </div>
        )
      })}

      {queued ? (
        <span className={shared.empty}>
          {queued.place === 'server' ? (
            'Waiting for its turn on the server.'
          ) : queued.requested_by === viewerId ? (
            <>
              Starts when <code>cylist runner {projectKey}</code> is running on your machine.
            </>
          ) : (
            `Starts when ${queued.requested_by_name ?? 'somebody'}'s runner is on.`
          )}
        </span>
      ) : null}

      {mayRun && agents.data?.length && !open ? (
        <div className={styles.compose}>
          <div className={styles.line}>
            <LineupRow
              agents={agents.data}
              steps={steps}
              saved={lineups.data ?? []}
              onPick={(lineup) => {
                setPicked(lineup)
                setSteps(lineup.steps.map(({ agent_id, approve }) => ({ agent_id, approve })))
              }}
              onChange={(next) => {
                setPicked(null)
                setSteps(next)
              }}
            />
            {steps.length && hasServer ? (
              <select
                className={styles.place}
                aria-label="Run on"
                value={place}
                onChange={(event) => {
                  const next = event.target.value === 'server' ? 'server' : 'machine'
                  setChosen(next)
                  start.reset()
                  writeStored(PLACE_KEY, next)
                }}
              >
                <option value="machine">On my machine</option>
                <option value="server">On the server</option>
              </select>
            ) : null}
            {steps.length ? (
              <Button small variant="go" disabled={start.isPending} onClick={() => start.mutate()}>
                {start.isPending ? 'Starting…' : 'Start'}
              </Button>
            ) : null}
            {steps.length ? (
              <Button small onClick={clear}>
                Clear
              </Button>
            ) : null}
          </div>
          {steps.length > 1 && !picked && may('agents') ? (
            saveAs === null ? (
              <button type="button" className={styles.link} onClick={() => setSaveAs('')}>
                Save this lineup
              </button>
            ) : (
              <div className={styles.decide}>
                <input
                  aria-label="Lineup name"
                  autoFocus
                  value={saveAs}
                  maxLength={80}
                  placeholder="New feature"
                  onChange={(event) => setSaveAs(event.target.value)}
                />
                <Button
                  small
                  disabled={!saveAs.trim() || save.isPending}
                  onClick={() => save.mutate(saveAs.trim())}
                >
                  Save
                </Button>
              </div>
            )
          ) : null}
        </div>
      ) : null}

      {runs.data?.map((run) => (
        <div key={run.id} className={styles.run}>
          <span>
            <b>{run.agent_name}</b>{' '}
            {run.state === 'queued' && run.place === 'server'
              ? 'Waiting for the server'
              : STATES[run.state]}{' '}
            <span className={shared.aside}>
              · {formatStamp(run.finished_at ?? run.started_at ?? run.created_at)}
              {run.place === 'server' && run.state !== 'queued' ? ' · on the server' : null}
              {run.requested_by_name ? ` · asked by ${run.requested_by_name}` : null}
            </span>
          </span>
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
    </div>
  )
}

function stateOf(flow: AgentFlow, index: number): StepState {
  if (index < flow.position) return 'done'
  if (index > flow.position || flow.state === 'pending') return 'ahead'
  if (flow.state === 'waiting') return 'done'
  return flow.state === 'failed' ? 'stopped' : 'now'
}

function says(flow: AgentFlow, current: string): string {
  const by = flow.triggered ? `${flow.name}, started by itself. ` : ''
  switch (flow.state) {
    case 'pending':
      return `${by}Starts when the agent on the card is done.`
    case 'waiting':
      return `${by}${current} is done. Read its handover below, then decide.`
    case 'failed':
      return `${by}Stopped at ${current}.`
    default:
      return `${by}${current} is on it.`
  }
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
