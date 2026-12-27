/** The agents a project's team shares, and putting one on a card. */

import { jsonBody, request } from './http'
import { fetchAllPages } from './paging'

/** What an agent may do beyond reading. None of them is read only. */
export type AgentAbility = 'edit_files' | 'run_commands' | 'move_cards'

/** A role written down once, for whichever harness plays it. */
export interface TeamAgent {
  id: string
  project_id: string
  name: string
  /** Markdown: who it is and how it works. */
  instructions: string
  /** What it has to end with. */
  handover: string | null
  abilities: AgentAbility[]
  skill_ids: string[]
  /** The harness that has to play it, or null for any. */
  harness: string | null
  model: string | null
  created_at: string
  updated_at: string
}

export type TeamAgentInput = Omit<TeamAgent, 'id' | 'project_id' | 'created_at' | 'updated_at'>

export type AgentRunState = 'queued' | 'running' | 'done' | 'failed' | 'cancelled'

/** One agent put on one card, and what came of it. */
export interface AgentRun {
  id: string
  task_id: string
  task_reference: string
  agent_id: string | null
  agent_name: string
  state: AgentRunState
  requested_by: string | null
  requested_by_name: string | null
  harness: string | null
  handover: string | null
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export const teamAgentsApi = {
  listTeamAgents: (projectKey: string, signal?: AbortSignal) =>
    fetchAllPages<TeamAgent>(`/projects/${projectKey}/agents`, signal),
  createTeamAgent: (projectKey: string, input: TeamAgentInput) =>
    request<TeamAgent>(`/projects/${projectKey}/agents`, {
      method: 'POST',
      body: jsonBody(input),
    }),
  updateTeamAgent: (id: string, input: Partial<TeamAgentInput>) =>
    request<TeamAgent>(`/agents/${id}`, { method: 'PATCH', body: jsonBody(input) }),
  deleteTeamAgent: (id: string) => request<{ ok: boolean }>(`/agents/${id}`, { method: 'DELETE' }),
  listAgentRuns: (taskRef: string, signal?: AbortSignal) =>
    fetchAllPages<AgentRun>(`/tasks/${taskRef}/agent-runs`, signal),
  queueAgentRun: (taskRef: string, agentId: string) =>
    request<AgentRun>(`/tasks/${taskRef}/agent-runs`, {
      method: 'POST',
      body: jsonBody({ agent_id: agentId }),
    }),
  cancelAgentRun: (id: string) => request<AgentRun>(`/agent-runs/${id}/cancel`, { method: 'POST' }),
}
