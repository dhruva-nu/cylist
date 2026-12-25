/** Whether this deployment has voice. */

import { request } from './http'

export interface VoiceStatus {
  /** False where the server has no voice keys, and nothing of voice is drawn. */
  enabled: boolean
}

export const voiceApi = {
  voiceStatus: (signal?: AbortSignal) => request<VoiceStatus>('/voice', { signal }),
}
