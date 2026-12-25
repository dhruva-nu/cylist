/** Whether this deployment has voice, and the sessions it is spoken in. */

import { jsonBody, request, type RequestOptions } from './http'
import type { components } from './schema'

export type VoiceStatus = components['schemas']['VoiceStatus']
export type VoiceSessionStarted = components['schemas']['VoiceSessionStarted']

export const voiceApi = {
  /** `enabled` is false where the server has no voice keys, and nothing of voice is drawn. */
  voiceStatus: (signal?: AbortSignal) => request<VoiceStatus>('/voice', { signal }),

  /** `tz` is whose day "today" is. The answer is what to connect with, and works once. */
  startVoice: (tz: string) =>
    request<VoiceSessionStarted>('/voice/sessions', { method: 'POST', body: jsonBody({ tz }) }),

  endVoice: (id: string, options: Pick<RequestOptions, 'keepalive'> = {}) =>
    request<unknown>(`/voice/sessions/${id}`, { method: 'DELETE', ...options }),
}
