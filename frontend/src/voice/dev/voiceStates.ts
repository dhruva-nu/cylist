/**
 * The app as it is, with a voice session that is driven by hand.
 *
 * Reached from `voice.html` on the development server and from nowhere else,
 * so none of it is in the build. The board, the cards and the sign-in are the
 * real ones, from whatever API the development server is pointed at; only the
 * session, the answer to "is voice on?" and what confirms a change are not.
 *
 * `?at=` is the page to open. The strip along the top has a button for each
 * state; `?strip=no` leaves it out, for a screenshot. The same states are on
 * `window.cylistVoice` for a script to call.
 */

import { API_BASE } from '../../api/http'
import { parseCommand } from '../commands'
import { connectVoiceServices } from '../services'
import type { VoiceFailure } from '../session'
import { fakeSession } from '../testing/fakeSession'

const session = fakeSession()

connectVoiceServices({
  createSession: () => session,
  createMeetingSession: () => session,
  proposals: {
    confirm: () => later('confirmed'),
    cancel: () => later('cancelled'),
  },
})

function later<T>(answer: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(answer), 700))
}

const realFetch = window.fetch.bind(window)
window.fetch = (input, init) => {
  if (input === `${API_BASE}/voice`) return Promise.resolve(Response.json({ enabled: true }))
  return realFetch(input, init)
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

const card = new URLSearchParams(window.location.search).get('card') ?? 'CYLIST-195'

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
  'meeting on': () => fail({ reason: 'meeting-live', title: 'Platform sync' }),
}

Object.assign(window, { cylistVoice: { states, session, command } })

const search = new URLSearchParams(window.location.search)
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
window.history.replaceState(null, '', search.get('at') ?? '/')
void import('../../main')
