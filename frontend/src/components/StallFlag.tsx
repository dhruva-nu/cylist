import type { Task } from '../api/client'
import { daysStalled } from './stall'
import styles from './StallFlag.module.css'
import { STATUS_LABELS } from './taskLabels'
import { StatusIcon } from './ui'

/**
 * "Blocked 3d": that a card has stopped, and for how long.
 *
 * `long` spells the days out, for the dialog, which has the room.
 */
export function StallFlag({ task, long = false }: { task: Task; long?: boolean }) {
  const days = task.status_since ? daysStalled(task.status_since) : null
  const spelled =
    days === null ? '' : days === 0 ? 'today' : `${days} ${days === 1 ? 'day' : 'days'}`
  const label = STATUS_LABELS[task.status]

  return (
    <span className={`${styles.flag} ${styles[`flag_${task.status}`]}`}>
      <StatusIcon status={task.status} size={13} />
      <span aria-hidden="true">
        {label} {long || !days ? spelled : `${days}d`}
      </span>
      <span className="visually-hidden">
        {label} {days ? `for ${spelled}` : spelled}
      </span>
    </span>
  )
}
