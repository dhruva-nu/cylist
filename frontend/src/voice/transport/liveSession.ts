/**
 * A voice session over a real call: what the call reports, told as the phases
 * and failures the shell draws. A meeting's is the same with nothing played.
 *
 * Each press of the mic is a run of its own. Everything that comes back, from
 * the call or from the server, belongs to the run that asked, and once that is
 * over none of it is heard: it could be a microphone prompt answered a minute
 * after the person gave up on it.
 */

import { parseCommand, type VoiceCommand } from '../commands'
import type { VoiceConnection } from '../services'
import type {
  PageMessage,
  Unsubscribe,
  VoiceFailure,
  VoiceSession,
  VoiceSnapshot,
} from '../session'
import type { Call, CallEvents, CallOptions } from './call'

/** A session the server has opened, to connect to and later to be rid of. */
export interface Opened {
  connection: VoiceConnection
  /** Tell the server it is over. Absent where that is somebody else's to do. */
  end?: () => void
}

export interface LiveSessionOptions {
  /** Ask the server for a session. May reject with a `RefusedError` to say why there is none. */
  open: () => Promise<Opened>
  /** Nothing the far side says is played, or drawn as speech. */
  silent?: boolean
}

/** Why the server would not open a session, where the reason is one the shell can tell. */
export class RefusedError extends Error {
  constructor(readonly failure: VoiceFailure) {
    super(failure.reason)
    this.name = 'RefusedError'
  }
}

/** How long the far side may take to be there, once there is a session to join. */
const CONNECT_PATIENCE_MS = 20_000

/**
 * A call answers before the brain behind it has, so one with nobody there is
 * up for a second or two and then fails. Failing this early, it never worked.
 */
const SETTLED_MS = 10_000

/**
 * How long the voice may be quiet and still be speaking. An answer is said in
 * stretches, one for each card it is about, with a breath between them.
 */
const BREATH_MS = 500

/** Why the brain says it is ending, as the shell tells it. Null for what the person did. */
const ENDINGS: Readonly<Record<string, VoiceFailure | null>> = {
  user: null,
  signed_out: null,
  idle: { reason: 'silence' },
  limit: { reason: 'time-limit' },
  replaced: { reason: 'moved' },
  worker_stopped: { reason: 'unavailable' },
  failed: { reason: 'unavailable' },
  lost: { reason: 'connection-lost' },
}

const IDLE: VoiceSnapshot = { phase: 'idle', heard: '', failure: null }

interface Run {
  call: Call | null
  end: (() => void) | undefined
  readyAt: number | null
  /** Whether an answer is being worked out. */
  working: boolean
  /** Waiting to see whether the voice has finished, or only drawn breath. */
  breath: ReturnType<typeof setTimeout> | undefined
}

