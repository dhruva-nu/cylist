/**
 * The meeting this tab is listening to, outside React and outside any page.
 *
 * A meeting outlives the page it was started from: somebody opens a card, looks
 * at the board, and is still being listened to. So the microphone is held here,
 * above the pages, and the meeting's page and the bar in the corner are two
 * views of the one thing.
 *
 * It knows only this tab's side. What was said, what was changed and what phase
 * the meeting is in for everybody else are the server's, and are read from it.
 */

import { ApiError, errorMessage } from '../api/http'
import type { Meeting, MeetingInput, MeetingStarted } from '../api/meetingTypes'
import { announce } from '../components/announcements'
import { NOTICES, failureLine, meetingLostLine } from './copy'
import type { VoiceConnection, VoiceServices } from './services'
import {
  isLive,
  type Unsubscribe,
  type VoiceFailure,
  type VoicePhase,
  type VoiceSession,
} from './session'

/** Enough of a meeting to name it and find its page. */
export type HeldMeeting = Pick<Meeting, 'id' | 'title' | 'project_key'>

export interface MeetingTrouble {
  /** The meeting it happened to. Null when one was never created. */
  meeting: HeldMeeting | null
  line: string
  /** The other meeting that is in the way, where that is the trouble. */
  inTheWay: Pick<HeldMeeting, 'id' | 'project_key'> | null
  /** Whether this tab was listening to it and has been stopped, which starting again undoes. */
  stopped: boolean
}

export interface MeetingVoiceState {
  /**
   * The meeting this tab has the microphone for, or was the last to. Null while
   * a new one is being started, until the server has created it, and once the
   * server agrees that it is no longer being listened to.
   */
  meeting: HeldMeeting | null
  /** This tab's microphone. Never `speaking`: nothing is said in a meeting. */
  phase: Exclude<VoicePhase, 'speaking'>
  /** Whether the server has taken this stretch of listening on. */
  joined: boolean
  notice: string | null
  trouble: MeetingTrouble | null
}

export interface MeetingServices {
  createSession: VoiceServices['createMeetingSession']
  api: {
    startMeeting(projectKey: string, input: MeetingInput): Promise<MeetingStarted>
    resumeMeeting(meetingId: string): Promise<MeetingStarted>
    pauseMeeting(meetingId: string): Promise<Meeting>
    deleteMeeting(meetingId: string): Promise<unknown>
  }
  /** Keep what the server just said of a meeting, where its readers look. */
  remember(meeting: Meeting): Promise<void>
  /** Called before a microphone is asked for, to end any other use of it. */
  makeWay(): void
}

/** One stretch of listening, from asking for the microphone to letting go of it. */
interface Line {
  session: VoiceSession
  release: Unsubscribe
  /** What the server answered instead of a session, if it refused. */
  refusal: { error: unknown } | null
  heard: boolean
}

export const NO_MEETING: MeetingVoiceState = {
  meeting: null,
  phase: 'idle',
  joined: false,
  notice: null,
  trouble: null,
}

export class MeetingVoice {
  readonly #services: MeetingServices
  readonly #listeners = new Set<() => void>()
  #line: Line | null = null
  #state: MeetingVoiceState = NO_MEETING
  /**
   * Everything said to the server so far has been answered. The next stretch of
   * listening waits for it: a start that was cancelled still makes a meeting,
   * and until that is taken away again nothing else can be started.
   */
  #settled: Promise<unknown> = Promise.resolve()

  constructor(services: MeetingServices) {
    this.#services = services
  }

  readonly state = (): MeetingVoiceState => this.#state

  readonly subscribe = (listener: () => void): Unsubscribe => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  /** How loud the room is this instant, 0 to 1. */
  readonly level = (): number => this.#line?.session.inputLevel() ?? 0

