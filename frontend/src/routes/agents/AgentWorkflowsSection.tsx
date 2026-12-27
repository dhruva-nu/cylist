/** The orders of agents the project has named: listed, added and changed here. */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  api,
  type AgentWorkflow,
  type AgentWorkflowInput,
  type TeamAgent,
  type WorkflowStep,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { AgentSteps } from '../../components/AgentSteps'
import { DialogActions, Field, Modal, ModalBody } from '../../components/Modal'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { usePermissions } from '../usePermissions'
import agentStyles from './Agents.module.css'
import { AgentsFirst, Section } from './AgentsSection'
import { Row } from './Row'

export function AgentWorkflows({
  projectKey,
  announce,
}: {
  projectKey: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  const [editing, setEditing] = useState<AgentWorkflow | 'new' | null>(null)
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const workflows = useQuery({
    queryKey: queryKeys.agentWorkflows(projectKey),
    queryFn: ({ signal }) => api.listAgentWorkflows(projectKey, signal),
  })
  const remove = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: (workflow: AgentWorkflow) => api.deleteAgentWorkflow(workflow.id),
    onSuccess: (_gone, workflow) => announce(`${workflow.name} deleted.`),
  })

  return (
    <Section
      title="Workflows"
      blurb="Agents in order, one after another on the same card. Each gets what those before it handed over."
      count={workflows.data?.length}
      actions={
        may('agents') && agents.data?.length ? (
          <Button onClick={() => setEditing('new')}>+ Add a workflow</Button>
        ) : null
      }
    >
      <ErrorNotice error={workflows.error ?? remove.error} />
      {workflows.data?.length === 0 ? (
        <EmptyState>
          {agents.data?.length === 0 ? (
            <AgentsFirst projectKey={projectKey} />
          ) : (
            'No workflows yet. A card can also be given steps of its own.'
          )}
        </EmptyState>
      ) : null}
      {workflows.data?.length ? (
        <div className={agentStyles.skills}>
          {workflows.data.map((workflow) => (
            <Row
              key={workflow.id}
              name={workflow.name}
              text={stepsLine(workflow.steps)}
              editable={may('agents')}
              busy={remove.isPending}
              onEdit={() => setEditing(workflow)}
              onDelete={() => remove.mutate(workflow)}
            />
          ))}
        </div>
      ) : null}
      {editing && agents.data ? (
        <WorkflowDialog
          projectKey={projectKey}
          workflow={editing === 'new' ? null : editing}
          agents={agents.data}
          announce={announce}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  )
}

/** "PM (approved) → UX → Coding". */
function stepsLine(steps: readonly WorkflowStep[]): string {
  return steps
    .map((step, index) =>
      step.approve && index < steps.length - 1 ? `${step.agent_name} (approved)` : step.agent_name,
    )
    .join(' → ')
}

function WorkflowDialog({
  projectKey,
  workflow,
  agents,
  announce,
  onClose,
}: {
  projectKey: string
  workflow: AgentWorkflow | null
  agents: TeamAgent[]
  announce: (message: string) => void
  onClose: () => void
}) {
  const [form, setForm] = useState<AgentWorkflowInput>(() => ({
    name: workflow?.name ?? '',
    steps: workflow?.steps.map(({ agent_id, approve }) => ({ agent_id, approve })) ?? [],
  }))
  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: () =>
      workflow
        ? api.updateAgentWorkflow(workflow.id, form)
        : api.createAgentWorkflow(projectKey, form),
    onSuccess: (saved) => {
      announce(workflow ? `${saved.name} saved.` : `${saved.name} added.`)
      onClose()
    },
  })

  return (
    <Modal
      title={workflow ? `Edit ${workflow.name}` : 'New workflow'}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel={workflow ? 'Save' : 'Add workflow'}
          pendingLabel="Saving…"
          pending={save.isPending}
          disabled={!form.name.trim() || !form.steps.length}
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
            placeholder="New feature"
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
        </Field>
        <Field
          label="Steps"
          required
          hint="If a step fails, the card is blocked until somebody runs it again."
        >
          <AgentSteps
            agents={agents}
            steps={form.steps}
            onChange={(steps) => setForm({ ...form, steps })}
          />
        </Field>
      </ModalBody>
    </Modal>
  )
}
