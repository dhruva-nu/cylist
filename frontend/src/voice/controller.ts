/**
 * The state of the voice shell, and the rules about it, outside React.
 *
 * One session outlives every page it is used on, and most of what changes here
 * is changed by something that is not a component: a command arriving, a line
 * dropping, a yes said aloud. So the rules live in a plain object the
 * components read, and can be tested without drawing any of them.
 *
 * Loudness is not in the state. It changes sixty times a second and is read
 * straight off the session by the two things that draw it.
 */

import { ApiError } from '../api/http'
import { announce } from '../components/announcements'
import { showToast } from '../components/toasts'
import { readStored, writeStored } from '../storage'
import type { OpenTarget, Proposal, ProposalOutcome, VoiceCommand } from './commands'
import {
  NOTICES,
  askingLine,
  failureAction,
  failureLine,
  isError,
  outcomeLine,
  settledLine,
} from './copy'
import type { VoiceServices } from './services'
import {
  isLive,
  type PageMessage,
  type Unsubscribe,
  type VoiceFailure,
  type VoicePhase,
  type VoiceSession,
} from './session'

export const FOLLOW_KEY = 'cylist.voice.follow'
export const TUCKED_KEY = 'cylist.voice.tucked'

export interface Look {
  /** What to outline, as in `card:CYLIST-195`. Matched to `data-voice-target`. */
  target: string
  /** What the bubble calls it, as in "CYLIST-195 · checklist". */
  label: string
  /** False once it is clear that nothing on this screen is it. */
  drawn: boolean
}

/** A change waiting for a yes, and how far that has got. */
export interface AskedChange extends Proposal {
  /**
   * `refused` is a yes the server would not take. The change is over, and is
   * kept only so that its dialog can say why.
   */
  status: 'waiting' | 'saving' | 'refused'
  error: unknown
}

/** Why there is no session, when that needs saying. */
export interface VoiceTrouble {
  line: string
  action: string | null
  error: boolean
}

export interface VoiceState {
  phase: VoicePhase
  heard: string
  trouble: VoiceTrouble | null
  notice: string | null
  /** The last thing looked up, as in `get_task CYLIST-195`. */
  lookup: string | null
  look: Look | null
  /** "Highlight what it looks at". */
  follow: boolean
  tucked: boolean
  change: AskedChange | null
  /** The card the voice has open, over whatever page this is. */
  openCard: string | null
  /** The cards whose dialogs are up and can show a change to them, once each time. */
  hosts: readonly string[]
}

type OpenListener = (target: OpenTarget) => void

/** Whether a failed request may still be sent again as it stands. */
function mayRetry(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status === 0 || error.status >= 500
}

export class VoiceController {
  readonly session: VoiceSession
  readonly #proposals: VoiceServices['proposals']
  readonly #liveMeeting: () => string | null
  readonly #listeners = new Set<() => void>()
  readonly #openListeners = new Set<OpenListener>()
  /** A yes given with the button whose answer is not back yet. */
  #confirming: Promise<ProposalOutcome> | null = null
  /** Counts sessions, so that what one of them left behind cannot speak over the next. */
  #run = 0
  /** The failure last told, by identity: a session may repeat its snapshot. */
  #told: VoiceFailure | null = null
  #context: PageMessage | null = null
  #state: VoiceState

