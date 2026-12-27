/** One agent, workflow or trigger on the Agents page, with its Edit and Delete. */

import { useState, type ReactNode } from 'react'
import { Button, cardStyles } from '../../components/ui'
import agentStyles from './Agents.module.css'
import styles from './TeamAgents.module.css'

export function Row({
  name,
  text,
  meta,
  editable,
  busy,
  actions,
  onEdit,
  onDelete,
}: {
  name: string
  text: ReactNode
  meta?: string
  editable: boolean
  busy: boolean
  /** Anything else to press, before Edit. */
  actions?: ReactNode
  onEdit: () => void
  onDelete: () => void
}) {
  const [confirming, setConfirming] = useState(false)

  return (
    <div className={`${cardStyles.card} ${agentStyles.skill}`}>
      <div className={agentStyles.skillText}>
        <span className={styles.name}>{name}</span>
        <span className={styles.excerpt}>{text}</span>
        {meta ? <span className={agentStyles.skillMeta}>{meta}</span> : null}
      </div>
      {editable && confirming ? (
        <div className={agentStyles.confirm}>
          <span>Delete it?</span>
          <Button small danger disabled={busy} onClick={onDelete}>
            Delete
          </Button>
          <Button small onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </div>
      ) : null}
      {editable && !confirming ? (
        <div className={agentStyles.confirm}>
          {actions}
          <Button small onClick={onEdit}>
            Edit
          </Button>
          <Button small onClick={() => setConfirming(true)}>
            Delete
          </Button>
        </div>
      ) : null}
    </div>
  )
}
