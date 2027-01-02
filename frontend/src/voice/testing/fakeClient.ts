/**
 * The voice client's two packages with no browser and no network behind them:
 *
 *     vi.mock('@pipecat-ai/client-js', () => fakePipecat)
 *     vi.mock('@voqalize/client-transport', () => fakeVoqalize)
 *
 * Only what `transport/call.ts` uses. `line` is the far side and the browser
 * in one: what it does, the client reports, in the order real calls were seen
 * to report it.
 */

type Callbacks = Record<string, ((...args: never[]) => void) | undefined>

class Line {
  callbacks: Callbacks = {}
  /** What the browser does when asked for the microphone. */
  microphone: () => Promise<'live' | 'refused'> = () => Promise.resolve('live')
  /** What happens on `connect`, once called with what to connect with. */
  answer: () => Promise<void> = () => {
    this.ready()
    return Promise.resolve()
  }
  micOpen = false
  /** The browser being asked, while it is. What lets the microphone go waits for that. */
  asking: Promise<void> = Promise.resolve()
  up = false
  hungUp = 0
  connectedWith: unknown = null
  readonly sent: { event: string; payload: unknown }[] = []
  readonly typed: string[] = []
  /** The elements the voice may be heard on. */
  readonly outputs: HTMLAudioElement[] = []
  #health: ((health: unknown) => void) | null = null

  tell(name: string, ...args: unknown[]) {
    ;(this.callbacks[name] as ((...args: unknown[]) => void) | undefined)?.(...args)
  }
  ready() {
    this.up = true
    this.tell('onBotReady', {})
  }
  /** Everything the far side says of one question: heard, and being answered. */
  asked(text: string) {
    this.tell('onUserStartedSpeaking')
    this.tell('onUserTranscript', { final: false, text: '' })
    this.tell('onUserTranscript', { final: true, text })
    this.working(true)
    this.tell('onUserStoppedSpeaking')
  }
  working(working: boolean) {
    const state = working ? 'THINKING' : null
    this.tell('onServerMessage', { type: 'avatar', cmd: 'state', state })
  }
  command(command: string, payload: unknown) {
    this.tell('onUICommand', { command, payload })
  }
  fatal() {
    this.tell('onError', { data: { error: 'no brain', fatal: true } })
    this.drop()
  }
  drop() {
    this.up = false
    this.tell('onDisconnected')
  }
  watch(listener: (health: unknown) => void) {
    this.#health = listener
    listener({ mic: { state: 'off' } })
    return () => (this.#health = null)
  }
  unplug() {
    this.#health?.({ mic: { state: 'failed' } })
  }
}

export let line = new Line()

/** A fresh one, before each test. */
export function newLine(): Line {
  line = new Line()
  return line
}

export const fakePipecat = {
  LogLevel: { NONE: 0 },
  PipecatClient: class {
    readonly #line = line
    constructor({ callbacks }: { callbacks: Callbacks }) {
      this.#line.callbacks = callbacks
    }
    setLogLevel() {}
    initDevices() {
      // As the real one: being refused resolves, and leaves no track.
      const asking = this.#line.microphone().then((answer) => {
        this.#line.micOpen = answer === 'live'
      })
      this.#line.asking = asking.catch(() => undefined)
      return asking
    }
    tracks() {
      return { local: this.#line.micOpen ? { audio: { readyState: 'live' } } : {} }
    }
    async connect(connection: unknown) {
      this.#line.connectedWith = connection
      await this.#line.answer()
    }
    sendUIEvent(event: string, payload: unknown) {
      this.#line.sent.push({ event, payload })
    }
    sendText(words: string) {
      this.#line.typed.push(words)
      return Promise.resolve()
    }
    disconnectBot() {
      if (!this.#line.up) throw new Error('Not ready')
      this.#line.hungUp += 1
    }
    disconnect() {
      // The real one reports the call it was told to end as gone.
      if (this.#line.up) this.#line.drop()
      return Promise.resolve()
    }
  },
}

export const fakeVoqalize = {
  createVoqalizeTransport: () => ({}),
  VoqalizeMediaManager: class {
    readonly #line = line
    onCallHealthChanged(listener: (health: unknown) => void) {
      return this.#line.watch(listener)
    }
    bindOutputElement(element: HTMLAudioElement) {
      this.#line.outputs.push(element)
      return () => void this.#line.outputs.splice(this.#line.outputs.indexOf(element), 1)
    }
    async disconnect() {
      await this.#line.asking
      this.#line.micOpen = false
    }
  },
}
