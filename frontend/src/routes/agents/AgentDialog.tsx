import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type ProjectAgent, type ProjectAgentInput } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { Field, Modal, ModalBody } from '../../components/Modal'
import { Button, ErrorNotice } from '../../components/ui'
import styles from './DefinedAgents.module.css'
import { AGENT_ACTIONS, toggled } from './agentActions'

/** What a new agent opens with: enough to look at the work and say something. */
const NEW_AGENT: ProjectAgentInput = {
  name: '',
  prompt: '',
  actions: ['read_files', 'comment'],
}

/** Adds an agent, or edits one: its name, its prompt and what it may do. */
export function AgentDialog({
  projectKey,
  agent,
  announce,
  onClose,
}: {
  projectKey: string
  /** The agent being edited, or null to add one. */
  agent: ProjectAgent | null
  announce: (message: string) => void
  onClose: () => void
}) {
  const [form, setForm] = useState<ProjectAgentInput>(() =>
    agent ? { name: agent.name, prompt: agent.prompt, actions: agent.actions } : NEW_AGENT,
  )
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  // No `invalidates` on either: a card says the name of the agent it is with, so
  // the cards on screen are read again along with the agents.
  const save = useMutation({
    meta: handlesOwnErrors,
    mutationFn: () => (agent ? api.updateAgent(agent.id, form) : api.createAgent(projectKey, form)),
    onSuccess: (saved) => {
      announce(agent ? `${saved.name} saved.` : `${saved.name} added.`)
      onClose()
    },
  })

  const remove = useMutation({
    meta: handlesOwnErrors,
    mutationFn: (doomed: ProjectAgent) => api.deleteAgent(doomed.id),
    onSuccess: (_gone, doomed) => {
      announce(`${doomed.name} deleted. Its cards are still on the board.`)
      onClose()
    },
  })

  const busy = save.isPending || remove.isPending
  const ready = Boolean(form.name.trim() && form.prompt.trim())

  return (
    <Modal
      wide
      title={agent ? `Edit ${agent.name}` : 'New agent'}
      onClose={onClose}
      footer={
        <>
          {agent ? (
            <Button
              danger
              disabled={busy}
              onClick={() => (confirmingDelete ? remove.mutate(agent) : setConfirmingDelete(true))}
            >
              {confirmingDelete ? 'Delete — its cards stay' : 'Delete'}
            </Button>
          ) : null}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="go" disabled={busy || !ready} onClick={() => save.mutate()}>
            {save.isPending ? 'Saving…' : agent ? 'Save' : 'Add agent'}
          </Button>
        </>
      }
    >
      <ModalBody>
        <ErrorNotice error={save.error ?? remove.error} />

        <Field label="Name" required>
          <input
            value={form.name}
            maxLength={80}
            placeholder="Reviewer"
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
        </Field>

        <Field
          label="Prompt"
          required
          hint="How it works, on every card it is given. The card itself says what to do."
        >
          <textarea
            className={styles.promptBox}
            value={form.prompt}
            rows={9}
            maxLength={20_000}
            placeholder="Review the change on this card. Look for bugs and missing tests, and leave one comment with what you found, worst first. Do not change any code."
            onChange={(event) => setForm({ ...form, prompt: event.target.value })}
          />
        </Field>

        <fieldset className={styles.actions}>
          <legend>Available actions</legend>
          <p>
            It can always read the board and ask you a question. Anything left unticked is refused
            when it runs.
          </p>
          <div className={styles.actionGrid}>
            {AGENT_ACTIONS.map((action) => (
              <label key={action.value} className={styles.action}>
                <input
                  type="checkbox"
                  checked={form.actions.includes(action.value)}
                  onChange={() =>
                    setForm({ ...form, actions: toggled(form.actions, action.value) })
                  }
                />
                <span>
                  <b>{action.label}</b>
                  <small>{action.means}</small>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      </ModalBody>
    </Modal>
  )
}
