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
  type FlowStep,
  type RowStep,
  type RunPlace,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys, useProjectServer } from '../../api/queries'
import { readStored, writeStored } from '../../storage'
import { usePermissions } from '../../routes/usePermissions'
import { useViewerId } from '../../routes/useViewerId'
import { formatStamp } from '../format'
import { LineupRow } from '../LineupRow'
import { around, asRow, leaves, listed } from '../lineupSteps'
import { ServerRefusal } from '../ServerRefusal'
import { StepsRow } from '../StepsRow'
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
  const [steps, setSteps] = useState<RowStep[]>([])
  /** The saved lineup that was picked, until the row it filled is changed. */
  const [picked, setPicked] = useState<AgentWorkflow | null>(null)
  const [saveAs, setSaveAs] = useState<string | null>(null)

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
    mutationFn: ({ flow, ...answer }: Answer & { flow: AgentFlow }) =>
      api.resumeAgentFlow(flow.id, answer),
    onSuccess: (sent) => {
      const on = running(sent)
      announce(on.length ? `${listed(on)} ${on.length > 1 ? 'are' : 'is'} next.` : 'Sent on.')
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
  const ready = steps.length > 0 || picked !== null
  const live = flows.data?.filter(isLive) ?? []
  // What failed last can be run again, until something else has been started.
  const [latest] = flows.data ?? []
  const shown = latest?.state === 'failed' && !live.length ? [latest] : live
  // An agent put on by itself, outside any lineup.
  const alone = runs.data?.find((run) => isOpen(run) && !run.flow_id)
  const open = (runs.data?.some(isOpen) ?? false) || live.length > 0
  const queued = runs.data?.find((run) => run.state === 'queued')
  const deciding = new Set(live.flatMap((flow) => toRead(flow, runs.data ?? [])))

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
          <StepsRow
            steps={[
              {
                kind: 'agent',
                step: null,
                state: 'running',
                agent_id: alone.agent_id,
                name: alone.agent_name,
                note: null,
                branches: null,
              },
            ]}
          />
          {mayRun ? (
            <Button small disabled={stopRun.isPending} onClick={() => stopRun.mutate(alone)}>
              Remove
            </Button>
          ) : null}
        </div>
      ) : null}

      {shown.map((flow) => (
        <div key={flow.id} className={styles.flow}>
          <div className={styles.line}>
            <StepsRow steps={flow.steps} />
            {mayRun ? (
              <Button small disabled={stopFlow.isPending} onClick={() => stopFlow.mutate(flow)}>
                Remove
              </Button>
            ) : null}
          </div>
          <span className={shared.empty}>{says(flow)}</span>
          {mayRun
            ? toDecide(flow).map((check) => (
                <Decide
                  key={check?.step ?? 'failed'}
                  flow={flow}
                  check={check}
                  pending={resume.isPending}
                  onAnswer={(answer) => resume.mutate({ flow, ...answer })}
                />
              ))
            : null}
        </div>
      ))}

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
            {picked && !steps.length ? (
              <StepsRow steps={picked.steps} />
            ) : (
              <LineupRow
                agents={agents.data}
                steps={steps}
                saved={lineups.data ?? []}
                onPick={(lineup) => {
                  setPicked(lineup)
                  // One with more to it than a row can show is started as it is.
                  setSteps(asRow(lineup.steps) ?? [])
                }}
                onChange={(next) => {
                  setPicked(null)
                  setSteps(next)
                }}
              />
            )}
            {ready && hasServer ? (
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
            {ready ? (
              <Button small variant="go" disabled={start.isPending} onClick={() => start.mutate()}>
                {start.isPending ? 'Starting…' : 'Start'}
              </Button>
            ) : null}
            {ready ? (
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
            <details open={deciding.has(run.id)}>
              <summary>Handover</summary>
              <Markdown source={run.handover} />
            </details>
          ) : null}
        </div>
      ))}
    </div>
  )
}

interface Answer {
  /** The check it answers, or null for what failed. */
  step: number | null
  again: boolean
  note: string | null
}

/** One check's answer, or what to do about a failure where there is no check. */
function Decide({
  flow,
  check,
  pending,
  onAnswer,
}: {
  flow: AgentFlow
  check: FlowStep | null
  pending: boolean
  onAnswer: (answer: Answer) => void
}) {
  /** The note to send the agent back with, while one is being written. */
  const [note, setNote] = useState<string | null>(null)
  const { before, after } = check
    ? around(flow.steps, check)
    : { before: leaves(flow.steps).filter((step) => step.state === 'failed'), after: [] }
  const who = listed(before)
  const step = check?.step ?? null

  return (
    <div className={styles.decide}>
      {check ? (
        <Button
          small
          variant="go"
          disabled={pending}
          onClick={() => onAnswer({ step, again: false, note: null })}
        >
          {after.length ? `Approve → ${listed(after)}` : `Approve${who ? ` ${who}` : ''}`}
        </Button>
      ) : null}
      {!before.length ? null : note === null ? (
        <Button small onClick={() => setNote('')}>
          {check ? 'Send back…' : `Run ${who} again…`}
        </Button>
      ) : (
        <>
          <input
            aria-label="Note for the agent"
            autoFocus
            value={note}
            maxLength={5000}
            placeholder={`What should ${who} change? (optional)`}
            onChange={(event) => setNote(event.target.value)}
          />
          <Button
            small
            disabled={pending}
            onClick={() => onAnswer({ step, again: true, note: note.trim() || null })}
          >
            Run {who} again
          </Button>
          <Button small onClick={() => setNote(null)}>
            Never mind
          </Button>
        </>
      )}
    </div>
  )
}

/** The checks waiting for somebody, or a null where it failed instead. */
function toDecide(flow: AgentFlow): (FlowStep | null)[] {
  if (flow.state === 'failed') return [null]
  if (flow.state !== 'running' && flow.state !== 'waiting') return []
  return leaves(flow.steps).filter((step) => step.state === 'waiting')
}

/** The newest run of each agent before a waiting check: what there is to decide on. */
function toRead(flow: AgentFlow, runs: readonly AgentRun[]): string[] {
  return toDecide(flow)
    .flatMap((check) => (check ? around(flow.steps, check).before : []))
    .flatMap(
      (step) => runs.find((run) => run.flow_id === flow.id && run.step === step.step)?.id ?? [],
    )
}

function running(flow: AgentFlow): FlowStep[] {
  return leaves(flow.steps).filter((step) => step.state === 'running')
}

function says(flow: AgentFlow): string {
  const by = flow.triggered ? `${flow.name}, started by itself. ` : ''
  const on = running(flow)
  const going = on.length ? `${listed(on)} ${on.length > 1 ? 'are' : 'is'} on it. ` : ''
  switch (flow.state) {
    case 'pending':
      return `${by}Starts when the agent on the card is done.`
    case 'failed': {
      const failed = leaves(flow.steps).filter((step) => step.state === 'failed')
      const stopped = leaves(flow.steps).filter((step) => step.state === 'stopped')
      const too = stopped.length ? ` ${listed(stopped)} stopped with it, and will start over.` : ''
      return `${by}Stopped at ${listed(failed) || 'an agent'}.${too}`
    }
    default: {
      const before = toDecide(flow).flatMap((check) =>
        check ? around(flow.steps, check).before : [],
      )
      const checks = toDecide(flow).length
      if (!checks) return `${by}${going}`.trim()
      const done = before.length
        ? `${listed(before)} ${before.length > 1 ? 'are' : 'is'} done. Read the handover below, then decide.`
        : 'Waiting for somebody to say go on.'
      return `${by}${going}${done}`
    }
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