  /** The title of the meeting being listened to here, or null. */
  liveTitle(): string | null {
    if (this.#line === null) return null
    return this.#state.meeting?.title ?? 'New meeting'
  }

  // --- Listening -------------------------------------------------------------

  /** Ask for the microphone and, once there is one, create the meeting. */
  start(projectKey: string, input: MeetingInput): void {
    this.#listen(null, () => this.#services.api.startMeeting(projectKey, input))
  }

  resume(meeting: HeldMeeting): void {
    // Cut off here, and the server may not have noticed yet: it will not
    // resume what it believes is still being listened to.
    const unsettled = this.#state.meeting?.id === meeting.id
    this.#listen(meeting, async () => {
      if (unsettled) await this.#services.api.pauseMeeting(meeting.id)
      return this.#services.api.resumeMeeting(meeting.id)
    })
  }

  #listen(meeting: HeldMeeting | null, ask: () => Promise<MeetingStarted>): void {
    if (this.#line !== null) {
      this.#set({ trouble: this.#stillListening(meeting) })
      return
    }
    this.#services.makeWay()

    const session = this.#services.createSession({
      silent: true,
      open: () => {
        const before = this.#settled
        return this.#keepTrack(this.#join(line, meeting === null, before, ask))
      },
    })
    const quiet = [
      session.subscribe(() => this.#onSession(line)),
      session.onCommand((command) => {
        if (this.#line !== line || command.type !== 'notice') return
        const notice = Object.hasOwn(NOTICES, command.code) ? NOTICES[command.code] : undefined
        if (notice === undefined) return
        this.#set({ notice })
        announce(notice)
      }),
    ]
    const line: Line = {
      session,
      release: () => quiet.forEach((unsubscribe) => unsubscribe()),
      refusal: null,
      heard: false,
    }

    this.#line = line
    this.#set({ ...NO_MEETING, meeting, phase: 'connecting' })
    session.start()
  }

  /** Have the server begin, once it is done with whatever came before. */
  async #join(
    line: Line,
    isNew: boolean,
    before: Promise<unknown>,
    ask: () => Promise<MeetingStarted>,
  ): Promise<VoiceConnection> {
    const letGoOf = () => new Error('The microphone was let go of before the meeting began.')
    try {
      await before
      if (this.#line !== line) throw letGoOf()
      const started = await ask()
      if (this.#line === line) await this.#services.remember(started.meeting)
      // Asked again, because keeping it takes a moment too.
      if (this.#line !== line) {
        await this.#abandon(started.meeting, isNew)
        throw letGoOf()
      }
      this.#set({ meeting: heldOf(started.meeting), joined: true })
      return started.voice.connection
    } catch (error) {
      line.refusal = { error }
      throw error
    }
  }

  #keepTrack<T>(request: Promise<T>): Promise<T> {
    this.#settled = Promise.allSettled([this.#settled, request])
    return request
  }

  /** Stop listening, and have the server stop the clock. Never rejects: see `trouble`. */
  async pause(meeting: HeldMeeting): Promise<void> {
    const mine = this.#state.meeting?.id === meeting.id
    if (mine) this.letGo()
    try {
      const paused = this.#keepTrack(this.#services.api.pauseMeeting(meeting.id))
      await this.#services.remember(await paused)
      if (mine) this.settle(meeting.id)
      announce('Paused. Not listening.')
    } catch (error) {
      const line = errorMessage(error)
      this.#set({ trouble: { meeting, line, inTheWay: null, stopped: false } })
      announce(line)
    }
  }

  /** Release the microphone. For when what comes next is said to the server elsewhere. */
  letGo(): void {
    if (this.#line === null) return
    this.#hangUp(this.#line)
    const { meeting, trouble } = this.#state
    // Whatever was refused because of this one no longer would be.
    const over = trouble?.inTheWay != null && trouble.inTheWay.id === meeting?.id
    this.#set({
      phase: 'idle',
      joined: false,
      notice: null,
      ...(over ? { trouble: null } : {}),
    })
  }

  /** The server says the meeting is no longer being listened to, so there is nothing to hold. */
  settle(meetingId: string): void {
    if (this.#line !== null || this.#state.meeting?.id !== meetingId) return
    this.#set({ meeting: null })
  }

  /** The server stopped listening while this tab still was: it was paused or ended elsewhere. */
  stoppedElsewhere(line: string): void {
    const { meeting } = this.#state
    if (this.#line === null) return
    this.letGo()
    this.#set({ meeting: null, trouble: { meeting, line, inTheWay: null, stopped: true } })
    announce(line)
  }

  dismissTrouble(): void {
    if (this.#state.trouble !== null) this.#set({ trouble: null })
  }

  // --- What the session says -------------------------------------------------

  #onSession(line: Line): void {
    if (this.#line !== line) return
    const { phase, failure } = line.session.snapshot()

    if (phase === 'idle') {
      this.#onCutOff(line, failure)
      return
    }
    this.#set({ phase: phase === 'speaking' ? 'listening' : phase })
    if (isLive(phase) && !line.heard) {
      line.heard = true
      announce('Listening.')
    }
  }

  #onCutOff(line: Line, failure: VoiceFailure | null): void {
    const { meeting, joined } = this.#state
    this.letGo()
    const trouble =
      line.refusal === null
        ? { meeting, line: lineOf(failure), inTheWay: null, stopped: line.heard }
        : {
            meeting,
            line: errorMessage(line.refusal.error),
            inTheWay: inTheWayOf(line.refusal.error),
            stopped: false,
          }
    this.#set({ trouble })
    announce(trouble.line)
    // Created, and never connected: nothing on the far side will notice a line
    // dropping that was never up, so it is told. One that did drop is left for
    // the server to find, which is how it comes to record why.
    if (meeting && joined && !line.heard) void this.#keepTrack(this.#pauseQuietly(meeting.id))
  }

  // --- The rest --------------------------------------------------------------

  #hangUp(line: Line): void {
    this.#line = null
    line.release()
    line.session.stop()
  }

  /**
   * The server began listening after everybody here had stopped wanting it to.
   * A meeting nobody has been heard in is taken away again; one that was being
   * resumed goes back to being paused.
   */
  async #abandon(meeting: Meeting, isNew: boolean): Promise<void> {
    if (!isNew) return this.#pauseQuietly(meeting.id)
    await this.#services.api.deleteMeeting(meeting.id).catch(() => undefined)
  }

  async #pauseQuietly(meetingId: string): Promise<void> {
    try {
      await this.#services.remember(await this.#services.api.pauseMeeting(meetingId))
      this.settle(meetingId)
    } catch {
      // A session nothing connects to is over within a minute, server-side.
    }
  }

  /** Why `wanted` cannot be listened to: this tab is already listening. */
  #stillListening(wanted: HeldMeeting | null): MeetingTrouble {
    const title = this.liveTitle() ?? ''
    return {
      meeting: wanted,
      line: failureLine({ reason: 'meeting-live', title }),
      inTheWay: this.#state.meeting,
      stopped: false,
    }
  }

  #set(change: Partial<MeetingVoiceState>): void {
    this.#state = { ...this.#state, ...change }
    this.#listeners.forEach((listener) => listener())
  }
}

function heldOf({ id, title, project_key }: Meeting): HeldMeeting {
  return { id, title, project_key }
}

function lineOf(failure: VoiceFailure | null): string {
  if (failure === null || failure.reason === 'connection-lost') {
    return meetingLostLine('connection_lost')
  }
  return failure.reason === 'time-limit' ? meetingLostLine('time_limit') : failureLine(failure)
}

/** The meeting a `meeting_live` refusal names, to offer a way to it. */
function inTheWayOf(error: unknown): MeetingTrouble['inTheWay'] {
  if (!(error instanceof ApiError) || error.reason !== 'meeting_live') return null
  const { meeting_id: id, project_key: projectKey } = error.details
  return typeof id === 'string' && typeof projectKey === 'string'
    ? { id, project_key: projectKey }
    : null
}
