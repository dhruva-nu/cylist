/** Why agents could not be started, with the way to the Server tab where that is what fixes it. */

import type { ReactNode } from 'react'
import { Link } from '@tanstack/react-router'
import { ApiError, errorMessage } from '../api/client'
import { partSearch, type AgentPart } from './agentParts'
import { ErrorBanner } from './ui'
import styles from './ServerRefusal.module.css'

/** The refusals the Server tab answers: no key that fits, and the server turned off. */
const FIXED_THERE = ['agent_key_missing', 'server_runs_off']

export function ServerRefusal({ projectKey, error }: { projectKey: string; error: unknown }) {
  if (error === null || error === undefined) return null
  const fixable = error instanceof ApiError && FIXED_THERE.includes(error.reason ?? '')
  return (
    <ErrorBanner>
      {errorMessage(error)}
      {fixable ? (
        <>
          {' '}
          <AgentsLink projectKey={projectKey} part="server">
            Open the Server tab
          </AgentsLink>
        </>
      ) : null}
    </ErrorBanner>
  )
}

/** A link to one part of the Agents page, in the middle of a sentence. */
export function AgentsLink({
  projectKey,
  part,
  children,
}: {
  projectKey: string
  part: AgentPart
  children: ReactNode
}) {
  return (
    <Link
      to="/p/$projectKey/agents"
      params={{ projectKey }}
      search={partSearch(part)}
      className={styles.link}
    >
      {children}
    </Link>
  )
}
