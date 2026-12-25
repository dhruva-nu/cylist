/**
 * What is holding a card up, at the head of its detail view: why, since when
 * and who it is waiting on, with the two things there are to do about it.
 *
 * Both go through the same status change the form makes, so both are written
 * to the card's timeline. Rewriting the reason sends the status the card is
 * already in; the server keeps the day it stopped.
 */

import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type Person, type TaskDetail, type TaskStatus } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { usePermissions } from '../../routes/usePermissions'
import { StallFlag } from '../StallFlag'
import { Avatar, Button, ErrorNotice } from '../ui'
import { StallFields } from './StatusFields'
import styles from './StallPanel.module.css'
import { useRefreshTask } from './useRefreshTask'

export function StallPanel({
  projectKey,
  task,
  members,
  announce,
  onDone,
}: {
  projectKey: string
  task: TaskDetail
  members: Person[]
  announce: (message: string) => void
  onDone: () => Promise<void>
}) {
  const may = usePermissions(projectKey)
  const refreshTask = useRefreshTask(onDone)
  const [editing, setEditing] = useState(false)
  const [reason, setReason] = useState('')
  const [tagged, setTagged] = useState<string[]>([])
  const blocked = task.status === 'blocked'

  const change = useMutation({
    meta: handlesOwnErrors,
    mutationFn: (to: TaskStatus) =>
      api.setTaskStatus(task.id, {
        status: to,
        ...(to === 'active' ? {} : { reason: reason.trim(), waiting_on: tagged }),
      }),
    onSuccess: async (_, to) => {
      setEditing(false)
      announce(to === 'active' ? `${task.reference} is active again.` : 'Reason updated.')
      await refreshTask(task.id)
    },
  })

  function startEditing() {
    // From the card as it is now, not as it was when the dialog opened.
    setReason(task.status_reason ?? '')
    setTagged(task.waiting_on.map((person) => person.id))
    change.reset()
    setEditing(true)
  }

  function toggleTag(personId: string) {
    setTagged((current) =>
      current.includes(personId) ? current.filter((id) => id !== personId) : [...current, personId],
    )
  }

  return (
    <section
      className={`${styles.panel} ${blocked ? styles.panel_blocked : ''}`}
      aria-label={blocked ? 'What is blocking this' : 'Why this is on hold'}
    >
      <div className={styles.head}>
        <StallFlag task={task} long />
        {task.status_since ? (
          <span className={styles.since}>since {formatDay(task.status_since)}</span>
        ) : null}
      </div>

      <ErrorNotice error={change.error} />

      {editing ? (
        <StallFields
          status={task.status}
          reason={reason}
          onReason={setReason}
          tagged={tagged}
          onToggleTag={toggleTag}
          members={members}
          question={blocked ? 'What is blocking this?' : 'Why is this on hold?'}
        />
      ) : task.status_reason ? (
        <p className={styles.reason}>{task.status_reason}</p>
      ) : null}

      <div className={styles.foot}>
        {!editing && task.waiting_on.length ? (
          <span className={styles.who}>
            {task.waiting_on.map((person) => (
              <Avatar key={person.id} name={person.name} colour={person.colour} />
            ))}
            <span>
              Waiting on <b>{task.waiting_on.map((person) => person.name).join(', ')}</b>
            </span>
          </span>
        ) : null}
        {may('tasks') ? (
          <span className={styles.actions}>
            {editing ? (
              <>
                <Button onClick={() => setEditing(false)}>Cancel</Button>
                <Button
                  variant="go"
                  disabled={!reason.trim() || change.isPending}
                  onClick={() => change.mutate(task.status)}
                >
                  {change.isPending ? 'Saving…' : 'Save reason'}
                </Button>
              </>
            ) : (
              <>
                <Button onClick={startEditing}>Edit reason</Button>
                <Button
                  variant="go"
                  disabled={change.isPending}
                  onClick={() => change.mutate('active')}
                >
                  {blocked ? 'Unblock' : 'Resume'}
                </Button>
              </>
            )}
          </span>
        ) : null}
      </div>
    </section>
  )
}

function formatDay(at: string): string {
  return new Date(at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}
