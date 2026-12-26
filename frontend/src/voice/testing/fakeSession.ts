/**
 * A voice session with nobody on the other end, for the tests and the
 * development page. It does what it is told, at once, and nothing by itself.
 */

import type { VoiceCommand } from '../commands'
import type { MeetingSessionOptions, VoiceConnection } from '../services'
import type { PageMessage, VoiceFailure, VoicePhase, VoiceSession, VoiceSnapshot } from '../session'

export interface FakeSession extends VoiceSession {
  /** Whether a microphone would be open. */
  readonly micOpen: boolean
  /** Everything the page has told the brain, oldest first. */
  readonly sent: readonly PageMessage[]
  /** Everything said in the person's place. */
  readonly said: readonly string[]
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

export interface FakeMeetingSession extends FakeSession {
  /** What it was made with, whose `open` it calls as the real one does. */
  readonly options: MeetingSessionOptions
  /** What `open` answered, once it has. */
  connection(): VoiceConnection | null
  /**
   * The person allows the microphone. The server is then asked for a session,
   * and it is live when that is answered, unless it has been stopped since.
   */
  allow(): Promise<void>
}

/** A meeting's session, which asks for the microphone and then for the server. */
export function fakeMeetingSession(options: MeetingSessionOptions): FakeMeetingSession {
  const session = fakeSession()
  let connection: VoiceConnection | null = null
  return Object.assign(session, {
    options,
    connection: () => connection,
    async allow() {
      try {
        connection = await options.open()
        if (session.micOpen) session.connect()
      } catch {
        if (session.micOpen) session.fail({ reason: 'unavailable' })
      }
    },
  })
}

export function fakeSession(): FakeSession {
  const listeners = new Set<() => void>()
  const commandListeners = new Set<(command: VoiceCommand) => void>()
  const sent: PageMessage[] = []
  const said: string[] = []
  let snapshot: VoiceSnapshot = { phase: 'idle', heard: '', failure: null }

  function become(next: Partial<VoiceSnapshot>) {
    snapshot = { ...snapshot, ...next }
    listeners.forEach((listener) => listener())
  }

  return {
    input: 0,
    output: 0,
    sent,
    said,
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
    say: (words) => void said.push(words),
    connect: () => become({ phase: 'listening' }),
    become: (phase, heard) => become({ phase, ...(heard === undefined ? {} : { heard }) }),
    fail: (failure) => become({ phase: 'idle', failure }),
    command: (command) => commandListeners.forEach((listener) => listener(command)),
  }
}
