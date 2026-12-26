/**
 * What the voice shell needs of a voice session, and nothing about how one is
 * carried.
 *
 * The shell (the mic, the glow, the bubble, the outline) is drawn from this
 * interface alone, so it can be built and tested without audio, a network or
 * the package that provides both. The transport implements it; the tests and
 * the development page implement it too, in `testing/fakeSession.ts`.
 *
 * There is deliberately no field for what the voice *said*. Its reply is only
 * ever heard, and a shell that is never given the words cannot caption them.
 */

import type { VoiceCommand } from './commands'

/**
 * - `idle` — no session. The microphone is off.
 * - `connecting` — asked for, but the microphone is not live yet.
 * - `listening` — live, and nobody is speaking.
 * - `hearing` — live, and the person is speaking.
 * - `thinking` — the person has finished and an answer is on its way.
 * - `speaking` — the answer is being said.
 */
export type VoicePhase = 'idle' | 'connecting' | 'listening' | 'hearing' | 'thinking' | 'speaking'

/** Why a session is over, or never began, when nobody asked it to end. */
export type VoiceFailure =
  | { reason: 'microphone' }
  | { reason: 'unavailable' }
  | { reason: 'connection-lost' }
  | { reason: 'time-limit' }
  | { reason: 'silence' }
  | { reason: 'moved' }
  /** Refused because this meeting is still being listened to. */
  | { reason: 'meeting-live'; title: string }

export interface VoiceSnapshot {
  phase: VoicePhase
  /** The person's own last words, once they are known. Empty until then. */
  heard: string
  /** Set only while `phase` is `idle`, and cleared by the next `start`. */
  failure: VoiceFailure | null
}

/** What the page tells the brain. */
export type PageMessage =
  | {
      type: 'context'
      path: string
      project_key: string | null
      /** The card whose dialog is in front, which is what "this" means. */
      card_ref: string | null
      /** Whether a form is open that going elsewhere would lose. */
      form_open: boolean
    }
  | { type: 'proposal_decided'; proposal_id: string }

/**
 * Said once a change has been decided with its button. The brain can only speak
 * when it is spoken to, and it knows these words: they are never taken for a
 * yes, only for a reason to look up how the change ended and say so.
 */
export const PRESSED = 'I pressed the button.'

export type Unsubscribe = () => void

export interface VoiceSession {
  /**
   * Begin. Returns at once and never throws: what comes of it arrives in the
   * snapshot, as a phase or as a failure, so there is one place to look. The
   * snapshot says `connecting` before this returns.
   */
  start(): void
  /** End, and release the microphone. The snapshot says `idle` before this returns. */
  stop(): void
  /** The same object until something changes, so it can back `useSyncExternalStore`. */
  snapshot(): VoiceSnapshot
  subscribe(listener: () => void): Unsubscribe
  /** How loud the person is this instant, 0 to 1. Polled every frame, never pushed. */
  inputLevel(): number
  /** How loud the voice is this instant, 0 to 1. */
  outputLevel(): number
  /**
   * Commands from the brain, already through `parseCommand`. One that belongs
   * to an earlier run is never delivered, neither after `stop` nor after the
   * next `start`: the shell could not tell it from a command of this one.
   */
  onCommand(listener: (command: VoiceCommand) => void): Unsubscribe
  send(message: PageMessage): void
  /**
   * Say something in the person's place. Unlike `send`, it takes the floor as
   * speaking does: it cuts off what is being said, and is answered aloud.
   */
  say(words: string): void
}

/** How loud whoever has the floor is: the voice while it speaks, the person otherwise. */
export function levelOf(session: VoiceSession, phase: VoicePhase): number {
  return phase === 'speaking' ? session.outputLevel() : session.inputLevel()
}

/** Whether the microphone is live, which is exactly when the edge may be lit. */
export function isLive(phase: VoicePhase): boolean {
  return phase !== 'idle' && phase !== 'connecting'
}
