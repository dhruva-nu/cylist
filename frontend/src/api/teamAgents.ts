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

/** Where an agent runs: on this Cylist's server, or on somebody's machine. */
export type RunPlace = 'server' | 'machine'

/** An agent in a plain row, where `approve` waits for a person before the next. */
export interface RowStep {
  agent_id: string
  approve: boolean
}

/** One step: an agent, a person looking, another workflow, or branches side by side. */
export type WorkflowStepInput =
  | { kind: 'agent'; agent_id: string; note: string | null }
  | { kind: 'human' }
  | { kind: 'workflow'; workflow_id: string }
  | { kind: 'parallel'; branches: WorkflowStepInput[][] }

export interface WorkflowStep {
  kind: 'agent' | 'human' | 'workflow' | 'parallel'
  agent_id: string | null
  workflow_id: string | null
  /** The agent's, or the workflow's. Null for the rest. */
  name: string | null
  note: string | null
  branches: WorkflowStep[][] | null
}

/** A step on a card. Workflows within its workflow are written out in place. */
export interface FlowStep {
  kind: WorkflowStep['kind']
  /** Its number, which its runs carry. Null, as `state` is, for a `parallel` step. */
  step: number | null
  state: 'ahead' | 'running' | 'waiting' | 'done' | 'failed' | 'stopped' | null
  agent_id: string | null
  name: string | null
  note: string | null
  branches: FlowStep[][] | null
}

/** An order of agents, by a name to pick it by. */
export interface AgentWorkflow {
  id: string
  project_id: string
  name: string
  steps: WorkflowStep[]
  created_at: string
  updated_at: string
}

export interface AgentWorkflowInput {
  name: string
  steps: (WorkflowStepInput | RowStep)[]
}

/** A rule that puts an agent, or a workflow, on a card arriving in a column. */
export interface AgentTrigger {
  id: string
  project_id: string
  name: string
  enabled: boolean
  to_column_id: string
  needs_pr: boolean
  template_id: string | null
  /** Exactly one of this and `workflow_id`. */
  agent_id: string | null
  workflow_id: string | null
  /** Whose runner, or whose key, what it starts uses: whoever saved it last. */
  run_as: string | null
  run_as_name: string | null
  place: RunPlace
  created_at: string
  updated_at: string
}

export type AgentTriggerInput = Pick<
  AgentTrigger,
  | 'name'
  | 'enabled'
  | 'to_column_id'
  | 'needs_pr'
  | 'template_id'
  | 'agent_id'
  | 'workflow_id'
  | 'place'
>

export type AgentFlowState = 'pending' | 'running' | 'waiting' | 'done' | 'failed' | 'cancelled'

/** One card on its way through a workflow. */
export interface AgentFlow {
  id: string
  task_id: string
  name: string
  steps: FlowStep[]
  state: AgentFlowState
  place: RunPlace
  requested_by: string | null
  triggered: boolean
  created_at: string
  updated_at: string
}

/** One agent put on one card, and what came of it. */
export interface AgentRun {
  id: string
  task_id: string
  task_reference: string
  agent_id: string | null
  agent_name: string
  state: AgentRunState
  place: RunPlace
  requested_by: string | null
  requested_by_name: string | null
  flow_id: string | null
  step: number | null
  note: string | null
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
  queueAgentRun: (taskRef: string, agentId: string, place: RunPlace) =>
    request<AgentRun>(`/tasks/${taskRef}/agent-runs`, {
      method: 'POST',
      body: jsonBody({ agent_id: agentId, place }),
    }),
  cancelAgentRun: (id: string) => request<AgentRun>(`/agent-runs/${id}/cancel`, { method: 'POST' }),

  listAgentWorkflows: (projectKey: string, signal?: AbortSignal) =>
    fetchAllPages<AgentWorkflow>(`/projects/${projectKey}/agent-workflows`, signal),
  createAgentWorkflow: (projectKey: string, input: AgentWorkflowInput) =>
    request<AgentWorkflow>(`/projects/${projectKey}/agent-workflows`, {
      method: 'POST',
      body: jsonBody(input),
    }),
  updateAgentWorkflow: (id: string, input: Partial<AgentWorkflowInput>) =>
    request<AgentWorkflow>(`/agent-workflows/${id}`, { method: 'PATCH', body: jsonBody(input) }),
  deleteAgentWorkflow: (id: string) =>
    request<{ ok: boolean }>(`/agent-workflows/${id}`, { method: 'DELETE' }),

  listAgentTriggers: (projectKey: string, signal?: AbortSignal) =>
    fetchAllPages<AgentTrigger>(`/projects/${projectKey}/agent-triggers`, signal),
  createAgentTrigger: (projectKey: string, input: AgentTriggerInput) =>
    request<AgentTrigger>(`/projects/${projectKey}/agent-triggers`, {
      method: 'POST',
      body: jsonBody(input),
    }),
  updateAgentTrigger: (id: string, input: Partial<AgentTriggerInput>) =>
    request<AgentTrigger>(`/agent-triggers/${id}`, { method: 'PATCH', body: jsonBody(input) }),
  deleteAgentTrigger: (id: string) =>
    request<{ ok: boolean }>(`/agent-triggers/${id}`, { method: 'DELETE' }),

  listAgentFlows: (taskRef: string, signal?: AbortSignal) =>
    fetchAllPages<AgentFlow>(`/tasks/${taskRef}/agent-flows`, signal),
  /** A saved workflow, or steps for this card alone. */
  startAgentFlow: (
    taskRef: string,
    input: ({ workflow_id: string } | { steps: RowStep[] }) & { place: RunPlace },
  ) =>
    request<AgentFlow>(`/tasks/${taskRef}/agent-flows`, { method: 'POST', body: jsonBody(input) }),
  /** Answer the check numbered `step`: go on, or have what came before it done
   * `again`. Without a step, what failed is. */
  resumeAgentFlow: (
    id: string,
    input: { step: number | null; again: boolean; note: string | null },
  ) => request<AgentFlow>(`/agent-flows/${id}/resume`, { method: 'POST', body: jsonBody(input) }),
  cancelAgentFlow: (id: string) =>
    request<AgentFlow>(`/agent-flows/${id}/cancel`, { method: 'POST' }),
}