export function liveSession({ open, silent = false }: LiveSessionOptions): VoiceSession {
  const listeners = new Set<() => void>()
  const commandListeners = new Set<(command: VoiceCommand) => void>()
  let snapshot = IDLE
  let current: Run | null = null

  function become(change: Partial<VoiceSnapshot>) {
    const next = { ...snapshot, ...change }
    if (
      next.phase === snapshot.phase &&
      next.heard === snapshot.heard &&
      next.failure === snapshot.failure
    )
      return
    snapshot = next
    listeners.forEach((listener) => listener())
  }

  /** End this run, if it has not ended, and let go of everything it holds. */
  function finish(run: Run, failure: VoiceFailure | null) {
    if (run !== current) return
    current = null
    clearTimeout(run.breath)
    window.removeEventListener('pagehide', stop)
    void run.call?.close()
    run.end?.()
    become({ ...IDLE, failure })
  }

  function stop() {
    if (current) finish(current, null)
  }

  /** The phase while nobody speaks. Nothing is said back in a meeting, so nothing is on its way. */
  const quiet = (run: Run) => (run.working && !silent ? 'thinking' : 'listening')

  function eventsOf(run: Run): CallEvents {
    /** Only while this run is the one on, and the far side has said it is there. */
    const live =
      <Args extends unknown[]>(tell: (...args: Args) => void) =>
      (...args: Args) => {
        if (run === current && run.readyAt !== null) tell(...args)
      }
    const broke = () => {
      const settled = run.readyAt !== null && performance.now() - run.readyAt > SETTLED_MS
      finish(run, { reason: settled ? 'connection-lost' : 'unavailable' })
    }
    return {
      onMicrophoneLost: () => finish(run, { reason: 'microphone' }),
      onReady: () => {
        if (run !== current || run.readyAt !== null) return
        run.readyAt = performance.now()
        become({ phase: 'listening' })
      },
      onFatal: broke,
      onGone: broke,
      onPersonSpeaking: live((speaking) => {
        if (speaking) become({ phase: 'hearing', heard: '' })
        // Not every sound is a question. That an answer is on its way is said
        // just before this, or else will be.
        else if (snapshot.phase === 'hearing') become({ phase: quiet(run) })
      }),
      onHeard: live((text) => {
        // It is sent empty while there is nothing to make of it yet.
        if (text.trim() !== '') become({ heard: text.trim() })
      }),
      onVoiceSpeaking: live((speaking) => {
        if (silent) return
        clearTimeout(run.breath)
        // Whoever talks over the voice has the floor, whatever is still to be played.
        if (speaking && snapshot.phase !== 'hearing') become({ phase: 'speaking' })
        else if (!speaking) {
          run.breath = setTimeout(() => {
            if (snapshot.phase === 'speaking') become({ phase: quiet(run) })
          }, BREATH_MS)
        }
      }),
      onWorking: live((working) => {
        run.working = working
        if (snapshot.phase === 'listening' || snapshot.phase === 'thinking') {
          become({ phase: quiet(run) })
        }
      }),
      onCommand: live((type, payload) => {
        const command = parseCommand({ ...(payload as object | null), type })
        if (!command) return
        if (command.type === 'notice' && Object.hasOwn(ENDINGS, command.code)) {
          finish(run, ENDINGS[command.code] ?? null)
          return
        }
        commandListeners.forEach((listener) => listener(command))
      }),
    }
  }

  async function begin(run: Run) {
    const events = eventsOf(run)
    const options: CallOptions = { playsVoice: !silent, patience: CONNECT_PATIENCE_MS }

    let call: Call
    try {
      const { openCall } = await import('./call')
      if (run !== current) return
      call = run.call = openCall(events, options)
    } catch {
      // The code for it did not arrive, or this browser cannot make a call.
      finish(run, { reason: 'unavailable' })
      return
    }

    // Before the server is asked: what it opens starts to run out at once, and
    // a person can take as long as they like over the browser's question.
    try {
      await call.openMicrophone()
    } catch {
      finish(run, { reason: 'microphone' })
      return
    }
    if (run !== current) return

    try {
      const opened = await open()
      if (run !== current) {
        opened.end?.()
        return
      }
      run.end = opened.end
      await call.connect(opened.connection)
    } catch (error) {
      finish(run, error instanceof RefusedError ? error.failure : { reason: 'unavailable' })
    }
  }

  return {
    start() {
      if (current) return
      const run: Run = {
        call: null,
        end: undefined,
        readyAt: null,
        working: false,
        breath: undefined,
      }
      current = run
      // A page that is closed or navigated away from says so while it still can.
      window.addEventListener('pagehide', stop)
      become({ phase: 'connecting', heard: '', failure: null })
      // A listener may have stopped it already.
      if (run === current) void begin(run)
    },
    stop,
    snapshot: () => snapshot,
    subscribe(listener): Unsubscribe {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    inputLevel: () => current?.call?.inputLevel() ?? 0,
    outputLevel: () => current?.call?.outputLevel() ?? 0,
    onCommand(listener): Unsubscribe {
      commandListeners.add(listener)
      return () => commandListeners.delete(listener)
    },
    send({ type, ...payload }: PageMessage) {
      if (current?.readyAt == null) return
      current.call?.send(type, payload)
    },
    say(words) {
      if (current?.readyAt == null) return
      current.call?.say(words)
    },
  }
}
