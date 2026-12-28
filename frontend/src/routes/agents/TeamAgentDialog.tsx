/** Writes down an agent the team can put on a card, or changes one. */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type AgentAbility, type TeamAgent, type TeamAgentInput } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { DialogActions, Field, FieldPair, Modal, ModalBody } from '../../components/Modal'
import { ErrorNotice } from '../../components/ui'
import { ABILITIES } from './abilities'
import styles from './TeamAgents.module.css'

const BLANK: TeamAgentInput = {
  name: '',
  instructions: '',
  handover: null,
  abilities: [],
  skill_ids: [],
  harness: null,
  model: null,
}

export function TeamAgentDialog({
  projectKey,
  agent,
  announce,
  onClose,
}: {
  projectKey: string
  /** The agent being changed, or null to add one. */
  agent: TeamAgent | null
  announce: (message: string) => void
  onClose: () => void
}) {
  const [form, setForm] = useState<TeamAgentInput>(() => (agent ? inputOf(agent) : BLANK))
  const skills = useQuery({
    queryKey: queryKeys.skills(projectKey),
    queryFn: ({ signal }) => api.listSkills(projectKey, signal),
  })

  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: () => {
      const known = new Set(skills.data?.map((skill) => skill.id))
      const input = {
        ...form,
        handover: form.handover?.trim() || null,
        model: form.model?.trim() || null,
        // One deleted since it was picked would be refused, and has no box here to untick.
        skill_ids: skills.data ? form.skill_ids.filter((id) => known.has(id)) : form.skill_ids,
      }
      return agent ? api.updateTeamAgent(agent.id, input) : api.createTeamAgent(projectKey, input)
    },
    onSuccess: (saved) => {
      announce(agent ? `${saved.name} saved.` : `${saved.name} added.`)
      onClose()
    },
  })

  function toggleAbility(ability: AgentAbility) {
    setForm({ ...form, abilities: toggled(form.abilities, ability) })
  }

  return (
    <Modal
      title={agent ? `Edit ${agent.name}` : 'New agent'}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel={agent ? 'Save' : 'Add agent'}
          pendingLabel="Saving…"
          pending={save.isPending}
          disabled={!form.name.trim() || !form.instructions.trim()}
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
            placeholder="UX"
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
        </Field>
        <Field
          label="Instructions"
          required
          hint="Who it is and how it works, in markdown. The card is added when it runs."
        >
          <textarea
            aria-label="Instructions"
            rows={8}
            value={form.instructions}
            onChange={(event) => setForm({ ...form, instructions: event.target.value })}
          />
        </Field>
        <Field label="Can" hint="With none of these it can only read.">
          <div className={styles.toggles}>
            {ABILITIES.map((ability) => (
              <label key={ability.value} className={styles.toggle} title={ability.note}>
                <input
                  type="checkbox"
                  checked={form.abilities.includes(ability.value)}
                  onChange={() => toggleAbility(ability.value)}
                />
                {ability.label}
              </label>
            ))}
          </div>
        </Field>
        <details className={styles.more}>
          <summary>More: handover, skills, harness and model</summary>
          <div>
            <Field
              label="Hands over"
              hint="What it has to end with. The next agent on the card gets it."
            >
              <input
                aria-label="Hands over"
                value={form.handover ?? ''}
                placeholder="The pull request's link"
                onChange={(event) => setForm({ ...form, handover: event.target.value })}
              />
            </Field>
            {skills.data?.length ? (
              <Field label="Skills">
                <div className={styles.choices}>
                  {skills.data.map((skill) => (
                    <label key={skill.id} className={styles.choice}>
                      <input
                        type="checkbox"
                        checked={form.skill_ids.includes(skill.id)}
                        onChange={() =>
                          setForm({ ...form, skill_ids: toggled(form.skill_ids, skill.id) })
                        }
                      />
                      <span>{skill.name}</span>
                    </label>
                  ))}
                </div>
              </Field>
            ) : null}
            <FieldPair>
              <Field label="Harness">
                <select
                  aria-label="Harness"
                  value={form.harness ?? ''}
                  onChange={(event) => setForm({ ...form, harness: event.target.value || null })}
                >
                  <option value="">Any</option>
                  <option value="claude">Claude</option>
                  <option value="codex">Codex</option>
                  {form.harness && !['claude', 'codex'].includes(form.harness) ? (
                    <option value={form.harness}>{form.harness}</option>
                  ) : null}
                </select>
              </Field>
              <Field label="Model">
                <input
                  aria-label="Model"
                  value={form.model ?? ''}
                  maxLength={100}
                  placeholder="The harness's default"
                  onChange={(event) => setForm({ ...form, model: event.target.value })}
                />
              </Field>
            </FieldPair>
          </div>
        </details>
      </ModalBody>
    </Modal>
  )
}

function inputOf(agent: TeamAgent): TeamAgentInput {
  const { name, instructions, handover, abilities, skill_ids, harness, model } = agent
  return { name, instructions, handover, abilities, skill_ids, harness, model }
}

function toggled<T>(chosen: readonly T[], value: T): T[] {
  return chosen.includes(value) ? chosen.filter((each) => each !== value) : [...chosen, value]
}
