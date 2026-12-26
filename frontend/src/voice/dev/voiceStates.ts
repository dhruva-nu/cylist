/**
 * The app as it is, with a voice session that is driven by hand.
 *
 * Reached from `voice.html` on the development server and from nowhere else,
 * so none of it is in the build. The board, the cards and the sign-in are the
 * real ones, from whatever API the development server is pointed at; only the
 * session, the answer to "is voice on?" and what confirms a change are not.
 *
 * `?at=` is the page to open, and `?meeting=` which of the meetings in
 * `meetingStates.ts` there is to open there. The strip along the top has a button for each
 * state; `?strip=no` leaves it out, for a screenshot. The same states are on
 * `window.cylistVoice` for a script to call.
 */

import { API_BASE } from '../../api/http'
import { parseCommand } from '../commands'
import { connectVoiceServices } from '../services'
import type { VoiceFailure } from '../session'
import { fakeMeetingSession, fakeSession, type FakeMeetingSession } from '../testing/fakeSession'
import { meetingsAt } from './meetingStates'

const search = new URLSearchParams(window.location.search)
const at = search.get('at') ?? '/'

const session = fakeSession()
let meetingSession: FakeMeetingSession | null = null

connectVoiceServices({
  createSession: () => session,
  createMeetingSession: (options) => {
    const made = fakeMeetingSession(options)
    meetingSession = made
    // The microphone, as if the browser had been told once and for all.
    made.subscribe(() => {
      if (made.snapshot().phase !== 'connecting' || search.get('mic') === 'ask') return
      setTimeout(() => void made.allow(), 300)
    })
    return made
  },
  proposals: {
    confirm: () => later('confirmed'),
    cancel: () => later('cancelled'),
  },
})

function later<T>(answer: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(answer), 700))
}

const realFetch = window.fetch.bind(window)
const meetings = await meetingsAt(
  search.get('meeting') ?? 'none',
  /^\/p\/(\w+)/.exec(at)?.[1] ?? 'ATL',
)
window.fetch = (input, init) => {
  if (input === `${API_BASE}/voice`) {
    return Promise.resolve(Response.json({ enabled: search.get('voice') !== 'off' }))
  }
  if (typeof input === 'string' && input.startsWith(API_BASE)) {
    const body: unknown = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    const answer = meetings.respond(init?.method ?? 'GET', input.slice(API_BASE.length), body)
    if (answer) return Promise.resolve(answer)
  }
  return realFetch(input, init)
}

// The real project's socket knows nothing of these meetings, and while it is
// up nobody asks again. Without one, a meeting is polled.
if (search.has('meeting')) {
  window.WebSocket = class extends EventTarget {
    readyState = 0
    close() {}
  } as unknown as typeof WebSocket
}

/** Through `parseCommand`, as the real thing would come. */
function command(raw: unknown): void {
  const parsed = parseCommand(raw)
  if (!parsed) throw new Error(`Not a command: ${JSON.stringify(raw)}`)
  session.command(parsed)
}

/** Press the mic, as a person would: once to slide it out, and again to start. */
function start(): void {
  const mic = document.querySelector<HTMLElement>('[data-voice-dock] button')
  for (let press = 0; press < 2 && session.snapshot().phase === 'idle'; press++) mic?.click()
}

function live(): void {
  start()
  if (session.snapshot().phase === 'connecting') session.connect()
}

function fail(failure: VoiceFailure): void {
  live()
  session.fail(failure)
}

const card = search.get('card') ?? 'CYLIST-195'

const states: Record<string, () => void> = {
  off: () => session.stop(),
  connecting: start,
  listening: () => {
    live()
    session.become('listening', '')
  },
  hearing: () => {
    live()
    session.input = 0.6
    session.become('hearing', '')
  },
  thinking: () => {
    live()
    session.become('thinking', 'What’s blocked?')
    command({ type: 'lookup', label: `get_task ${card}` })
  },
  speaking: () => {
    live()
    session.output = 0.6
    session.become('speaking')
  },
  'look at the card': () =>
    command({ type: 'look', target: `card:${card}`, label: `${card} · log retention policy` }),
  'look away': () => command({ type: 'clear_look' }),
  'open the card': () => command({ type: 'open', kind: 'card', ref: card }),
  'ask to move': () =>
    command({
      type: 'propose',
      proposal_id: 'move',
      kind: 'move',
      card_ref: card,
      summary: `move ${card} to Done?`,
      confirm_label: 'Move to Done',
      fields: [{ label: 'Column', from: 'Review', to: 'Done' }],
    }),
  'ask to comment': () =>
    command({
      type: 'propose',
      proposal_id: 'comment',
      kind: 'comment',
      card_ref: card,
      summary: `add this comment to ${card}?`,
      confirm_label: 'Comment',
      fields: [{ label: 'Comment', to: 'Numbers sent.' }],
    }),
  'ask to create': () =>
    command({
      type: 'propose',
      proposal_id: 'create',
      kind: 'create_card',
      summary: 'create this card?',
      confirm_label: 'Create card',
      fields: [
        { label: 'Title', to: 'Runbook for a lost node' },
        { label: 'Column', to: 'Todo' },
        { label: 'Assignee', to: 'dnu' },
        { label: 'Due', to: 'Tue 29 Dec' },
      ],
    }),
  '5 minutes left': () => command({ type: 'notice', code: 'ending_soon' }),
  'no microphone': () => fail({ reason: 'microphone' }),
  unavailable: () => fail({ reason: 'unavailable' }),
  'connection lost': () => fail({ reason: 'connection-lost' }),
  'an hour up': () => fail({ reason: 'time-limit' }),
  silence: () => fail({ reason: 'silence' }),
  'moved away': () => fail({ reason: 'moved' }),
  'meeting: hearing': () => {
    if (!meetingSession) return
    meetingSession.input = 0.6
    meetingSession.become('hearing')
  },
  'meeting: thinking': () => meetingSession?.become('thinking'),
  'meeting: cut off': () => meetingSession?.fail({ reason: 'connection-lost' }),
  'meeting: 5 minutes left': () => meetingSession?.command({ type: 'notice', code: 'ending_soon' }),
  'meeting on': () => fail({ reason: 'meeting-live', title: 'Platform sync' }),
}

Object.assign(window, {
  cylistVoice: { states, session, command, meetings, meetingSession: () => meetingSession },
})

if (search.get('strip') !== 'no') {
  const strip = document.createElement('div')
  strip.style.cssText = 'position:fixed;inset:0 0 auto;z-index:200;display:flex;overflow-x:auto'
  for (const [name, show] of Object.entries(states)) {
    const button = document.createElement('button')
    button.textContent = name
    button.style.whiteSpace = 'nowrap'
    button.addEventListener('click', show)
    strip.append(button)
  }
  document.body.append(strip)
}

// The app reads its route from the address, so that has to be right first.
window.history.replaceState(null, '', at)
void import('../../main')
