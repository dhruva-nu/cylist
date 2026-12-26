import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type ProjectAgent, type Task } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { useBoard, useTasks } from '../../api/queries'
import { Field, Modal, ModalBody } from '../../components/Modal'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { cardMatches } from '../goals/cardMatch'
import styles from './DefinedAgents.module.css'
import { canTake } from './agentActions'

/**
 * Gives cards already on the board to an agent, one press each.
 *
 * Another agent's cards are offered too, with whose they are said on the row,
 * because handing a card from the coder to the reviewer is the ordinary case.
 */
export function AssignCardsDialog({
  projectKey,
  agent,
  announce,
  onClose,
}: {
  projectKey: string
  agent: ProjectAgent
  announce: (message: string) => void
  onClose: () => void
}) {
  const [searchText, setSearchText] = useState('')
  const tasks = useTasks(projectKey)
  const board = useBoard(projectKey)

  // No `invalidates`: a card changed, so everything that draws cards is read again.
  const assign = useMutation({
    meta: handlesOwnErrors,
    mutationFn: (task: Task) => api.updateTask(task.reference, { agent_id: agent.id }),
    onSuccess: (task) => announce(`${task.reference} given to ${agent.name}.`),
  })

  const word = searchText.trim().toLowerCase()
  const columnNames = new Map(board.data?.columns.map((column) => [column.id, column.name]))
  const offered = (tasks.data?.tasks ?? []).filter(
    (task) => canTake(task, agent.id) && cardMatches(task, word),
  )

  return (
    <Modal
      title={`Assign cards to ${agent.name}`}
      onClose={onClose}
      footer={<Button onClick={onClose}>Done</Button>}
    >
      <ModalBody>
        <ErrorNotice error={assign.error ?? tasks.error} />
        <Field
          label="Find a card"
          hint="Open cards near the top of each column. For any other, choose the agent when editing the card."
        >
          <input
            value={searchText}
            placeholder={`${projectKey}-41, or part of a title`}
            onChange={(event) => setSearchText(event.target.value)}
          />
        </Field>

        {tasks.isPending ? <EmptyState>Loading the board…</EmptyState> : null}
        {tasks.data && offered.length === 0 ? (
          <EmptyState>
            {word ? 'No open card matches that.' : 'There is no open card left to assign.'}
          </EmptyState>
        ) : null}

        <ul className={styles.offered}>
          {offered.map((task) => (
            <li key={task.id}>
              <button
                type="button"
                className={styles.offer}
                disabled={assign.isPending}
                onClick={() => assign.mutate(task)}
              >
                <span className={styles.cardRef}>{task.reference}</span>
                <span className={styles.cardTitle}>{task.title}</span>
                <span className={styles.aside}>
                  {task.agent_name
                    ? `with ${task.agent_name}`
                    : task.column_id
                      ? columnNames.get(task.column_id)
                      : null}
                </span>
                <span aria-hidden="true">+</span>
              </button>
            </li>
          ))}
        </ul>
      </ModalBody>
    </Modal>
  )
}
