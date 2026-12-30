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
import { closePlanner, openPlanner } from '../components/today/planner'
import { showToast } from '../components/toasts'
import { readStored, writeStored } from '../storage'
import type { OpenTarget, Proposal, ProposalOutcome, VoiceCommand } from './commands'
import {
  FORM_OPEN,
  NOTICES,
  askingLine,
  failureAction,
  failureLine,
  isError,
  outcomeLine,
  refusedLine,
  settledLine,
} from './copy'
import type { VoiceServices } from './services'
import { pageHoldsText } from './unsaved'
import {
  PRESSED,
  isLive,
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
  /** The dialogs the voice opened, over whatever page this is, innermost last. */
  dialogs: readonly VoiceDialog[]
  /** The day's report the voice opened, under those dialogs. */
  report: OpenReport | null
  /** The dialog in front, whoever opened it, while it is one about a card. */
  front: DialogInFront | null
}

/** What can be opened that has a page of its own. */
export type Destination =
  | Extract<OpenTarget, { kind: 'board' | 'goal' | 'area' | 'doc' }>
  /** The board that is already on screen, with nothing on it filtered out. */
  | { kind: 'whole-board'; projectKey: string }

export interface OpenReport {
  projectKey: string
  /** Null is today. */
  day: string | null
}

/** Stands where a card's reference would, for a card that has none yet. */
export const NEW_CARD = 'new card'

export interface VoiceDialog {
  key: number
  /** The card it shows, or `NEW_CARD`. */
  about: string
  /** Whether something typed in it is not saved. Null until the card has loaded. */
  holdsText: (() => boolean) | null
  /** Counts the times it was asked back to the front, from under others. */
  raised: number
}

export interface DialogInFront {
  about: string
  /** Whether it can show a change that is waiting. The form of a card cannot. */
  asks: boolean
}

/** What the dialog in front has to be about for `change` to be seen, or null while nothing does. */
export function needsShowing(change: AskedChange | null): string | null {
  if (change === null || change.status === 'saving') return null
  return change.cardRef ?? NEW_CARD
}

function holdsText(dialog: VoiceDialog): boolean {
  return dialog.holdsText?.() ?? false
}

type GoListener = (target: Destination) => void

/** Whether a failed request may still be sent again as it stands. */
function mayRetry(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status === 0 || error.status >= 500
}

export class VoiceController {
  readonly session: VoiceSession
  readonly #proposals: VoiceServices['proposals']
  readonly #liveMeeting: () => string | null
  readonly #listeners = new Set<() => void>()
  readonly #goListeners = new Set<GoListener>()
  /** Changes that were cancelled here and whose answer is not back yet. */
  readonly #cancelling = new Map<string, AskedChange>()
  /** Changes that are over and have been said to be: the voice and an answer both say so. */
  readonly #over = new Set<string>()
  #lastKey = 0
  /** A yes given with the button whose answer is not back yet. */
  #confirming: Promise<ProposalOutcome> | null = null
  /** Counts sessions, so that what one of them left behind cannot speak over the next. */
  #run = 0
  /** The failure last told, by identity: a session may repeat its snapshot. */
  #told: VoiceFailure | null = null
  #place: { path: string; projectKey: string | null } | null = null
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
      dialogs: [],
      report: null,
      front: null,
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

