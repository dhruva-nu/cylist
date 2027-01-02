/** Voice over a real call, for the shell to be plugged into. */

import { ApiError } from '../../api/http'
import { voiceApi } from '../../api/voice'
import type { VoiceServices } from '../services'
import { RefusedError, liveSession, type Opened } from './liveSession'

export const liveServices: VoiceServices = {
  createSession: () => liveSession({ open: openBoardSession }),
  createMeetingSession: (options) =>
    liveSession({
      open: async () => ({ connection: await options.open() }),
      silent: options.silent,
    }),
  proposals: {
    confirm: async (id) => (await voiceApi.confirmChange(id)).outcome,
    // Sent on the way out of a page too, as the end of the session is.
    cancel: async (id) => (await voiceApi.cancelChange(id, { keepalive: true })).outcome,
  },
}

async function openBoardSession(): Promise<Opened> {
  const { id, connect } = await voiceApi
    .startVoice(Intl.DateTimeFormat().resolvedOptions().timeZone)
    .catch((error: unknown) => {
      throw refusal(error) ?? error
    })
  return { connection: connect, end: () => endBoardSession(id) }
}

/** Sent on the way out of a page too, so it has to be able to outlive it. */
function endBoardSession(id: string): void {
  // The line going tells the server the same thing, only later.
  voiceApi.endVoice(id, { keepalive: true }).catch(() => undefined)
}

/** What the server's refusal is to the person, where it is more than voice not working. */
function refusal(error: unknown): RefusedError | null {
  if (!(error instanceof ApiError) || error.reason !== 'meeting_live') return null
  const { title } = error.details
  return typeof title === 'string' ? new RefusedError({ reason: 'meeting-live', title }) : null
}
