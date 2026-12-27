/** The Agents page's side list: its parts, and how much is in each. */

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { api } from '../../api/client'
import { queryKeys, useTasks } from '../../api/queries'
import styles from './AgentsNav.module.css'
import { AGENT_PARTS, partSearch, type AgentPart } from '../../components/agentParts'
import { hasAgentOn } from './SessionsSection'

export function AgentsNav({ projectKey, showing }: { projectKey: string; showing: AgentPart }) {
  const counts = useCounts(projectKey)

  return (
    <nav className={styles.nav} aria-label="Agents">
      <ul>
        {(Object.keys(AGENT_PARTS) as AgentPart[]).map((part) => (
          <li key={part}>
            <Link
              to="/p/$projectKey/agents"
              params={{ projectKey }}
              search={partSearch(part)}
              // Lit by what is showing, search and all: every part is the
              // same path, so by the path alone they would all be lit.
              activeOptions={{ exact: true }}
              className={part === showing ? styles.on : undefined}
            >
              {AGENT_PARTS[part]}
              {counts[part] ? <span className={styles.count}>{counts[part]}</span> : null}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}

/** Asked under the keys the parts themselves use, so opening one asks nothing again. */
function useCounts(projectKey: string): Partial<Record<AgentPart, number | undefined>> {
  const board = useTasks(projectKey)
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const workflows = useQuery({
    queryKey: queryKeys.agentWorkflows(projectKey),
    queryFn: ({ signal }) => api.listAgentWorkflows(projectKey, signal),
  })
  const triggers = useQuery({
    queryKey: queryKeys.agentTriggers(projectKey),
    queryFn: ({ signal }) => api.listAgentTriggers(projectKey, signal),
  })
  const skills = useQuery({
    queryKey: queryKeys.skills(projectKey),
    queryFn: ({ signal }) => api.listSkills(projectKey, signal),
  })
  return {
    sessions: board.data?.tasks.filter(hasAgentOn).length,
    agents: agents.data?.length,
    workflows: workflows.data?.length,
    triggers: triggers.data?.length,
    skills: skills.data?.length,
  }
}