  /** `liveMeeting` is the title of the one this tab is listening to, if it is. */
  constructor(
    services: Pick<VoiceServices, 'createSession' | 'proposals'>,
    liveMeeting: () => string | null = () => null,
  ) {
    this.session = services.createSession()
    this.#proposals = services.proposals
    this.#liveMeeting = liveMeeting
    this.#state = {
      phase: 'idle',
      heard: '',
      trouble: null,
      notice: null,
      lookup: null,
      look: null,
      follow: readStored(FOLLOW_KEY) !== 'off',
      tucked: readStored(TUCKED_KEY) !== 'no',
      change: null,
      openCard: null,
      hosts: [],
    }
  }

  /** Listen to the session. The answer ends it and stops listening. */
  attach(): Unsubscribe {
    const quiet = [
      this.session.subscribe(() => this.#onSession()),
      this.session.onCommand((command) => this.#onCommand(command)),
    ]
    return () => {
      this.stop()
      quiet.forEach((unsubscribe) => unsubscribe())
    }
  }

  readonly state = (): VoiceState => this.#state

  readonly subscribe = (listener: () => void): Unsubscribe => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  /** Hear of everything to be opened other than a card, which opens here. */
  onOpen(listener: OpenListener): Unsubscribe {
    this.#openListeners.add(listener)
    return () => this.#openListeners.delete(listener)
  }

  // --- The mic ---------------------------------------------------------------

  /** One press of the mic: out, then on, then off. */
  press(): void {
    if (this.#state.phase !== 'idle') this.stop()
    else if (this.#state.tucked) this.setTucked(false)
    else this.start()
  }

  start(): void {
    if (this.#state.phase !== 'idle') return
    const title = this.#liveMeeting()
    if (title !== null) {
      // There is one microphone, and the meeting has it. Said in a toast,
      // because the mic and its bubble give way to the meeting's own controls.
      showToast(failureLine({ reason: 'meeting-live', title }))
      return
    }
    this.#run += 1
    if (this.#state.tucked) this.setTucked(false)
    this.#set({ trouble: null, notice: null, lookup: null, look: null, heard: '' })
    this.session.start()
  }

  stop(): void {
    if (this.#state.phase === 'idle') return
    const dropped = this.#dropWaiting()
    // The server drops it with the session as well, so a failure here leaves
    // nothing behind that a yes could still reach.
    dropped?.catch(() => undefined)
    this.session.stop()
    announce(dropped ? 'Voice off. Nothing was changed.' : 'Voice off.')
  }

  setTucked(tucked: boolean): void {
    writeStored(TUCKED_KEY, tucked ? 'yes' : 'no')
    this.#set({ tucked })
  }

  setFollow(follow: boolean): void {
    writeStored(FOLLOW_KEY, follow ? 'on' : 'off')
    this.#set({ follow })
  }

  dismissTrouble(): void {
    this.#set({ trouble: null })
  }

  /** Where the person is. Told to the brain now, and again when a session begins. */
  setContext(path: string, projectKey: string | null): void {
    this.#context = { type: 'context', path, project_key: projectKey }
    this.#sendContext()
  }

  // --- The outline -----------------------------------------------------------

  setLookDrawn(drawn: boolean): void {
    const { look } = this.#state
    if (look && look.drawn !== drawn) this.#set({ look: { ...look, drawn } })
  }

  // --- The card and the change waiting on it ---------------------------------

  openCard(reference: string): void {
    if (this.#state.openCard !== reference) this.#set({ openCard: reference })
  }

  /** Close the card the voice opened. Closing over a waiting change drops it. */
  closeCard(): void {
    const { openCard, change } = this.#state
    if (openCard !== null && change?.cardRef === openCard) this.cancel()
    this.#set({ openCard: null })
  }

  /** Say that a dialog showing `reference` is up, and can show a change to it. */
  host(reference: string): Unsubscribe {
    this.#set({ hosts: [...this.#state.hosts, reference] })
    return () => {
      const at = this.#state.hosts.indexOf(reference)
      this.#set({ hosts: this.#state.hosts.filter((_, index) => index !== at) })
    }
  }

  confirm(): void {
    const { change } = this.#state
    if (change?.status !== 'waiting') return
    this.#set({ change: { ...change, status: 'saving', error: null } })
    const answer = this.#proposals.confirm(change.id)
    this.#confirming = answer
    answer
      .then(
        (outcome) => {
          this.#sendDecided(change.id)
          this.#settle(change.id, outcome)
        },
        (error: unknown) => {
          if (this.#state.change?.id !== change.id) return
          // A yes that never reached the server can be given again. One that
          // was refused cannot, and nor can one whose session is over.
          const again = mayRetry(error) && this.#state.phase !== 'idle'
          this.#set({ change: { ...change, status: again ? 'waiting' : 'refused', error } })
        },
      )
      .finally(() => {
        if (this.#confirming === answer) this.#confirming = null
      })
  }

  cancel(): void {
    const { change, phase } = this.#state
    if (!change || change.status === 'saving') return
    if (change.status === 'refused') {
      this.#set({ change: null })
      return
    }
    this.#set({ change: null })
    const run = this.#run
    this.#proposals.cancel(change.id).then(
      (outcome) => {
        this.#sendDecided(change.id)
        announce(outcomeLine(change, outcome))
      },
      (error: unknown) => {
        // Still waiting on the server, where a yes would still make it. Hiding
        // that would be telling the person it is gone when it is not.
        const superseded = this.#state.change !== null || this.#run !== run
        if (phase === 'idle' || this.#state.phase === 'idle' || superseded) return
        this.#set({ change: { ...change, status: 'waiting', error } })
      },
    )
  }

  // --- What the session says -------------------------------------------------

  #onSession(): void {
    const before = this.#state.phase
    const { phase, heard, failure } = this.session.snapshot()

    if (phase === 'idle') {
      this.#set({ phase, heard: '', look: null, lookup: null, notice: null })
      if (failure && failure !== this.#told) this.#onFailure(failure)
      this.#told = failure
      return
    }

    // A new question: what was looked up for the last one is not about it.
    const asking = phase === 'hearing' && before !== 'hearing'
    this.#set({ phase, heard, ...(asking ? { lookup: null, notice: null } : {}) })
    if (isLive(phase) && !isLive(before)) {
      announce('Voice on. Listening.')
      this.#sendContext()
    }
  }

  #onFailure(failure: VoiceFailure): void {
    const say = (line: string) => {
      this.#set({ trouble: { line, action: failureAction(failure), error: isError(failure) } })
      announce(line)
    }
    const line = failureLine(failure)
    const { change } = this.#state
    const settled =
      change?.status === 'saving' ? this.#confirming : change ? this.#dropWaiting() : null

    if (settled === null) {
      const lost = failure.reason === 'connection-lost'
      say(lost ? `${line} ${settledLine('cancelled', null)}` : line)
      return
    }

    // A yes may have been given just before the line went, so what became of
    // the change is asked for rather than assumed.
    this.#set({ trouble: { line, action: failureAction(failure), error: isError(failure) } })
    const run = this.#run
    const finish = (outcome: ProposalOutcome | null) => {
      if (this.#run === run) say(`${line} ${settledLine(outcome, change)}`)
    }
    settled.then(finish, (error: unknown) => finish(mayRetry(error) ? null : 'cancelled'))
  }

  #onCommand(command: VoiceCommand): void {
    // Whatever was still on its way when the session ended is not obeyed.
    if (!isLive(this.#state.phase)) return
    switch (command.type) {
      case 'open':
        if (command.open.kind === 'card') this.openCard(command.open.ref)
        else this.#openListeners.forEach((listener) => listener(command.open))
        return
      case 'look':
        this.#set({ look: { target: command.target, label: command.label, drawn: true } })
        return
      case 'clear_look':
        this.#set({ look: null })
        return
      case 'lookup':
        this.#set({ lookup: command.label })
        return
      case 'propose':
        this.#set({ change: { ...command.proposal, status: 'waiting', error: null } })
        announce(askingLine(command.proposal))
        return
      case 'proposal_closed':
        this.#settle(command.proposalId, command.outcome)
        return
      case 'notice': {
        const notice = Object.hasOwn(NOTICES, command.code) ? NOTICES[command.code] : undefined
        if (notice === undefined) return
        this.#set({ notice })
        announce(notice)
      }
    }
  }

  // --- The rest --------------------------------------------------------------

  /** A waiting change is over. Whichever of the button and the voice says so first. */
  #settle(proposalId: string, outcome: ProposalOutcome): void {
    const { change, openCard } = this.#state
    if (change?.id !== proposalId) return
    // Made: the card goes back where it came from, so the board can be seen.
    const done = outcome === 'confirmed' && openCard !== null && openCard === change.cardRef
    this.#set({ change: null, ...(done ? { openCard: null } : {}) })
    announce(outcomeLine(change, outcome))
  }

  /** Take back the change that is waiting, if one is, and say how that went. */
  #dropWaiting(): Promise<ProposalOutcome> | null {
    const { change } = this.#state
    if (change?.status !== 'waiting') return null
    this.#set({ change: null })
    return this.#proposals.cancel(change.id)
  }

  #sendContext(): void {
    if (this.#context && isLive(this.#state.phase)) this.session.send(this.#context)
  }

  #sendDecided(proposalId: string): void {
    if (isLive(this.#state.phase)) {
      this.session.send({ type: 'proposal_decided', proposal_id: proposalId })
    }
  }

  #set(change: Partial<VoiceState>): void {
    this.#state = { ...this.#state, ...change }
    this.#listeners.forEach((listener) => listener())
  }
}
