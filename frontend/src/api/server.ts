/** Running team agents on the server: a project's repository, and the keys they run on. */

import { jsonBody, request } from './http'
import { fetchAllPages } from './paging'
import type { AgentRun } from './teamAgents'

/** Where a project's agents run on the server. Its token is never sent here. */
export interface ProjectServer {
  /** Whether this Cylist can run agents on its server at all. */
  available: boolean
  enabled: boolean
  harnesses: string[]
  repo_url: string | null
  base_branch: string | null
  /** The saved token's last characters. */
  token_hint: string | null
  updated_at: string | null
}

export interface ProjectServerInput {
  enabled: boolean
  repo_url: string
  base_branch: string
  /** Left out, the saved one is kept, unless the repository changed. */
  repo_token?: string
}

/** A key as it can be shown: which harness it is for, and how it ends. */
export interface AgentCredential {
  harness: string
  secret_hint: string
  created_at: string
  updated_at: string
}

/** Whose key: the reader's own, or the one a project shares. */
export type KeyOwner = { mine: true } | { projectKey: string }

const keysPath = (owner: KeyOwner) =>
  'mine' in owner ? '/me/agent-credentials' : `/projects/${owner.projectKey}/agent-credentials`

export const serverApi = {
  getProjectServer: (projectKey: string, signal?: AbortSignal) =>
    request<ProjectServer>(`/projects/${projectKey}/server`, { signal }),
  saveProjectServer: (projectKey: string, input: ProjectServerInput) =>
    request<ProjectServer>(`/projects/${projectKey}/server`, {
      method: 'PUT',
      body: jsonBody(input),
    }),
  deleteProjectServer: (projectKey: string) =>
    request<{ ok: boolean }>(`/projects/${projectKey}/server`, { method: 'DELETE' }),
  /** Waiting for the server or on it. One that is over is on its card. */
  listServerRuns: (projectKey: string, signal?: AbortSignal) =>
    fetchAllPages<AgentRun>(`/projects/${projectKey}/server/runs`, signal),

  listAgentKeys: (owner: KeyOwner, signal?: AbortSignal) =>
    request<AgentCredential[]>(keysPath(owner), { signal }),
  saveAgentKey: (owner: KeyOwner, harness: string, apiKey: string) =>
    request<AgentCredential>(`${keysPath(owner)}/${harness}`, {
      method: 'PUT',
      body: jsonBody({ api_key: apiKey }),
    }),
  deleteAgentKey: (owner: KeyOwner, harness: string) =>
    request<{ ok: boolean }>(`${keysPath(owner)}/${harness}`, { method: 'DELETE' }),
}
