/** What puts an agent on a card by itself: "arrives in Dev complete with a pull request". */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  api,
  type AgentTrigger,
  type AgentTriggerInput,
  type AgentWorkflow,
  type BoardColumn,
  type TeamAgent,
  type Template,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys, useBoard, useTemplates } from '../../api/queries'
import { DialogActions, Field, FieldPair, Modal, ModalBody } from '../../components/Modal'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { usePermissions } from '../usePermissions'
import agentStyles from './Agents.module.css'
import { AgentsFirst, Section } from './AgentsSection'
import { Row } from './Row'
import styles from './TeamAgents.module.css'

interface Choices {
  agents: TeamAgent[]
  workflows: AgentWorkflow[]
  columns: BoardColumn[]
  templates: Template[]
}

export function AgentTriggers({
  projectKey,
  announce,
}: {
  projectKey: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  const [editing, setEditing] = useState<AgentTrigger | 'new' | null>(null)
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
    mutationFn: (trigger: AgentTrigger) => api.deleteAgentTrigger(trigger.id),
    onSuccess: (_gone, trigger) => announce(`${trigger.name} deleted.`),
  })
  const toggle = useMutation({
    meta,
    mutationFn: (trigger: AgentTrigger) =>
      api.updateAgentTrigger(trigger.id, { enabled: !trigger.enabled }),
    onSuccess: (trigger) => announce(`${trigger.name} is ${trigger.enabled ? 'on' : 'off'}.`),
  })
  const choices: Choices = {
    agents: agents.data ?? [],
    workflows: workflows.data ?? [],
    columns: board.data?.columns ?? [],
    templates: templates.data ?? [],
  }

  return (
    <Section
      title="Triggers"
      blurb="Put an agent on a card when it reaches a column. At most five a day on one card, so two agents cannot send it back and forth for ever."
      count={triggers.data?.length}
      actions={
        may('agents') && agents.data?.length && board.data ? (
          <Button onClick={() => setEditing('new')}>+ Add a trigger</Button>
        ) : null
      }
    >
      <ErrorNotice error={triggers.error ?? remove.error ?? toggle.error} />
      {triggers.data?.length === 0 ? (
        <EmptyState>
          {agents.data?.length === 0 ? (
            <AgentsFirst projectKey={projectKey} />
          ) : (
            'No triggers yet. Agents start only when somebody puts them on.'
          )}
        </EmptyState>
      ) : null}
      {triggers.data?.length ? (
        <div className={agentStyles.skills}>
          {triggers.data.map((trigger) => (
            <Row
              key={trigger.id}
              name={trigger.name}
              text={sentence(trigger, choices)}
              meta={
                (trigger.enabled ? '' : 'Off · ') +
                (trigger.run_as_name
                  ? `runs on ${trigger.run_as_name}'s runner`
                  : 'nobody to run it: save it again')
              }
              editable={may('agents')}
              busy={remove.isPending}
              actions={
                <Button small disabled={toggle.isPending} onClick={() => toggle.mutate(trigger)}>
                  {trigger.enabled ? 'Turn off' : 'Turn on'}
                </Button>
              }
              onEdit={() => setEditing(trigger)}
              onDelete={() => remove.mutate(trigger)}
            />
          ))}
        </div>
      ) : null}
      {editing ? (
        <TriggerDialog
          projectKey={projectKey}
          trigger={editing === 'new' ? null : editing}
          choices={choices}
          announce={announce}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  )
}

/** "A Bug card in Dev complete with a pull request starts Review". */
function sentence(trigger: AgentTrigger, choices: Choices): string {
  const named = (list: readonly { id: string; name: string }[], id: string | null) =>
    list.find((each) => each.id === id)?.name
  const template = named(choices.templates, trigger.template_id)
  const column = named(choices.columns, trigger.to_column_id) ?? 'a column that is gone'
  const starts =
    named(choices.agents, trigger.agent_id) ?? named(choices.workflows, trigger.workflow_id)
  const which = trigger.template_id ? `A ${template ?? 'deleted template'} card` : 'A card'
  const pr = trigger.needs_pr ? ' with a pull request' : ''
  return `${which} reaching ${column}${pr} starts ${starts ?? '…'}`
}

function TriggerDialog({
  projectKey,
  trigger,
  choices,
  announce,
  onClose,
}: {
  projectKey: string
  trigger: AgentTrigger | null
  choices: Choices
  announce: (message: string) => void
  onClose: () => void
}) {
  const [form, setForm] = useState<AgentTriggerInput>(() => ({
    name: trigger?.name ?? '',
    enabled: trigger?.enabled ?? true,
    to_column_id: trigger?.to_column_id ?? '',
    needs_pr: trigger?.needs_pr ?? false,
    template_id: trigger?.template_id ?? null,
    agent_id: trigger?.agent_id ?? null,
    workflow_id: trigger?.workflow_id ?? null,
  }))
  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: () =>
      trigger ? api.updateAgentTrigger(trigger.id, form) : api.createAgentTrigger(projectKey, form),
    onSuccess: (saved) => {
      announce(trigger ? `${saved.name} saved.` : `${saved.name} added.`)
      onClose()
    },
  })
  const target = form.agent_id
    ? `agent:${form.agent_id}`
    : form.workflow_id
      ? `workflow:${form.workflow_id}`
      : ''

  return (
    <Modal
      title={trigger ? `Edit ${trigger.name}` : 'New trigger'}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel={trigger ? 'Save' : 'Add trigger'}
          pendingLabel="Saving…"
          pending={save.isPending}
          disabled={!form.name.trim() || !form.to_column_id || !target}
          note="What it starts runs on your runner."
          onSubmit={() => save.mutate()}
          onCancel={onClose}
        />
      }
    >
      <ModalBody>
        <ErrorNotice error={save.error} />
        <Field label="Name" required>
          <input
            aria-label="Name"
            value={form.name}
            maxLength={80}
            placeholder="Review what is dev complete"
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
        </Field>
        <FieldPair>
          <Field label="When a card reaches" required>
            <select
              aria-label="When a card reaches"
              value={form.to_column_id}
              onChange={(event) => setForm({ ...form, to_column_id: event.target.value })}
            >
              <option value="">Choose a column…</option>
              {choices.columns.map((column) => (
                <option key={column.id} value={column.id}>
                  {column.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Template">
            <select
              aria-label="Template"
              value={form.template_id ?? ''}
              onChange={(event) => setForm({ ...form, template_id: event.target.value || null })}
            >
              <option value="">Any card</option>
              {choices.templates.map((template) => (
                <option key={template.id} value={template.id}>
                  {template.name}
                </option>
              ))}
            </select>
          </Field>
        </FieldPair>
        <label className={styles.choice}>
          <input
            type="checkbox"
            checked={form.needs_pr}
            onChange={() => setForm({ ...form, needs_pr: !form.needs_pr })}
          />
          <span>
            Only with a pull request{' '}
            <span className={styles.quiet}>whichever of the two comes first</span>
          </span>
        </label>
        <Field label="Start" required>
          <select
            aria-label="Start"
            value={target}
            onChange={(event) => {
              const [kind, id = null] = event.target.value.split(':')
              setForm({
                ...form,
                agent_id: kind === 'agent' ? id : null,
                workflow_id: kind === 'workflow' ? id : null,
              })
            }}
          >
            <option value="">Choose an agent or a workflow…</option>
            <optgroup label="Agents">
              {choices.agents.map((agent) => (
                <option key={agent.id} value={`agent:${agent.id}`}>
                  {agent.name}
                </option>
              ))}
            </optgroup>
            {choices.workflows.length ? (
              <optgroup label="Workflows">
                {choices.workflows.map((workflow) => (
                  <option key={workflow.id} value={`workflow:${workflow.id}`}>
                    {workflow.name}
                  </option>
                ))}
              </optgroup>
            ) : null}
          </select>
        </Field>
      </ModalBody>
    </Modal>
  )
}
