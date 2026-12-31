/**
 * The orders of agents the project has named, and what starts each by itself:
 * "PM, then UX", "Review, when a card reaches Dev complete".
 *
 * A lineup is a saved workflow, and its "starts when" lines are the triggers
 * that point at it. A trigger that points straight at an agent is shown as a
 * lineup of one, and becomes a saved one when it is next saved.
 */

import { Fragment, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  api,
  type AgentTrigger,
  type AgentTriggerInput,
  type AgentWorkflow,
  type BoardColumn,
  type TeamAgent,
  type Template,
  type WorkflowStepInput,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import {
  affects,
  invalidates,
  queryKeys,
  useBoard,
  useProjectServer,
  useTemplates,
} from '../../api/queries'
import { LineupRow, Person } from '../../components/LineupRow'
import { ServerRefusal } from '../../components/ServerRefusal'
import { DialogActions, Field, Modal, ModalBody } from '../../components/Modal'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { AgentsFirst, Section } from './AgentsSection'
import { usePermissions } from '../usePermissions'
import agentStyles from './Agents.module.css'
import { Row } from './Row'
import styles from './TeamAgents.module.css'

interface Lineup {
  /** Its workflow's, or its trigger's where it is a lone agent's. */
  key: string
  name: string
  workflow: AgentWorkflow | null
  steps: WorkflowStepInput[]
  triggers: AgentTrigger[]
}

/** One "starts when" line. No id until it has been saved. */
type Rule = Pick<
  AgentTrigger,
  'enabled' | 'to_column_id' | 'needs_pr' | 'template_id' | 'place'
> & {
  id: string | null
}

interface Board {
  columns: BoardColumn[]
  templates: Template[]
}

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
  const lineups = workflows.data && triggers.data ? gather(workflows.data, triggers.data) : null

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
              text={stepsLine(lineup.steps, agents.data ?? [])}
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
          board={where}
          taken={(triggers.data ?? []).map((trigger) => trigger.name)}
          announce={announce}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  )
}

function gather(workflows: AgentWorkflow[], triggers: AgentTrigger[]): Lineup[] {
  const saved = workflows.map((workflow) => ({
    key: workflow.id,
    name: workflow.name,
    workflow,
    steps: workflow.steps.map(({ agent_id, approve }) => ({ agent_id, approve })),
    triggers: triggers.filter((trigger) => trigger.workflow_id === workflow.id),
  }))
  const lone = triggers
    .filter((trigger) => trigger.agent_id)
    .map((trigger) => ({
      key: trigger.id,
      name: trigger.name,
      workflow: null,
      steps: [{ agent_id: trigger.agent_id!, approve: false }],
      triggers: [trigger],
    }))
  return [...saved, ...lone].sort((a, b) => a.name.localeCompare(b.name))
}

