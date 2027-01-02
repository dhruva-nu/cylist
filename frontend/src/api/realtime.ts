/**
 * The board's live connection: a socket that only ever rings a doorbell.
 *
 * The server sends `{type: 'board.changed'}` when something on this project
 * committed, and the answer is to refetch over HTTP like any other time. The
 * message deliberately carries no board data — see the backend's
 * `app/realtime/hub.py` for why, but the short version is that a card is
 * assembled from six queries in one place, and a push that rebuilt one would
 * be a second place.
 *
 * Kept out of React for the reason `agentState.ts` is: reconnect timing and
 * URL building are rules, and rules are easier to get right — and to test —
 * as plain functions. `useBoardSocket` is the twenty lines that know about
 * hooks.
 *
 * WebSocket routes are not in the OpenAPI document, so nothing generates
 * these types. They mirror `app/realtime/routes.py` by hand; change them
 * together.
 */

import { BASE_PATH, withBase } from './basePath'

/**
 * One thing that changed: what kind, and which. No field and no value — a
 * `board.changed` is still only a doorbell, and what the thing is now comes
 * from reading it. An empty `entity_id` is a kind of thing with no row to name.
 */
export interface ChangedRef {
  entity_type: string
  entity_id: string
}

/**
 * What the server may send down a board socket.
 *
 * An agent's question or permission prompt opening or closing (CYLIST-85,
 * CYLIST-89) is a `board.changed` like any other change: the card's
 * `agent_session.prompt` is what to read. The `answer` frame that carries a
 * permission back to its agent travels on the agent's socket, never this one.
 *
 * `agent.feed` is the second doorbell (CYLIST-88): an agent on the named card
 * has read, edited, run or said something. Only a browser with that card open
 * has anything to refetch, which is why it is not folded into `board.changed`
 * — an agent writes a line every few seconds, and the board should not
 * rebuild every card for each.
 *
 * `meeting.changed` is the third, for the same reason: a line, a change or a
 * question has been added to the named meeting, which a room does every few
 * seconds and only that meeting's page and the list of meetings show.
 */
export type BoardEvent =
  | { type: 'ready' }
  | { type: 'board.changed'; at: string; changed: ChangedRef[] | null }
  | { type: 'agent.feed'; task_id: string; at: string }
  | { type: 'meeting.changed'; meeting_id: string; at: string }
  | { type: 'error'; code: string; message: string }

/**
 * Close codes the server uses, mirroring `app/realtime/auth.py`.
 *
 * Only `UNAUTHORIZED` changes what the client does: no amount of retrying
 * will find a credential, so it stops and says so. Everything else is worth
 * another attempt.
 */
export const CLOSE = {
  UNAUTHORIZED: 4401,
  FORBIDDEN: 4403,
  NOT_FOUND: 4404,
} as const

/**
 * Where a project's board socket lives, from wherever the page was served —
 * under its base path, since a dev slot's API is at `/dev_N/api/v1`.
 */
export function boardSocketUrl(
  projectKey: string,
  location: Pick<Location, 'protocol' | 'host'>,
  base: string = BASE_PATH,
): string {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const path = withBase(`/api/v1/projects/${encodeURIComponent(projectKey)}/board/ws`, base)
  return `${scheme}//${location.host}${path}`
}

const FIRST_DELAY = 500
const MAX_DELAY = 15_000
const JITTER = 0.2

/**
 * How long to wait before attempt `n`, counting from zero.
 *
 * Exponential to a fifteen-second ceiling, then jittered, so that a backend
 * coming back up is not met by every open tab at the same instant.
 */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const flat = Math.min(FIRST_DELAY * 2 ** Math.max(0, attempt), MAX_DELAY)
  const spread = flat * JITTER
  return Math.round(flat - spread + random() * spread * 2)
}

/** Whether a close code means "stop trying" rather than "try again". */
export function isFinal(code: number): boolean {
  return code === CLOSE.UNAUTHORIZED
}

/** A message off the wire, or null if it is not one we understand. */
export function parseEvent(data: unknown): BoardEvent | null {
  if (typeof data !== 'string') return null
  let parsed: unknown
  try {
    parsed = JSON.parse(data)
  } catch {
    return null
  }
  if (typeof parsed !== 'object' || parsed === null) return null
  const type = (parsed as { type?: unknown }).type
  if (type === 'ready') return { type: 'ready' }
  if (type === 'board.changed') {
    const { at, changed } = parsed as { at?: unknown; changed?: unknown }
    return {
      type: 'board.changed',
      at: typeof at === 'string' ? at : '',
      changed: parseChanged(changed),
    }
  }
  if (type === 'agent.feed') {
    const { task_id: taskId, at } = parsed as { task_id?: unknown; at?: unknown }
    // A feed nudge that does not say which card is one nobody can act on.
    if (typeof taskId !== 'string' || !taskId) return null
    return { type: 'agent.feed', task_id: taskId, at: typeof at === 'string' ? at : '' }
  }
  if (type === 'meeting.changed') {
    const { meeting_id: meetingId, at } = parsed as { meeting_id?: unknown; at?: unknown }
    if (typeof meetingId !== 'string' || !meetingId) return null
    return {
      type: 'meeting.changed',
      meeting_id: meetingId,
      at: typeof at === 'string' ? at : '',
    }
  }
  if (type === 'error') {
    const { code, message } = parsed as { code?: unknown; message?: unknown }
    return {
      type: 'error',
      code: typeof code === 'string' ? code : 'unknown',
      message: typeof message === 'string' ? message : '',
    }
  }
  return null
}

/**
 * The `changed` hint off the wire. Anything but a list of well-formed
 * references is "anything": a hint a client cannot trust is no hint, and a
 * server that sends none (an older one) is read the same way.
 */
function parseChanged(raw: unknown): ChangedRef[] | null {
  if (!Array.isArray(raw)) return null
  const refs: ChangedRef[] = []
  for (const item of raw) {
    if (typeof item !== 'object' || item === null) return null
    const { entity_type: type, entity_id: id } = item as {
      entity_type?: unknown
      entity_id?: unknown
    }
    if (typeof type !== 'string' || !type) return null
    refs.push({ entity_type: type, entity_id: typeof id === 'string' ? id : '' })
  }
  return refs
}
