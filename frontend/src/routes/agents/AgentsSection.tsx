import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import styles from './Agents.module.css'

/** A heading over one part of the page, with its count and its action. */
export function Section({
  title,
  blurb,
  count,
  actions,
  children,
}: {
  title: string
  blurb: ReactNode
  count?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <section className={styles.section}>
      <div className={styles.sectionHead}>
        <div className={styles.sectionText}>
          <h2>
            {title}
            {count !== undefined ? <span className={styles.count}>{count}</span> : null}
          </h2>
          <p>{blurb}</p>
        </div>
        {actions ? <div className={styles.sectionActions}>{actions}</div> : null}
      </div>
      {children}
    </section>
  )
}

/** Why a workflow or a trigger cannot be added yet, and the way to what is missing. */
export function AgentsFirst({ projectKey }: { projectKey: string }) {
  return (
    <>
      Workflows and triggers are made of{' '}
      <Link
        to="/p/$projectKey/agents"
        params={{ projectKey }}
        search={{ show: 'agents' }}
        className={styles.docsLink}
      >
        team agents
      </Link>
      . Add one first.
    </>
  )
}
