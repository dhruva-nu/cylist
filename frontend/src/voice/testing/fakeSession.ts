/**
 * A voice session with nobody on the other end, for the tests and the
 * development page. It does what it is told, at once, and nothing by itself.
 */

import type { VoiceCommand } from '../commands'
import type { PageMessage, VoiceFailure, VoicePhase, VoiceSession, VoiceSnapshot } from '../session'

export interface FakeSession extends VoiceSession {
  /** Whether a microphone would be open. */
  readonly micOpen: boolean
  /** Everything the page has told the brain, oldest first. */
  readonly sent: readonly PageMessage[]
  input: number
  output: number
  /** The microphone is live. */
  connect(): void
  /** Move to another phase, and optionally say what was heard. */
  become(phase: Exclude<VoicePhase, 'idle'>, heard?: string): void
  /** End as if by itself. */
  fail(failure: VoiceFailure): void
  /** Have the brain ask something of the page. */
  command(command: VoiceCommand): void
}

export function fakeSession(): FakeSession {
  const listeners = new Set<() => void>()
  const commandListeners = new Set<(command: VoiceCommand) => void>()
  const sent: PageMessage[] = []
  let snapshot: VoiceSnapshot = { phase: 'idle', heard: '', failure: null }

  function become(next: Partial<VoiceSnapshot>) {
    snapshot = { ...snapshot, ...next }
    listeners.forEach((listener) => listener())
  }

  return {
    input: 0,
    output: 0,
    sent,
    get micOpen() {
      return snapshot.phase !== 'idle'
    },
    start: () => become({ phase: 'connecting', heard: '', failure: null }),
    stop: () => become({ phase: 'idle', failure: null }),
    snapshot: () => snapshot,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    inputLevel() {
      return this.input
    },
    outputLevel() {
      return this.output
    },
    onCommand(listener) {
      commandListeners.add(listener)
      return () => commandListeners.delete(listener)
    },
    send: (message) => void sent.push(message),
    connect: () => become({ phase: 'listening' }),
    become: (phase, heard) => become({ phase, ...(heard === undefined ? {} : { heard }) }),
    fail: (failure) => become({ phase: 'idle', failure }),
    command: (command) => commandListeners.forEach((listener) => listener(command)),
  }
}
