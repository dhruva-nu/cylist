/**
 * What the voice shell is plugged into: something that carries a session, and
 * something that confirms a change.
 *
 * Both stand in for work that lands separately. Until then a press of the mic
 * says that voice is not available, which is the truth.
 */

import type { ProposalOutcome } from './commands'
import type { Unsubscribe, VoiceSession, VoiceSnapshot } from './session'

/**
 * The two answers a button can give a waiting change.
 *
 * Both resolve with how the change *ended*, which need not be what was asked:
 * a yes said aloud can have been taken a moment before Cancel was pressed.
 * That is also how the shell learns what became of a change when the line
 * drops. They reject only when the server refused or could not be reached.
 */
export interface ProposalActions {
  confirm(proposalId: string): Promise<ProposalOutcome>
  cancel(proposalId: string): Promise<ProposalOutcome>
}

/** What to connect a session with: the voice client's business, and nobody else's. */
export type VoiceConnection = Record<string, unknown>

/** What a meeting's session is made with. */
export interface MeetingSessionOptions {
  /**
   * Ask the server for a session, once the microphone is live and not before:
   * asking is what creates the meeting. If it rejects, the session releases the
   * microphone and ends as `unavailable`, and the reason is this caller's to
   * tell. The page may have called `stop` by the time it answers.
   */
  open(): Promise<VoiceConnection>
  /**
   * Nothing is ever played. Whatever sound arrives must not be attached to
   * anything: the voice service has lines of its own that it says when an
   * answer is slow, and a room full of people is no place to find out.
   */
  silent: true
}

export interface VoiceServices {
  createSession(): VoiceSession
  /** One session for one stretch of listening. Resuming a meeting makes another. */
  createMeetingSession(options: MeetingSessionOptions): VoiceSession
  proposals: ProposalActions
}

/** A session that cannot be started, and says so. */
export function unavailableSession(): VoiceSession {
  const listeners = new Set<() => void>()
  let snapshot: VoiceSnapshot = { phase: 'idle', heard: '', failure: null }
  return {
    start() {
      snapshot = { phase: 'idle', heard: '', failure: { reason: 'unavailable' } }
      listeners.forEach((listener) => listener())
    },
    stop() {},
    snapshot: () => snapshot,
    subscribe(listener): Unsubscribe {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    inputLevel: () => 0,
    outputLevel: () => 0,
    onCommand: () => () => undefined,
    send() {},
  }
}

let services: VoiceServices = {
  createSession: unavailableSession,
  createMeetingSession: unavailableSession,
  proposals: {
    confirm: () => Promise.reject(new Error('Voice isn’t available right now.')),
    cancel: () => Promise.resolve('cancelled'),
  },
}

/** Read by the provider when it mounts, so it is settled before the app starts. */
export function voiceServices(): VoiceServices {
  return services
}

/** Plug in others. Before the app mounts, or they are not seen. */
export function connectVoiceServices(others: VoiceServices): void {
  services = others
}
