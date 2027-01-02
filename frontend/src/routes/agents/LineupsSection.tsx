/**
 * The orders of agents the project has named, and what starts each by itself:
 * "PM, then UX", "Review, when a card reaches Dev complete".
 *
 * A lineup is a saved workflow, and its "starts when" lines are the triggers
 * that point at it. A trigger that points straight at an agent is shown as a
 * lineup of one, and becomes a saved one when it is next saved.
 */

import { Fragment, useState, type ReactNode } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  api,
  type AgentTrigger,
  type AgentWorkflow,
  type TeamAgent,
  type WorkflowStep,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys, useBoard, useTemplates } from '../../api/queries'
import { Person } from '../../components/LineupRow'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { AgentsFirst, Section } from './AgentsSection'
import { usePermissions } from '../usePermissions'
import agentStyles from './Agents.module.css'
import { LineupDialog, type Board, type Lineup } from './LineupDialog'
import { Row } from './Row'

export function Lineups({
  projectKey,
  announce,
}: {
  projectKey: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  const [editing, setEditing] = useState<Lineup | 'new' | null>(null)
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const workflows = useQuery({
    queryKey: queryKeys.agentWorkflows(projectKey),
    queryFn: ({ signal }) => api.listAgentWorkflows(projectKey, signal),
  })
  const triggers = useQuery({
    queryKey: queryKeys.agentTriggers(projectKey),
    queryFn: ({ signal }) => api.listAgentTriggers(projectKey, signal),
  })
  const board = useBoard(projectKey)
  const templates = useTemplates(projectKey)
  const meta = { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) }
  const remove = useMutation({
    meta,
    mutationFn: async (lineup: Lineup) => {
      // Triggers first: a workflow something still starts cannot be deleted.
      for (const trigger of lineup.triggers) await api.deleteAgentTrigger(trigger.id)
      if (lineup.workflow) await api.deleteAgentWorkflow(lineup.workflow.id)
    },
    onSuccess: (_gone, lineup) => announce(`${lineup.name} deleted.`),
  })
  const toggle = useMutation({
    meta,
    mutationFn: (trigger: AgentTrigger) =>
      api.updateAgentTrigger(trigger.id, { enabled: !trigger.enabled }),
    onSuccess: (trigger) => announce(trigger.enabled ? 'Turned on.' : 'Turned off.'),
  })
  const where: Board = { columns: board.data?.columns ?? [], templates: templates.data ?? [] }
  const lineups =
    workflows.data && triggers.data && agents.data
      ? gather(workflows.data, triggers.data, agents.data)
      : null

  return (
    <Section
      title="Lineups"
      blurb="Agents in the order you use often. Start one from a card, or have it start itself when a card reaches a column."
      count={lineups?.length}
      actions={
        may('agents') && agents.data?.length && board.data && lineups ? (
          <Button variant="go" onClick={() => setEditing('new')}>
            + Add a lineup
          </Button>
        ) : null
      }
    >
      <ErrorNotice error={workflows.error ?? triggers.error ?? remove.error ?? toggle.error} />
      {lineups?.length === 0 ? (
        <EmptyState>
          {agents.data?.length === 0 ? (
            <AgentsFirst projectKey={projectKey} />
          ) : (
            'No lineups yet. A card can be given agents without one.'
          )}
        </EmptyState>
      ) : null}
      {lineups?.length ? (
        <div className={agentStyles.skills}>
          {lineups.map((lineup) => (
            <Row
              key={lineup.key}
              name={lineup.name}
              text={stepsLine(lineup.steps)}
              meta={
                lineup.triggers.map((trigger) => sentence(trigger, where)).join(' · ') ||
                'Starts by hand'
              }
              editable={may('agents')}
              busy={remove.isPending}
              actions={lineup.triggers.map((trigger) => (
                <Button
                  key={trigger.id}
                  small
                  disabled={toggle.isPending}
                  title={sentence(trigger, where)}
                  onClick={() => toggle.mutate(trigger)}
                >
                  {trigger.enabled ? 'Turn off' : 'Turn on'}
                </Button>
              ))}
              onEdit={() => setEditing(lineup)}
              onDelete={() => remove.mutate(lineup)}
            />
          ))}
        </div>
      ) : null}
      {editing && agents.data && lineups ? (
        <LineupDialog
          projectKey={projectKey}
          lineup={editing === 'new' ? null : editing}
          agents={agents.data}
          workflows={workflows.data ?? []}
          board={where}
          taken={(triggers.data ?? []).map((trigger) => trigger.name)}
          announce={announce}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  )
}

function gather(
  workflows: AgentWorkflow[],
  triggers: AgentTrigger[],
  agents: TeamAgent[],
): Lineup[] {
  const saved = workflows.map((workflow) => ({
    key: workflow.id,
    name: workflow.name,
    workflow,
    steps: workflow.steps,
    triggers: triggers.filter((trigger) => trigger.workflow_id === workflow.id),
  }))
  const lone = triggers
    .filter((trigger) => trigger.agent_id)
    .map((trigger) => ({
      key: trigger.id,
      name: trigger.name,
      workflow: null,
      steps: [
        {
          kind: 'agent' as const,
          agent_id: trigger.agent_id,
          workflow_id: null,
          name: agents.find((agent) => agent.id === trigger.agent_id)?.name ?? null,
          note: null,
          branches: null,
        },
      ],
      triggers: [trigger],
    }))
  return [...saved, ...lone].sort((a, b) => a.name.localeCompare(b.name))
}

/** "PM → (UX + Coding) → (a person) → Review". */
function stepsLine(steps: readonly WorkflowStep[]): ReactNode {
  return steps.map((step, index) => (
    <Fragment key={index}>
      {index ? ' → ' : null}
      {step.branches ? (
        <>
          (
          {step.branches.map((branch, at) => (
            <Fragment key={at}>
              {at ? ' + ' : null}
              {stepsLine(branch)}
            </Fragment>
          ))}
          )
        </>
      ) : step.kind === 'human' ? (
        <>
          <Person />
          <span className="visually-hidden">Human check</span>
        </>
      ) : (
        (step.name ?? '…')
      )}
    </Fragment>
  ))
}

/** "Starts when a Bug card reaches Dev complete with a pull request". */
function sentence(trigger: AgentTrigger, board: Board): string {
  const template = board.templates.find((each) => each.id === trigger.template_id)?.name
  const column =
    board.columns.find((each) => each.id === trigger.to_column_id)?.name ?? 'a column that is gone'
  const which = trigger.template_id ? `a ${template ?? 'deleted template'} card` : 'a card'
  const pr = trigger.needs_pr ? ' with a pull request' : ''
  const off = trigger.enabled ? '' : ' (off)'
  const who = trigger.run_as_name
    ? trigger.place === 'server'
      ? `, on the server for ${trigger.run_as_name}`
      : `, on ${trigger.run_as_name}'s runner`
    : ', but has nobody to run it: save it again'
  return `Starts when ${which} reaches ${column}${pr}${who}${off}`
}