  /** Hear of every page to go to. What opens over a page is opened from here. */
  onGo(listener: GoListener): Unsubscribe {
    this.#goListeners.add(listener)
    return () => this.#goListeners.delete(listener)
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
    this.#told = null
    // What the last session was refused has nothing to do with this one.
    if (this.#state.change?.status === 'refused') this.#set({ change: null })
    if (this.#state.tucked) this.setTucked(false)
    this.#set({ trouble: null, notice: null, lookup: null, look: null, heard: '' })
    this.session.start()
  }

  stop(): void {
    if (this.#state.phase === 'idle') return
    const { change } = this.#state
    const dropped = this.#dropWaiting()
    this.session.stop()
    announce('Voice off.')
    if (!dropped || !change) return
    // A yes said aloud a moment ago may have got there first, so what became
    // of it is told once it is known rather than assumed.
    dropped.then(
      (outcome) => this.#settle(change, outcome),
      () => this.#settle(change, null),
    )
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
    this.#place = { path, projectKey }
    this.#sendContext()
  }

  // --- The outline -----------------------------------------------------------

  setLookDrawn(drawn: boolean): void {
    const { look } = this.#state
    if (look && look.drawn !== drawn) this.#set({ look: { ...look, drawn } })
  }

  // --- What the voice opens --------------------------------------------------
  //
  // One thing at a time: the next takes the place of the last. What somebody
  // opened from the page is theirs, and stays.
  //
  // Unsaved work wins: one of them goes to make room for the next only if
  // nothing typed in it would go with it. Otherwise it stays underneath.

  openCard(reference: string): void {
    if (this.#state.front?.about === reference || this.#isLoading(reference)) return
    const kept = this.#state.dialogs.filter(holdsText)
    // Kept for what was typed in it, it is what "open it" means.
    const already = kept.filter((dialog) => dialog.about === reference).at(-1)
    if (already === undefined) this.#open(reference, kept)
    else if (already === kept.at(-1)) this.#set({ dialogs: kept })
    else {
      const others = kept.filter((dialog) => dialog !== already)
      this.#set({ dialogs: [...others, { ...already, raised: already.raised + 1 }] })
    }
  }

  closeReport(): void {
    this.#set({ report: null })
  }

  /** Do as the brain asks, unless that would lose something somebody is typing. */
  #openAsked(target: OpenTarget): void {
    if (target.kind === 'card') {
      // Over whatever is there, so there is nothing for it to lose.
      if (!this.#holdsForm()) this.#putPanelsAway()
      this.openCard(target.ref)
      return
    }
    if (this.#holdsForm()) {
      this.#tell(FORM_OPEN)
      return
    }
    this.#putPanelsAway()
    this.#set({ dialogs: [] })
    switch (target.kind) {
      case 'today':
        // The planner is the open project's, so that has to be the one meant.
        if (this.#place?.projectKey !== target.projectKey) {
          this.#go({ kind: 'board', projectKey: target.projectKey, status: null, board: null })
        }
        openPlanner('voice')
        return
      case 'report':
        this.#set({ report: { projectKey: target.projectKey, day: target.day } })
        return
      default:
        this.#go(target)
    }
  }

  #go(target: Destination): void {
    this.#goListeners.forEach((listener) => listener(target))
  }

  #putPanelsAway(): void {
    closePlanner('voice')
    this.#set({ report: null })
  }

  /** A form of a card counts before anything is typed: it is there to be typed in. */
  #holdsForm(): boolean {
    const { dialogs, front } = this.#state
    return dialogs.some(holdsText) || front?.asks === false || pageHoldsText()
  }

  /** Put the change that needs showing in front, if the dialog there does not show it. */
  ask(): void {
    const { change, front, dialogs } = this.#state
    const about = needsShowing(change)
    if (about === null || (front?.about === about && front.asks) || this.#isLoading(about)) return
    // What was being read before the question is gone back to after it.
    const before = dialogs.filter((dialog) => dialog.about !== about).at(-1)
    this.#open(
      about,
      dialogs.filter((dialog) => dialog === before || holdsText(dialog)),
    )
  }

  /** Close one of them. Closing over a change it is asking about drops that. */
  closeDialog(key: number): void {
    const { dialogs, change } = this.#state
    const closed = dialogs.find((dialog) => dialog.key === key)
    if (closed && closed.about === needsShowing(change)) this.cancel()
    this.#set({ dialogs: this.#state.dialogs.filter((dialog) => dialog !== closed) })
  }

  /**
   * Hear from a dialog about a card what it is and where. `key` is null for
   * one that somebody opened from the page.
   */
  dialogDrawn(
    key: number | null,
    {
      inFront,
      holdsText,
      ...drawn
    }: DialogInFront & { inFront: boolean; holdsText: () => boolean },
  ): Unsubscribe {
    const front = inFront ? drawn : null
    if (front) {
      this.#set({ front })
      this.#sendContext()
    }
    this.#setHoldsText(key, holdsText)
    return () => {
      if (front && this.#state.front === front) {
        this.#set({ front: null })
        this.#sendContext()
      }
      this.#setHoldsText(key, null)
    }
  }

  // --- The change that is waiting --------------------------------------------

  confirm(): void {
    const { change } = this.#state
    if (change?.status !== 'waiting') return
    this.#set({ change: { ...change, status: 'saving', error: null } })
    const answer = this.#proposals.confirm(change.id)
    this.#confirming = answer
    const run = this.#run
    answer
      .then(
        (outcome) => {
          this.#sendDecided(change.id)
          // The voice says what came of it. A yes said aloud at the same moment
          // may have won, and then it is already saying so.
          if (outcome !== 'cancelled' && !this.#over.has(change.id)) this.session.say(PRESSED)
          this.#settle(change, outcome)
        },
        (error: unknown) => {
          if (this.#over.has(change.id)) return
          const retry = mayRetry(error)
          const current = this.#state.change?.id === change.id
          // A yes that never reached the server can be given again. One that
          // was refused cannot, and nor can one whose session is over.
          if (current && retry && this.#run === run && this.#state.phase !== 'idle') {
            this.#set({ change: { ...change, status: 'waiting', error } })
            return
          }
          if (current) this.#set({ change: { ...change, status: 'refused', error } })
          announce(retry ? settledLine(null, change) : refusedLine(error))
        },
      )
      .finally(() => {
        if (this.#confirming === answer) this.#confirming = null
      })
  }

  cancel(): void {
    const { change } = this.#state
    if (!change || change.status === 'saving') return
    this.#set({ change: null })
    if (change.status === 'refused') return
    const run = this.#run
    this.#cancelling.set(change.id, change)
    this.#proposals
      .cancel(change.id)
      .then(
        (outcome) => {
          this.#sendDecided(change.id)
          this.#settle(change, outcome)
        },
        (error: unknown) => {
          // The voice has said how it ended, or something else is asked by now.
          if (this.#over.has(change.id) || this.#state.change !== null) return
          if (mayRetry(error) && this.#run === run && this.#state.phase !== 'idle') {
            // Still waiting on the server, where a yes would still make it.
            // Hiding that would be saying it is gone when it is not.
            this.#set({ change: { ...change, status: 'waiting', error } })
          } else {
            this.#settle(change, null)
          }
        },
      )
      .finally(() => this.#cancelling.delete(change.id))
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
    } else if (asking) {
      // Typing is not told of as it happens, and what they are about to say
      // may be about to need it.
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
    // A yes the server refused made nothing. A cancel it refused says nothing
    // about what a yes said aloud may have done before it.
    const refused = change?.status === 'saving' ? 'cancelled' : null
    settled.then(finish, (error: unknown) => finish(mayRetry(error) ? null : refused))
  }

  #onCommand(command: VoiceCommand): void {
    // Whatever was still on its way when the session ended is not obeyed.
    if (!isLive(this.#state.phase)) return
    switch (command.type) {
      case 'open':
        this.#openAsked(command.open)
        return
      case 'look':
        this.#look(command.target, command.label)
        return
      case 'clear_look':
        this.#set({ look: null })
        return
      case 'lookup':
        this.#set({ lookup: command.label })
        return
      case 'propose':
        this.#over.delete(command.proposal.id)
        this.#set({ change: { ...command.proposal, status: 'waiting', error: null } })
        announce(askingLine(command.proposal))
        return
      case 'proposal_closed':
        this.#onClosed(command.proposalId, command.outcome)
        return
      case 'notice': {
        const notice = Object.hasOwn(NOTICES, command.code) ? NOTICES[command.code] : undefined
        if (notice !== undefined) this.#tell(notice)
      }
    }
  }

  #tell(notice: string): void {
    this.#set({ notice })
    announce(notice)
  }

  #look(target: string, label: string): void {
    const { look } = this.#state
    // Looked at again, it is no more on this page than it was.
    this.#set({ look: { target, label, drawn: look?.target === target ? look.drawn : true } })
  }

  /** The brain says a change is over: the one on screen, or one just cancelled. */
  #onClosed(proposalId: string, outcome: ProposalOutcome): void {
    const { change } = this.#state
    const closed = change?.id === proposalId ? change : this.#cancelling.get(proposalId)
    if (closed) this.#settle(closed, outcome)
  }

  // --- The rest --------------------------------------------------------------

  /**
   * A change is over. Whichever of the button and the voice says so first is
   * heard. Null is not knowing how it ended.
   */
  #settle(change: AskedChange, outcome: ProposalOutcome | null): void {
    if (this.#over.has(change.id)) return
    this.#over.add(change.id)
    if (this.#state.change?.id === change.id) {
      this.#set({ change: null })
      if (outcome === 'confirmed') this.#putAway(change)
    }
    if (outcome === 'confirmed') this.#showOnBoard(change)
    announce(outcome === null ? settledLine(null, change) : outcomeLine(change, outcome))
  }

  /** The card that was open for a change goes, so the board can be seen with it made. */
  #putAway(change: AskedChange): void {
    const about = change.cardRef ?? NEW_CARD
    this.#set({
      dialogs: this.#state.dialogs.filter((dialog) => dialog.about !== about || holdsText(dialog)),
    })
  }

  /**
   * Let go of the board's filters, where the board is what is on screen: it
   * opens on your own cards, and the one just changed may be somebody else's.
   */
  #showOnBoard({ cardRef }: AskedChange): void {
    const projectKey = this.#place?.projectKey
    if (!projectKey || this.#place?.path !== `/p/${projectKey}/board`) return
    if (cardRef !== null && !cardRef.startsWith(`${projectKey}-`)) return
    if (!isLive(this.#state.phase) || this.#holdsForm()) return
    this.#go({ kind: 'whole-board', projectKey })
  }

  #open(about: string, under: readonly VoiceDialog[]): void {
    this.#lastKey += 1
    this.#set({ dialogs: [...under, { key: this.#lastKey, about, holdsText: null, raised: 0 }] })
  }

  /** Whether a dialog about it is on its way, and will be in front once it is drawn. */
  #isLoading(about: string): boolean {
    const last = this.#state.dialogs.at(-1)
    return last?.about === about && last.holdsText === null
  }

  #setHoldsText(key: number | null, holdsText: VoiceDialog['holdsText']): void {
    if (key === null) return
    this.#set({
      dialogs: this.#state.dialogs.map((dialog) =>
        dialog.key === key ? { ...dialog, holdsText } : dialog,
      ),
    })
  }

  /** Take back the change that is waiting, if one is, and say how that went. */
  #dropWaiting(): Promise<ProposalOutcome> | null {
    const { change } = this.#state
    if (change?.status !== 'waiting') return null
    this.#set({ change: null })
    return this.#proposals.cancel(change.id)
  }

  #sendContext(): void {
    if (this.#place === null || !isLive(this.#state.phase)) return
    const about = this.#state.front?.about ?? null
    this.session.send({
      type: 'context',
      path: this.#place.path,
      project_key: this.#place.projectKey,
      card_ref: about === NEW_CARD ? null : about,
      form_open: this.#holdsForm(),
    })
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
