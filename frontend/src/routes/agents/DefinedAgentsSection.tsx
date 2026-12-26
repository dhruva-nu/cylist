/** The project's own agents: each with its prompt, what it may do, and the cards it has. */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type ProjectAgent, type Task } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { queryKeys, useProjectAgents } from '../../api/queries'
import { OpenCard } from '../../components/OpenCard'
import { Button, EmptyState, ErrorBanner, ErrorNotice, cardStyles } from '../../components/ui'
import { usePermissions } from '../usePermissions'
import { AgentDialog } from './AgentDialog'
import { Section } from './AgentsSection'
import { AssignCardsDialog } from './AssignCardsDialog'
import styles from './DefinedAgents.module.css'
import { actionLabels, runCommand } from './agentActions'

type Dialog =
  | { kind: 'edit'; agent: ProjectAgent | null }
  | { kind: 'assign'; agent: ProjectAgent }
  | { kind: 'card'; reference: string }

export function DefinedAgents({
  projectKey,
  announce,
}: {
  projectKey: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  const agents = useProjectAgents(projectKey)
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const close = () => setDialog(null)

  return (
    <Section
      title="Your agents"
      blurb="Each has a prompt and the actions it may take. Give one a card, then run the card on your machine with cylist run: the agent works it under that prompt and is refused everything else."
      count={agents.data?.length}
      actions={
        may('agents') ? (
          <Button variant="go" onClick={() => setDialog({ kind: 'edit', agent: null })}>
            + New agent
          </Button>
        ) : null
      }
    >
      <ErrorNotice error={agents.error} />
      {agents.isPending ? <EmptyState>Loading agents…</EmptyState> : null}
      {agents.data?.length === 0 ? (
        <EmptyState>
          No agents yet.
          <br />
          Add one for each way of working you repeat: a reviewer that only comments, a coder that
          edits and runs the tests.
        </EmptyState>
      ) : null}

      {agents.data?.length ? (
        <ul className={styles.agents}>
          {agents.data.map((agent) => (
            <AgentCard
              key={agent.id}
              agent={agent}
              mayEdit={may('agents')}
              mayAssign={may('tasks')}
              announce={announce}
              onOpen={setDialog}
            />
          ))}
        </ul>
      ) : null}

      {dialog?.kind === 'edit' ? (
        <AgentDialog
          projectKey={projectKey}
          agent={dialog.agent}
          announce={announce}
          onClose={close}
        />
      ) : null}
      {dialog?.kind === 'assign' ? (
        <AssignCardsDialog
          projectKey={projectKey}
          agent={dialog.agent}
          announce={announce}
          onClose={close}
        />
      ) : null}
      {dialog?.kind === 'card' ? (
        <OpenCard
          projectKey={projectKey}
          reference={dialog.reference}
          onOpen={(reference) => setDialog({ kind: 'card', reference })}
          onClose={close}
        />
      ) : null}
    </Section>
  )
}

function AgentCard({
  agent,
  mayEdit,
  mayAssign,
  announce,
  onOpen,
}: {
  agent: ProjectAgent
  mayEdit: boolean
  mayAssign: boolean
  announce: (message: string) => void
  onOpen: (dialog: Dialog) => void
}) {
  const labels = actionLabels(agent.actions)

  return (
    <li className={`${cardStyles.card} ${styles.agent}`}>
      <div className={styles.head}>
        <h3>{agent.name}</h3>
        <div className={styles.buttons}>
          {mayAssign ? (
            <Button small onClick={() => onOpen({ kind: 'assign', agent })}>
              Assign cards
            </Button>
          ) : null}
          {mayEdit ? (
            <Button
              small
              aria-label={`Edit ${agent.name}`}
              onClick={() => onOpen({ kind: 'edit', agent })}
            >
              Edit
            </Button>
          ) : null}
        </div>
      </div>

      <p className={styles.prompt}>{agent.prompt}</p>

      <ul className={styles.chips} aria-label={`What ${agent.name} may do`}>
        {labels.length ? (
          labels.map((label) => <li key={label}>{label}</li>)
        ) : (
          <li>Only reads the board and asks</li>
        )}
      </ul>

      <AgentCards agent={agent} mayAssign={mayAssign} announce={announce} onOpen={onOpen} />
    </li>
  )
}

/** The open work an agent has, each with the way to start it and to take it back. */
function AgentCards({
  agent,
  mayAssign,
  announce,
  onOpen,
}: {
  agent: ProjectAgent
  mayAssign: boolean
  announce: (message: string) => void
  onOpen: (dialog: Dialog) => void
}) {
  /** A command the clipboard would not take, put on screen to copy by hand. */
  const [uncopied, setUncopied] = useState<string | null>(null)
  const hasWork = agent.open_task_count > 0
  const tasks = useQuery({
    queryKey: queryKeys.agentTasks(agent.id),
    queryFn: ({ signal }) => api.listAgentTasks(agent.id, signal),
    enabled: hasWork,
  })
  const unassign = useMutation({
    meta: handlesOwnErrors,
    mutationFn: (task: Task) => api.updateTask(task.reference, { agent_id: null }),
    onSuccess: (task) => announce(`${task.reference} taken off ${agent.name}.`),
  })

  async function copy(command: string) {
    try {
      await navigator.clipboard.writeText(command)
      setUncopied(null)
      announce(`Copied ${command}.`)
    } catch {
      setUncopied(command)
    }
  }

  if (!hasWork) return <p className={styles.idle}>No open cards.</p>

  return (
    <div className={styles.work}>
      <h4>{agent.open_task_count === 1 ? '1 open card' : `${agent.open_task_count} open cards`}</h4>
      <ErrorNotice error={tasks.error ?? unassign.error} />
      {uncopied ? (
        <ErrorBanner>
          Could not reach the clipboard. Copy it by hand: <code>{uncopied}</code>
        </ErrorBanner>
      ) : null}
      <ul className={styles.cards}>
        {(tasks.data ?? []).map((task) => {
          const command = runCommand(task)
          return (
            <li key={task.id}>
              <button
                type="button"
                className={styles.cardLink}
                onClick={() => onOpen({ kind: 'card', reference: task.reference })}
              >
                <span className={styles.cardRef}>{task.reference}</span>
                <span className={styles.cardTitle}>{task.title}</span>
              </button>
              {command ? (
                <Button
                  small
                  variant="ghost"
                  title={command}
                  aria-label={`Copy the command that runs ${task.reference}`}
                  onClick={() => void copy(command)}
                >
                  Copy run
                </Button>
              ) : null}
              {mayAssign ? (
                <Button
                  small
                  variant="ghost"
                  title={`Take it off ${agent.name}`}
                  aria-label={`Take ${task.reference} off ${agent.name}`}
                  disabled={unassign.isPending}
                  onClick={() => unassign.mutate(task)}
                >
                  ×
                </Button>
              ) : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
