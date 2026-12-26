/** The agents a project has defined: a prompt, what each may do, and its cards. */

import { jsonBody, request } from './http'
import { fetchAllPages } from './paging'
import type { Task } from './tasks'

/** What an agent may be allowed to do. The server fixes the list. */
export type AgentAction =
  | 'read_files'
  | 'edit_files'
  | 'run_commands'
  | 'browse_web'
  | 'comment'
  | 'update_cards'
  | 'create_cards'
  | 'write_docs'
  | 'use_other_tools'

/** The agent a card is given to, as the card itself carries it. */
export interface CardAgent {
  id: string
  name: string
  /** The standing instructions it works every one of its cards under. */
  prompt: string
  actions: AgentAction[]
}

/**
 * An agent defined on a project. A way of working a card rather than a running
 * process — who is on a card right now is its `agent_sessions`.
 */
export interface ProjectAgent extends CardAgent {
  project_id: string
  /** Its cards and sub-tasks that are neither finished nor cancelled. */
  open_task_count: number
  created_at: string
}

export interface ProjectAgentInput {
  name: string
  prompt: string
  actions: AgentAction[]
}

export const projectAgentsApi = {
  listAgents: (projectKey: string, signal?: AbortSignal) =>
    fetchAllPages<ProjectAgent>(`/projects/${projectKey}/agents`, signal),
  createAgent: (projectKey: string, input: ProjectAgentInput) =>
    request<ProjectAgent>(`/projects/${projectKey}/agents`, {
      method: 'POST',
      body: jsonBody(input),
    }),
  updateAgent: (id: string, input: Partial<ProjectAgentInput>) =>
    request<ProjectAgent>(`/agents/${id}`, { method: 'PATCH', body: jsonBody(input) }),
  /** Its cards stay on the board, given to no agent. */
  deleteAgent: (id: string) => request<{ ok: boolean }>(`/agents/${id}`, { method: 'DELETE' }),
  /** Its open cards and sub-tasks, oldest first. */
  listAgentTasks: (id: string, signal?: AbortSignal) =>
    fetchAllPages<Task>(`/agents/${id}/tasks`, signal),
}
