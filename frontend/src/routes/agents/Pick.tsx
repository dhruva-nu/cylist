/** A heading and the choices under it, each a line to press. */

import type { ReactNode } from 'react'
import styles from './LineupDialog.module.css'

export function PickGroup({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className={styles.group} role="group" aria-label={title}>
      {title ? <div className={styles.groupTitle}>{title}</div> : null}
      {children}
    </div>
  )
}

export function Pick({
  on,
  sub,
  onClick,
  children,
}: {
  on: boolean
  sub?: string
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button type="button" className={styles.pick} aria-pressed={on} onClick={onClick}>
      <span>
        {children}
        {sub ? <span className={styles.sub}>{sub}</span> : null}
      </span>
      {on ? (
        <svg
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M3 8.5l3.2 3L13 4.5" />
        </svg>
      ) : null}
    </button>
  )
}
