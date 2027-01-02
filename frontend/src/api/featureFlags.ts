/**
 * Feature flags: the `/featureflag` page's own calls, and the one read the rest
 * of the app makes (CYLIST-219).
 *
 * Everything under `/featureflag/` is opened by that page's password and its
 * own cookie, not by a Cylist session.
 */

import { jsonBody, request } from './http'
import { fetchAllPages, fetchPage } from './paging'

export interface FlagTarget {
  id: string
  person_id: string | null
  project_id: string | null
  /** The person's or the project's name. */
  name: string
}

export interface FeatureFlag {
  id: string
  key: string
  description: string
  /** The off switch: off is off for everyone, and the targets are kept. */
  enabled: boolean
  /** How many it is on for. Who they are is read a page at a time. */
  people_count: number
  project_count: number
}

/** A person or a project a flag can be turned on for, as one flag sees them. */
export interface FlagSubject {
  id: string
  name: string
  /** The target that turns the flag on for them; null where it is not. */
  target_id: string | null
}

export type FlagSubjectKind = 'people' | 'projects'

/** What a search for one shows. There can be thousands; past this, type more. */
const FOUND_AT_ONCE = 20

export interface EnabledFeatures {
  keys: string[]
}

export const featureFlagsApi = {
  /** The flags on for this session, and for `projectKey` when working in one. */
  features: (projectKey?: string, signal?: AbortSignal) =>
    request<EnabledFeatures>(
      projectKey ? `/features?project=${encodeURIComponent(projectKey)}` : '/features',
      { signal },
    ),

  flagSignIn: (password: string) =>
    request<{ ok: boolean }>('/featureflag/session', {
      method: 'POST',
      body: jsonBody({ password }),
    }),
  flagSignOut: () => request<{ ok: boolean }>('/featureflag/session', { method: 'DELETE' }),

  listFlags: (signal?: AbortSignal) => fetchAllPages<FeatureFlag>('/featureflag/flags', signal),
  listFlagTargets: (flagId: string, after: string | null, signal?: AbortSignal) =>
    fetchPage<FlagTarget>(`/featureflag/flags/${flagId}/targets`, after, 50, signal),
  searchFlagSubjects: (flagId: string, kind: FlagSubjectKind, q: string, signal?: AbortSignal) =>
    fetchPage<FlagSubject>(
      `/featureflag/flags/${flagId}/${kind}?q=${encodeURIComponent(q)}`,
      null,
      FOUND_AT_ONCE,
      signal,
    ),

  createFlag: (key: string, description: string) =>
    request<FeatureFlag>('/featureflag/flags', {
      method: 'POST',
      body: jsonBody({ key, description }),
    }),
  setFlagEnabled: (flagId: string, enabled: boolean) =>
    request<FeatureFlag>(`/featureflag/flags/${flagId}`, {
      method: 'PATCH',
      body: jsonBody({ enabled }),
    }),
  deleteFlag: (flagId: string) =>
    request<{ ok: boolean }>(`/featureflag/flags/${flagId}`, { method: 'DELETE' }),
  addFlagTarget: (flagId: string, subject: { person_id: string } | { project_id: string }) =>
    request<FeatureFlag>(`/featureflag/flags/${flagId}/targets`, {
      method: 'POST',
      body: jsonBody(subject),
    }),
  removeFlagTarget: (targetId: string) =>
    request<{ ok: boolean }>(`/featureflag/targets/${targetId}`, { method: 'DELETE' }),
}