/** "PM → (a person) → UX → Coding". */
function stepsLine(steps: readonly WorkflowStepInput[], agents: readonly TeamAgent[]) {
  return steps.map((step, index) => (
    <Fragment key={index}>
      {agents.find((agent) => agent.id === step.agent_id)?.name ?? '…'}
      {index === steps.length - 1 ? null : ' → '}
      {index < steps.length - 1 && step.approve ? (
        <>
          <Person />
          <span className="visually-hidden">Human check</span>
          {' → '}
        </>
      ) : null}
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

function LineupDialog({
  projectKey,
  lineup,
  agents,
  board,
  taken,
  announce,
  onClose,
}: {
  projectKey: string
  lineup: Lineup | null
  agents: TeamAgent[]
  board: Board
  /** Trigger names in use, which a new one has to avoid. */
  taken: string[]
  announce: (message: string) => void
  onClose: () => void
}) {
  const [name, setName] = useState(lineup?.name ?? '')
  const [steps, setSteps] = useState<WorkflowStepInput[]>(lineup?.steps ?? [])
  const [rules, setRules] = useState<Rule[]>(() => lineup?.triggers.map(ruleOf) ?? [])
  // Kept as it goes, so saving again after a refusal changes what was made rather than adding more.
  const [workflowId, setWorkflowId] = useState(lineup?.workflow?.id ?? null)

  const server = useProjectServer(projectKey)
  const hasServer = server.data?.enabled ?? false

  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: async () => {
      const input = { name: name.trim(), steps }
      const workflow = workflowId
        ? await api.updateAgentWorkflow(workflowId, input)
        : await api.createAgentWorkflow(projectKey, input)
      setWorkflowId(workflow.id)

      const before = lineup?.triggers ?? []
      for (const trigger of before) {
        if (!rules.some((rule) => rule.id === trigger.id)) await api.deleteAgentTrigger(trigger.id)
      }
      const names = new Set(taken)
      for (const [index, rule] of rules.entries()) {
        const { id, ...fields } = rule
        const target = { workflow_id: workflow.id, agent_id: null }
        if (id) {
          const old = before.find((trigger) => trigger.id === id)
          // Saving a trigger makes its runs yours, so one left alone is left alone.
          if (old && old.workflow_id === workflow.id && same(ruleOf(old), rule)) continue
          await api.updateAgentTrigger(id, { ...fields, ...target })
        } else {
          const body: AgentTriggerInput = {
            ...fields,
            ...target,
            name: unused(workflow.name, names),
          }
          const made = await api.createAgentTrigger(projectKey, body)
          names.add(made.name)
          setRules((now) => now.map((each, at) => (at === index ? { ...each, id: made.id } : each)))
        }
      }
      return workflow
    },
    onSuccess: (saved) => {
      announce(`${saved.name} saved.`)
      onClose()
    },
  })

  function patch(index: number, change: Partial<Rule>) {
    setRules(rules.map((rule, at) => (at === index ? { ...rule, ...change } : rule)))
  }

  return (
    <Modal
      title={lineup ? `Edit ${lineup.name}` : 'New lineup'}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel={lineup ? 'Save' : 'Add lineup'}
          pendingLabel="Saving…"
          pending={save.isPending}
          disabled={!name.trim() || !steps.length || rules.some((rule) => !rule.to_column_id)}
          onSubmit={() => save.mutate()}
          onCancel={onClose}
        />
      }
    >
      <ModalBody>
        <ServerRefusal projectKey={projectKey} error={save.error} />
        <Field label="Name" required>
          <input
            aria-label="Name"
            value={name}
            maxLength={80}
            placeholder="New feature"
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <Field label="Agents" required>
          <LineupRow agents={agents} steps={steps} onChange={setSteps} />
        </Field>
        <Field
          label="Starts"
          hint={
            rules.length
              ? 'What starts by itself uses the runner, or on the server the key, of whoever saved the rule. At most five a day on one card.'
              : 'By hand, from a card.'
          }
        >
          <div className={styles.rules}>
            {rules.map((rule, index) => (
              <div key={rule.id ?? index} className={styles.rule}>
                <span>When</span>
                <select
                  aria-label="Template"
                  value={rule.template_id ?? ''}
                  onChange={(event) => patch(index, { template_id: event.target.value || null })}
                >
                  <option value="">any card</option>
                  {board.templates.map((template) => (
                    <option key={template.id} value={template.id}>
                      a {template.name} card
                    </option>
                  ))}
                </select>
                <span>reaches</span>
                <select
                  aria-label="Column"
                  value={rule.to_column_id}
                  onChange={(event) => patch(index, { to_column_id: event.target.value })}
                >
                  <option value="">choose a column…</option>
                  {board.columns.map((column) => (
                    <option key={column.id} value={column.id}>
                      {column.name}
                    </option>
                  ))}
                </select>
                <label className={styles.choice}>
                  <input
                    type="checkbox"
                    checked={rule.needs_pr}
                    onChange={() => patch(index, { needs_pr: !rule.needs_pr })}
                  />
                  with a pull request
                </label>
                {hasServer || rule.place === 'server' ? (
                  <select
                    aria-label="Run on"
                    value={rule.place}
                    onChange={(event) =>
                      patch(index, {
                        place: event.target.value === 'server' ? 'server' : 'machine',
                      })
                    }
                  >
                    <option value="machine">runs on my machine</option>
                    <option value="server">runs on the server</option>
                  </select>
                ) : null}
                <Button
                  small
                  aria-label="Remove this rule"
                  onClick={() => setRules(rules.filter((_, at) => at !== index))}
                >
                  ×
                </Button>
              </div>
            ))}
            <div>
              <Button
                small
                onClick={() =>
                  setRules([
                    ...rules,
                    {
                      id: null,
                      enabled: true,
                      to_column_id: '',
                      needs_pr: false,
                      template_id: null,
                      place: 'machine',
                    },
                  ])
                }
              >
                {rules.length ? '+ Another rule' : '+ Start by itself'}
              </Button>
            </div>
          </div>
        </Field>
      </ModalBody>
    </Modal>
  )
}

function ruleOf(trigger: AgentTrigger): Rule {
  const { id, enabled, to_column_id, needs_pr, template_id, place } = trigger
  return { id, enabled, to_column_id, needs_pr, template_id, place }
}

function same(a: Rule, b: Rule): boolean {
  return (
    a.enabled === b.enabled &&
    a.to_column_id === b.to_column_id &&
    a.needs_pr === b.needs_pr &&
    a.template_id === b.template_id &&
    a.place === b.place
  )
}

/** A trigger has to have a name of its own, though nobody here is shown it. */
function unused(name: string, taken: ReadonlySet<string>): string {
  let candidate = name
  for (let count = 2; taken.has(candidate); count += 1)
    candidate = `${name.slice(0, 70)} (${count})`
  return candidate
}
