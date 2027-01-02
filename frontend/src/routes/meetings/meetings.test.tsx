// @vitest-environment jsdom
/** The meeting screens in the app as it is: its routes, its frame, and voice over them. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider, createMemoryHistory, createRouter } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from '../../api/http'
import type { Meeting } from '../../api/meetingTypes'
import { queryKeys } from '../../api/queries'
import { Announcer } from '../../components/Announcer'
import { clearAnnouncement } from '../../components/announcements'
import { Toasts } from '../../components/Toasts'
import { router as app } from '../../router'
import { FakeWebSocket, mountPage, scrollIntoView } from '../../test/dom'
import { connectVoiceServices } from '../../voice/services'
import {
  fakeMeetingSession,
  fakeSession,
  type FakeMeetingSession,
} from '../../voice/testing/fakeSession'
import { FakeMeetings, PEOPLE, Refused, part } from './testing/fakeMeetings'

const EVERYTHING = ['tasks', 'comments']
let fake: FakeMeetings
let sessions: FakeMeetingSession[]
let answers: Record<string, unknown>
let client: QueryClient
let router: typeof app

const card = (id: string, reference: string, title: string) => ({
  id,
  reference,
  title,
  column_id: 'todo',
  status: 'active',
  next_due_date: null,
  finished_at: null,
  agent_session: null,
  assignee: PEOPLE.dnu,
})

beforeEach(() => {
  clearAnnouncement()
  FakeWebSocket.install()
  fake = new FakeMeetings()
  sessions = []
  connectVoiceServices({
    createSession: fakeSession,
    createMeetingSession: (options) => {
      const session = fakeMeetingSession(options)
      sessions.push(session)
      return session
    },
    proposals: { confirm: vi.fn(), cancel: vi.fn() },
  })
  const person = (who: { id: string }) => ({ ...who, is_agent: false, kind: 'team' })
  const empty = { items: [], next: null }
  lag.clear()
  answers = {
    '/me': { person: person(PEOPLE.dnu), scopes: [] },
    '/voice': { enabled: true },
    '/projects': empty,
    '/projects/ATL': { id: 'atl', key: 'ATL', name: 'Atlas' },
    '/projects/ATL/members': {
      members: [...Object.values(PEOPLE), { id: 'lena', name: 'Lena', colour: '#5c6b73' }].map(
        person,
      ),
    },
    '/projects/ATL/permissions': { mine: EVERYTHING, may_manage: false, roles: [] },
    '/projects/ATL/columns': {
      columns: [
        { id: 'todo', name: 'Todo', outcomes: [] },
        { id: 'done', name: 'Done', outcomes: [] },
      ],
    },
    '/projects/ATL/tasks': {
      columns: [
        {
          column_id: 'todo',
          total: 2,
          next: null,
          items: [
            card('task-35', 'ATL-35', 'Stripe webhooks'),
            card('task-41', 'ATL-41', 'Cut the ledger over'),
          ],
        },
        { column_id: 'done', total: 0, next: null, items: [] },
      ],
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const path = url.slice(API_BASE.length)
      const body: unknown = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
      const about = fake.respond(init?.method ?? 'GET', path, body)
      const [bare = ''] = path.split('?')
      if (about) return arriving(about, lag.get(bare) ?? 0, init?.signal)
      return Promise.resolve(
        bare in answers
          ? Response.json(answers[bare])
          : Response.json({ error: { code: 'not_found', message: 'Not here.' } }, { status: 404 }),
      )
    }),
  )
})

/** How long the answer to a read takes to come, in milliseconds. Forever, on a line that drops it. */
const lag = new Map<string, number>()
const LOST = Infinity

function arriving(answer: Response, ms: number, signal?: AbortSignal | null): Promise<Response> {
  if (ms === 0) return Promise.resolve(answer)
  return new Promise((resolve, reject) => {
    if (ms !== LOST) setTimeout(() => resolve(answer), ms)
    signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
  })
}

async function open(path: string): Promise<void> {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // The app's own routes, on a history of this test's own.
  router = createRouter({
    routeTree: app.routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
      <Announcer />
      <Toasts />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
  await waitFor(() => expect(screen.getByRole('main').textContent).not.toBe(''))
}

/** Read the meetings again, and draw what was read: the client tells of it a tick later. */
const nudge = () =>
  act(async () => {
    await client.invalidateQueries({ queryKey: queryKeys.allMeetings })
    await new Promise((resolve) => setTimeout(resolve))
  })
const button = (name: string | RegExp) => screen.findByRole('button', { name })
const press = async (name: string | RegExp) => userEvent.click(await button(name))
const absent = (name: string | RegExp) => expect(screen.queryByRole('button', { name })).toBeNull()
const session = () => sessions.at(-1) as FakeMeetingSession
const announced = () =>
  screen
    .getAllByRole('status')
    .map(({ textContent }) => textContent)
    .join()
/** The banner or toast that is up. The stack toasts stand in is an alert too, and may be empty. */
const alerted = () =>
  waitFor(() => {
    const text = screen
      .getAllByRole('alert')
      .map(({ textContent }) => textContent)
      .join('')
    expect(text).not.toBe('')
    return text
  })
const where = () => router.state.location.pathname

/** A paused meeting of this person's, resumed here. */
async function listenHere(): Promise<void> {
  fake.meetings.forEach((meeting) =>
    Object.assign(meeting, { phase: 'paused', pause_reason: 'pressed' }),
  )
  await open('/p/ATL/meetings/m1')
  await press('Resume')
  await act(() => session().allow())
  await button('Pause')
}

describe('the way in', () => {
  it('is in the tabs and the sidebar while voice is on', async () => {
    await open('/p/ATL/meetings')
    await waitFor(() =>
      expect(screen.getAllByRole('link', { name: 'Meetings' }).length).toBeGreaterThan(1),
    )
  })

  it('is nowhere while voice is off, and a meeting is still read at its address', async () => {
    answers['/voice'] = { enabled: false }
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.change(fake.say('It slips to Monday.'))
    await open('/p/ATL/meetings/m1')

    expect(await screen.findByText('It slips to Monday.')).toBeTruthy()
    const nav = screen.getByRole('navigation', { name: 'Project' })
    expect(within(nav).queryByRole('link', { name: 'Meetings' })).toBeNull()
    absent('Resume')
  })

  it('does not offer to start one while voice is off', async () => {
    answers['/voice'] = { enabled: false }
    await open('/p/ATL/meetings')
    expect(await screen.findByText('No meetings yet.')).toBeTruthy()
    absent('+ New meeting')
    act(() => router.history.push('/p/ATL/meetings/new'))
    expect(await screen.findByText(/a meeting can’t be started/)).toBeTruthy()
  })
})

describe('the list', () => {
  it('has the newest first, with its date, length, changes and questions', async () => {
    fake.meeting({ title: 'Retro', phase: 'ended', listened_ms: 180_000 })
    fake.meeting({
      title: 'Platform sync',
      phase: 'paused',
      change_count: 2,
      card_count: 1,
      open_question_count: 1,
    })
    await open('/p/ATL/meetings')

    await screen.findByText('Retro')
    const rows = screen
      .getAllByRole('listitem')
      .filter((row) => /Retro|Platform/.test(row.textContent ?? ''))
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Platform sync.*2 changes on 1 card.*1 question for you.*Paused$/),
      expect.stringMatching(/^RetroFri 18 Dec, .* · 3 min · No changes$/),
    ])
  })
})

describe('before', () => {
  it('offers the project’s name, and has only the starter here', async () => {
    await open('/p/ATL/meetings/new')
    const title = await screen.findByRole<HTMLInputElement>('textbox', { name: 'Meeting title' })
    await waitFor(() => expect(title.value).toBe('Atlas meeting'))
    expect((await button('dnu')).getAttribute('aria-pressed')).toBe('true')
    expect((await button('Aditi')).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByText(/It never speaks during the meeting\. Tell the room/)).toBeTruthy()
    expect(screen.getByText(/deleted after 90 days/)).toBeTruthy()
  })

  it('creates the meeting once the microphone is on, and goes to it', async () => {
    await open('/p/ATL/meetings/new')
    await press('Aditi')
    await press('Start listening')
    await button('Cancel')
    expect(fake.asked).not.toContain('POST /projects/ATL/meetings')

    await act(() => session().allow())
    await waitFor(() => expect(where()).toBe('/p/ATL/meetings/m1'))
    expect(fake.meetings[0]).toMatchObject({
      title: 'Atlas meeting',
      people: [PEOPLE.dnu, PEOPLE.aditi],
    })
    await waitFor(async () => expect(document.activeElement).toBe(await button('Pause')))
  })

  it('creates nothing when the microphone is refused', async () => {
    await open('/p/ATL/meetings/new')
    await press('Start listening')
    act(() => session().fail({ reason: 'microphone' }))

    expect(await alerted()).toMatch(/use the microphone\. Allow it/)
    expect(fake.meetings).toEqual([])
    await button('Start listening')
  })

  it('names the meeting in the way, and leads to it', async () => {
    fake.meeting({ title: 'Retro' })
    await open('/p/ATL/meetings/new')
    await press('Start listening')
    await act(() => session().allow())

    expect(await alerted()).toContain('‘Retro’ is still listening.')
    await userEvent.click(screen.getByRole('link', { name: 'Go to that meeting' }))
    await waitFor(() => expect(where()).toBe('/p/ATL/meetings/m1'))
  })

  it('is called off by leaving', async () => {
    await open('/p/ATL/meetings/new')
    await press('Start listening')
    act(() => router.history.push('/p/ATL/meetings'))
    await screen.findByText('No meetings yet.')
    expect(session().micOpen).toBe(false)
  })
})

describe('what was said', () => {
  it('has a time and no name, and what led to a change is marked', async () => {
    fake.meeting()
    fake.change(fake.say('Fine, it slips to Monday.', { heard_ms: 65_000 }), {
      quote: 'slips to Monday',
    })
    fake.say('Lunch?', { state: 'not_checked' })
    fake.say('Yes', { state: 'checking' })
    await open('/p/ATL/meetings/m1')

    const lines = await screen.findByRole('region', { name: /^What was said/ })
    expect(within(lines).getByText('1:05')).toBeTruthy()
    expect(within(lines).getByText('slips to Monday').tagName).toBe('MARK')
    expect(within(lines).getByText('Not checked')).toBeTruthy()
    expect(within(lines).getByText('Checking…')).toBeTruthy()
    for (const { name } of Object.values(PEOPLE)) expect(lines.textContent).not.toContain(name)
  })

  it('shows somebody else what comes, as it comes, and no way to run it', async () => {
    fake.meeting({ started_by: PEOPLE.aditi })
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText('Started by Aditi')).toBeTruthy()
    await screen.findByText('Nothing has been said yet.')
    fake.change(fake.say('It slips to Monday.'))
    await nudge()

    expect(await screen.findByText('It slips to Monday.')).toBeTruthy()
    await waitFor(() => expect(announced()).toContain('Changed: due date on ATL-41.'))
    absent('Pause')
    absent('Resume')
    absent('End meeting')
  })

  it('asks again by itself where there is no socket', async () => {
    fake.meeting({ started_by: PEOPLE.aditi })
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Nothing has been said yet.')
    fake.say('Hello.')
    expect(await screen.findByText('Hello.', {}, { timeout: 3_000 })).toBeTruthy()
  })

  it('lets an admin end one they did not start', async () => {
    answers['/projects/ATL/permissions'] = { mine: EVERYTHING, may_manage: true, roles: [] }
    fake.meeting({ started_by: PEOPLE.aditi })
    await open('/p/ATL/meetings/m1')
    await press('End meeting')
    absent('Pause')
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'End meeting' }),
    )
    expect(await screen.findByRole('radio', { name: 'Changes' })).toBeTruthy()
  })

  it('says when there is no such meeting', async () => {
    await open('/p/ATL/meetings/m7')
    expect(await screen.findByText(/doesn’t exist, or you can’t see it/)).toBeTruthy()
  })
})

describe('undo', () => {
  it('takes a new card back with what was done to it since, and the counts follow', async () => {
    fake.meeting({ phase: 'ended' })
    const line = fake.say('Rahul will take the load test.')
    const made = { task_id: 'new', task_reference: 'ATL-50', task_title: 'Load test' }
    fake.change(line, { ...made, is_new_card: true, parts: [part('assignee', { after: 'Rahul' })] })
    fake.change(line, made)
    fake.change(line)
    await open('/p/ATL/meetings/m1')

    expect(await screen.findByText('3 changes on 2 cards')).toBeTruthy()
    await press('Undo: new card ATL-50')
    expect(await screen.findByText('1 change on 1 card')).toBeTruthy()
    // It went with the card, and comes back only with the card.
    absent('Undo: due date on ATL-50')
    absent('Put back: due date on ATL-50')

    await press('Put back: new card ATL-50')
    expect(await screen.findByText('3 changes on 2 cards')).toBeTruthy()
  })

  it('shows and says why it was refused, and leaves the change standing', async () => {
    fake.meeting({ phase: 'ended' })
    const { id } = fake.change(fake.say('It slips.'))
    const why = 'Not undone. Aditi set the due date to 5 Jan since.'
    fake.refusals.set(
      `POST /meeting-changes/${id}/undo`,
      new Refused(409, 'conflict', why, 'changed_since'),
    )
    await open('/p/ATL/meetings/m1')
    await press('Undo: due date on ATL-41')

    expect(await alerted()).toBe(why)
    await waitFor(() => expect(announced()).toContain(why))
    expect(await screen.findByText('1 change on 1 card')).toBeTruthy()
    await button('Undo: due date on ATL-41')
  })

  it('is not offered to someone who could not have made the change', async () => {
    answers['/projects/ATL/permissions'] = { mine: ['comments'], may_manage: false, roles: [] }
    fake.meeting({ phase: 'ended' })
    const line = fake.say('It slips, and it is good.')
    fake.change(line)
    fake.change(line, { parts: [part('comment', { text: 'It is good.' })] })
    fake.ask(line)
    await open('/p/ATL/meetings/m1')

    await button('Undo: comment on ATL-41')
    absent('Undo: due date on ATL-41')
    absent('Not a task')
    expect(screen.getByText('Your role on this project can’t answer this.')).toBeTruthy()
  })

  it('is not offered on what was not changed, which says why', async () => {
    fake.meeting({ phase: 'ended' })
    fake.change(fake.say('Cancel it.'), { status: 'not_changed', reason: 'Not by voice.' })
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText('Not by voice.')).toBeTruthy()
    absent(/^Undo/)
  })
})

describe('a question', () => {
  it('makes the card of whoever is picked, and moves on to its Undo', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Someone should check the certificate.'), { due_date: '2026-12-22' })
    await open('/p/ATL/meetings/m1')
    expect(
      await screen.findByText('Add “Check the staging certificate”, due Tue 22 Dec?'),
    ).toBeTruthy()

    await press('Rahul')
    await button('Undo: new card ATL-99')
    expect(fake.changes[0]?.parts[0]?.after).toBe('Rahul')
    await waitFor(() =>
      expect(document.activeElement?.closest('[id^="meeting-question"]')).toBeTruthy(),
    )
  })

  it('does nothing for a name in the list of everybody else until it is confirmed', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Someone should.'))
    await open('/p/ATL/meetings/m1')
    await press('Someone else…')
    await userEvent.selectOptions(
      await screen.findByRole('combobox', { name: 'Someone else' }),
      'Lena',
    )
    expect(fake.changes).toEqual([])
    absent('Aditi K')

    fake.refusals.clear()
    await press('Add the card')
    await waitFor(() => expect(fake.asked).toContain('POST /meeting-questions/q3/answer'))
  })

  it('is left out as not a task, and asked again', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Someone should.'))
    await open('/p/ATL/meetings/m1')
    await press('Not a task')
    expect(await screen.findByText('Left out')).toBeTruthy()
    expect(fake.changes).toEqual([])
    await press(/^Change:/)
    await button('Not a task')
  })

  it('tells the second to answer who was first', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const asked = fake.ask(fake.say('Someone should.'))
    await open('/p/ATL/meetings/m1')
    await button('Rahul')
    Object.assign(asked, { status: 'answered', answer: 'Rahul', answered_by: PEOPLE.aditi })
    await press('dnu')

    expect(await alerted()).toBe('Already answered by Aditi: Rahul.')
    expect(await screen.findByText('Answered by Aditi: Rahul.')).toBeTruthy()
  })

  it('offers the cards it might be about, and says what would be written', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Move it to Monday.'), {
      kind: 'card',
      text: 'Which card is this about?',
      title: null,
      cards: [{ id: 'task-35', reference: 'ATL-35', title: 'Stripe webhooks' }],
      parts: [part('due_date', { after: '2026-12-21' })],
    })
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText('Mon 21 Dec')).toBeTruthy()
    const answers = within(await screen.findByRole('group', { name: 'Answers' }))
    answers.getByRole('button', { name: 'None of these' })
    await userEvent.click(answers.getByRole('button', { name: /ATL-35/ }))
    await button('Undo: due date on ATL-35')
  })

  it('sends an agent’s answer only on Send, which cannot be undone', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Yes, page ops.'), {
      kind: 'agent',
      text: 'Tell the agent: page #ops?',
      title: null,
      cards: [{ id: 'task-35', reference: 'ATL-35', title: 'Stripe webhooks' }],
    })
    await open('/p/ATL/meetings/m1')
    await button('Not now')
    expect(fake.asked.some((request) => request.endsWith('/answer'))).toBe(false)
    await press('Send')
    expect(await screen.findByText(/Sent to the agent by dnu\. It can’t be undone\./)).toBeTruthy()
    absent(/^Undo/)
  })

  it('offers no Change to someone who could not have answered', async () => {
    answers['/projects/ATL/permissions'] = { mine: ['comments'], may_manage: false, roles: [] }
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const line = fake.say('Move it, and say so.')
    const left = { status: 'left_out', kind: 'card', title: null } as const
    fake.ask(line, { ...left, text: 'Move which?', parts: [part('due_date')] })
    fake.ask(line, { ...left, text: 'Say it where?', parts: [part('comment')] })
    await open('/p/ATL/meetings/m1')
    await button('Change: Say it where?')
    absent('Change: Move which?')
  })

  it('that was settled later names nobody, offers nothing, and leads to the change', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const asked = fake.ask(fake.say('Someone should check the certificate.'))
    const change = fake.change(fake.say('Rahul will.'), { is_new_card: true })
    Object.assign(asked, { status: 'settled', answer: 'Rahul', change_id: change.id })
    await open('/p/ATL/meetings/m1')

    expect(await screen.findByText(/Settled by what was said later: Rahul\./)).toBeTruthy()
    expect(screen.queryByText(/^Answered/)).toBeNull()
    absent(/^Change:/)
    absent('Not a task')
    await press('Show the change')
    expect(document.activeElement?.id).toBe(`meeting-change-${change.id}`)
  })

  it('that was settled by what the card already said has no change to show', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Which one?'), { status: 'settled', answer: 'ATL-41' })
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText(/Settled by what was said later: ATL-41\./)).toBeTruthy()
    absent('Show the change')
  })

  it('that the same line went on to settle still shows what was changed', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const line = fake.say('Someone should check it. Rahul will.')
    const asked = fake.ask(line, { status: 'settled', answer: 'Rahul' })
    const change = fake.change(line, { question_id: asked.id })
    asked.change_id = change.id
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText(/Settled by what was said later/)).toBeTruthy()
    expect(await button('Undo: due date on ATL-41')).toBeTruthy()
  })

  it('gives way to the better one asked instead', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const old = fake.ask(fake.say('Someone should.'))
    const better = fake.ask(fake.say('The certificate, I mean.'), { title: 'Check it' })
    Object.assign(old, { status: 'settled', replaced_by: better.id })
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText('Add “Check it”?')).toBeTruthy()
    expect(document.querySelectorAll('[id^="meeting-question"]')).toHaveLength(1)
  })

  it('is still asked while it is open, whatever has been asked since', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const better = fake.ask(fake.say('The certificate, I mean.'), { title: 'Check it' })
    fake.ask(fake.say('Someone should.'), { replaced_by: better.id })
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Add “Check it”?')
    expect(document.querySelectorAll('[id^="meeting-question"]')).toHaveLength(2)
  })

  it('stays in the recap, settled, when it was open there', async () => {
    fake.meeting({ phase: 'ended' })
    const asked = fake.ask(fake.say('Someone should.'))
    const change = fake.change(fake.say('Rahul will.'), { is_new_card: true })
    await open('/p/ATL/meetings/m1')
    await button('Not a task')
    Object.assign(asked, { status: 'settled', answer: 'Rahul', change_id: change.id })
    await nudge()
    expect(await screen.findByText(/Settled by what was said later/)).toBeTruthy()
  })

  it('is counted by the button that leads to the first', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    fake.ask(fake.say('Someone should.'))
    fake.ask(fake.say('And someone should do that.'))
    await open('/p/ATL/meetings/m1')
    scrollIntoView.mockClear()
    await press('2 questions for you')
    expect(document.activeElement?.closest('[id]')?.id).toBe('meeting-question-q3')
  })
})

describe('the card that has just changed', () => {
  const ringed = () => document.querySelector('[data-voice-looking]')?.textContent

  it('is outlined, and no other is when that change is undone', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const line = fake.say('Two things.')
    fake.change(line)
    await open('/p/ATL/meetings/m1')
    await button('Undo: due date on ATL-41')
    expect(ringed()).toBeUndefined()

    const webhooks = { task_id: 'task-35', task_reference: 'ATL-35', task_title: 'Stripe webhooks' }
    fake.change(line, webhooks)
    await nudge()
    await waitFor(() => expect(ringed()).toContain('Stripe webhooks'))
    await waitFor(() => expect(ringed()).toBeUndefined(), SOON)

    await press('Undo: due date on ATL-35')
    await button('Put back: due date on ATL-35')
    expect(ringed()).toBeUndefined()
  })
})

describe('pausing, resuming and ending', () => {
  it.each([
    ['connection_lost', 'Connection lost. Nothing is being heard.'],
    ['time_limit', 'Listening stopped after an hour.'],
  ] as const)('says why it is paused: %s', async (pause_reason, line) => {
    fake.meeting({ phase: 'paused', pause_reason })
    await open('/p/ATL/meetings/m1')
    expect(await alerted()).toBe(line)
    expect(screen.getByText('Paused, not listening')).toBeTruthy()
    await button('Resume')
  })

  it('goes on with the same meeting, and lets go of the microphone on Pause', async () => {
    fake.meeting()
    fake.say('Before the pause.')
    await listenHere()
    expect(fake.meetings).toHaveLength(1)
    expect(screen.getByText('Before the pause.')).toBeTruthy()

    await press('Pause')
    expect(session().micOpen).toBe(false)
    await button('Resume')
    expect(fake.meetings[0]?.phase).toBe('paused')
  })

  it('keeps everything shown when it is cut off, and offers Resume', async () => {
    fake.meeting()
    fake.change(fake.say('It slips.'))
    await listenHere()
    act(() => session().fail({ reason: 'connection-lost' }))

    expect(await alerted()).toBe('Connection lost. Nothing is being heard.')
    expect(screen.getByText('It slips.')).toBeTruthy()
    await button('Undo: due date on ATL-41')
    await press('Resume')
    await act(() => session().allow())
    await button('Pause')
  })

  it('warns five minutes before the hour is up', async () => {
    fake.meeting()
    await listenHere()
    act(() => session().command({ type: 'notice', code: 'ending_soon' }))
    expect(
      await screen.findByText('Voice stops in 5 minutes.', { selector: 'p:not([role])' }),
    ).toBeTruthy()
  })

  it('turns the microphone off when an admin ends it', async () => {
    fake.meeting()
    await listenHere()
    Object.assign(fake.meetings[0] ?? {}, { phase: 'ended' })
    await nudge()
    await waitFor(() => expect(session().micOpen).toBe(false))
    expect(await screen.findByRole('radio', { name: 'Transcript' })).toBeTruthy()
  })

  it('goes from a change to the line it was heard in', async () => {
    fake.meeting({ phase: 'ended' })
    fake.change(fake.say('It slips.', { heard_ms: 65_000 }))
    await open('/p/ATL/meetings/m1')
    await press('Heard at 1:05')
    await waitFor(() => expect(document.activeElement?.id).toBe('meeting-line-l2'))
  })

  it('keeps the changes when the transcript has been deleted', async () => {
    fake.meeting({ phase: 'ended', transcript_deleted_at: '2027-03-18T00:00:00Z' })
    const change = fake.change(fake.say('It slips.', { heard_ms: 65_000 }))
    Object.assign(change, { line_id: null, quote: null })
    fake.lines.length = 0
    await open('/p/ATL/meetings/m1')
    expect(await screen.findByText('Heard at 1:05')).toBeTruthy()
    absent('Heard at 1:05')
    await userEvent.click(screen.getByRole('radio', { name: 'Transcript' }))
    expect(await screen.findByText(/^The transcript was deleted/)).toBeTruthy()
  })

  it('is deleted only after asking', async () => {
    fake.meeting({ phase: 'ended' })
    await open('/p/ATL/meetings/m1')
    await press('Delete')
    expect(fake.meetings).toHaveLength(1)
    await press('Delete meeting')
    await waitFor(() => expect(where()).toBe('/p/ATL/meetings'))
    expect(fake.meetings).toHaveLength(0)
  })
})

/** Nobody is looking at the tab, as when the meeting is minuted in another window. */
function hide(): void {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
}
/** The socket is up, and what it made the page read again has been read. */
async function socketUp(): Promise<void> {
  act(() => FakeWebSocket.latest.receive({ type: 'ready' }))
  await act(() => new Promise((resolve) => setTimeout(resolve, 400)))
}
const SOON = { timeout: 4_000 }
const LATER = { timeout: 6_000 }

describe('a microphone nobody here is watching', () => {
  it.each([
    ['paused', { phase: 'paused', pause_reason: 'pressed' }],
    ['ended', { phase: 'ended' }],
  ] as const)('goes off in a hidden tab when the meeting is %s elsewhere', async (_how, now) => {
    fake.meeting()
    await listenHere()
    await socketUp()
    hide()
    Object.assign(fake.meetings[0] ?? {}, now)
    await waitFor(() => expect(session().micOpen).toBe(false), SOON)
  })

  /** Have the next read of the meeting fail, by `ask` or by itself, and only that one. */
  async function failOnce(ask: () => void = () => undefined): Promise<void> {
    const read = 'GET /meetings/m1'
    const reads = () => fake.asked.filter((request) => request === read).length
    const before = reads()
    fake.refusals.set(read, new Refused(502, 'bad_gateway', 'Bad gateway'))
    act(ask)
    await waitFor(() => expect(reads()).toBe(before + 1), SOON)
    fake.refusals.delete(read)
  }
  const pausedElsewhere = () =>
    Object.assign(fake.meetings[0] ?? {}, { phase: 'paused', pause_reason: 'pressed' })

  it('goes off in a hidden tab though one of its own reads failed first', async () => {
    fake.meeting()
    await listenHere()
    await socketUp()
    hide()
    await failOnce()
    pausedElsewhere()
    await waitFor(() => expect(session().micOpen).toBe(false), LATER)
  }, 15_000)

  it('goes off though the read that failed was the page’s, just before it was hidden', async () => {
    fake.meeting()
    await listenHere()
    await socketUp()
    await failOnce(() => void client.refetchQueries({ queryKey: queryKeys.meeting('m1') }))
    hide()
    pausedElsewhere()
    await waitFor(() => expect(session().micOpen).toBe(false), LATER)
  }, 15_000)

  it('goes off though the browser was offline for a while, all of it hidden', async () => {
    fake.meeting()
    await listenHere()
    await socketUp()
    hide()
    act(() => void window.dispatchEvent(new Event('offline')))
    await act(() => new Promise((resolve) => setTimeout(resolve, 3_000)))
    act(() => void window.dispatchEvent(new Event('online')))
    pausedElsewhere()
    await waitFor(() => expect(session().micOpen).toBe(false), LATER)
  }, 15_000)

  it('goes off when the person is taken off the project, with the socket up', async () => {
    fake.meeting()
    await listenHere()
    await socketUp()
    fake.meetings.length = 0
    await waitFor(() => expect(session().micOpen).toBe(false), SOON)
  })

  it.each([
    ['voice is turned off', () => client.setQueryData(queryKeys.voice, { enabled: false })],
    ['they sign out', () => client.setQueryData(queryKeys.identity, { person: null, scopes: [] })],
  ])('goes off when %s', async (_why, turn) => {
    fake.meeting()
    await listenHere()
    act(() => void turn())
    await waitFor(() => expect(session().micOpen).toBe(false))
  })
})

describe('a read that fails once', () => {
  const read = 'GET /meetings/m1'
  const blip = () => fake.refusals.set(read, new Refused(502, 'bad_gateway', 'Bad gateway'))
  const over = () => fake.refusals.delete(read)

  it('does not keep the page from opening', async () => {
    fake.meeting({ started_by: PEOPLE.aditi })
    blip()
    await open('/p/ATL/meetings/m1')
    await waitFor(() => expect(fake.asked).toContain(read))
    over()
    expect(await screen.findByText('Listening', {}, SOON)).toBeTruthy()
  })

  it('does not lose what the socket told of', async () => {
    fake.meeting({ started_by: PEOPLE.aditi })
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Listening')
    await socketUp()
    Object.assign(fake.meetings[0] ?? {}, { phase: 'paused', pause_reason: 'pressed' })
    blip()
    await nudge()
    over()
    expect(await screen.findByText('Paused, not listening', {}, SOON)).toBeTruthy()
  })
})

describe('a line that loses things', () => {
  const RECORD = ['/meetings/m1/lines', '/meetings/m1/changes', '/meetings/m1/questions']
  const reads = (path: string) => fake.asked.filter((request) => request === `GET ${path}`).length
  const wait = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)))
  const told = () =>
    act(() =>
      FakeWebSocket.latest.receive({ type: 'meeting.changed', meeting_id: 'm1', at: 'now' }),
    )
  async function reading(given: Partial<Meeting> = {}): Promise<void> {
    fake.meeting({ started_by: PEOPLE.aditi, ...given })
    fake.say('Okay, is everyone here?')
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Okay, is everyone here?')
    await socketUp()
  }

  it('shows what one read never brought, soon, with nothing more said', async () => {
    await reading()
    const line = fake.say('It slips.')
    fake.change(line)
    fake.ask(line)
    RECORD.forEach((path) => lag.set(path, LOST))
    told()
    await wait(100)
    lag.clear()
    expect(await screen.findByText('It slips.', {}, { timeout: 9_000 })).toBeTruthy()
    expect(await button('Undo: due date on ATL-41')).toBeTruthy()
    expect(await button('Not a task')).toBeTruthy()
  }, 15_000)

  it('turns a microphone off though the read that would have said so never came', async () => {
    fake.meeting()
    await listenHere()
    await socketUp()
    hide()
    lag.set('/meetings/m1', LOST)
    const before = reads('/meetings/m1')
    await waitFor(() => expect(reads('/meetings/m1')).toBe(before + 1), SOON)
    lag.clear()
    Object.assign(fake.meetings[0] ?? {}, { phase: 'paused', pause_reason: 'pressed' })
    await waitFor(() => expect(session().micOpen).toBe(false), { timeout: 9_000 })
  }, 20_000)

  it('asks again after a failure, unhurried, until it has it, though the meeting is over', async () => {
    await reading({ phase: 'paused', pause_reason: 'pressed' })
    RECORD.forEach((path) =>
      fake.refusals.set(`GET ${path}`, new Refused(502, 'bad_gateway', 'Bad gateway')),
    )
    fake.say('One last thing.')
    Object.assign(fake.meetings[0] ?? {}, { phase: 'ended' })
    fake.asked.length = 0
    told()
    await wait(6_000)
    // One for the nudge, one for the new phase, and one every 2.5 seconds.
    RECORD.forEach((path) => expect(reads(path)).toBeLessThanOrEqual(4))
    RECORD.forEach((path) => expect(reads(path)).toBeGreaterThanOrEqual(3))
    expect(screen.queryByText('Bad gateway')).toBeNull()

    fake.refusals.clear()
    await userEvent.click(screen.getByRole('radio', { name: 'Transcript' }))
    expect(await screen.findByText('One last thing.', {}, SOON)).toBeTruthy()
    await wait(300)
    fake.asked.length = 0
    await wait(3_500)
    expect(fake.asked).toEqual([])
  }, 25_000)

  it('is told of more before a slow read is done, and finishes it, then reads once more', async () => {
    await reading()
    fake.say('It slips.')
    const [lines = ''] = RECORD
    lag.set(lines, 700)
    fake.asked.length = 0
    for (let nudge = 0; nudge < 6; nudge += 1) {
      told()
      await wait(200)
    }
    // Still being told, every 200 ms, and it is there.
    expect(screen.getByText('It slips.')).toBeTruthy()
    fake.say('And the last of it.')
    told()
    expect(await screen.findByText('And the last of it.', {}, SOON)).toBeTruthy()
    expect(reads(lines)).toBeLessThanOrEqual(4)
  }, 15_000)

  it('does not take away what is read for one failure, nor say so', async () => {
    await reading()
    fake.refusals.set(`GET ${RECORD[0]}`, new Refused(502, 'bad_gateway', 'Bad gateway'))
    told()
    await wait(100)
    expect(screen.getByText('Okay, is everyone here?')).toBeTruthy()
    expect(screen.queryByText('Bad gateway')).toBeNull()
  })
})

describe('without a socket', () => {
  it('still shows what was heard last, after the end', async () => {
    fake.meeting({ started_by: PEOPLE.aditi })
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Nothing has been said yet.')
    Object.assign(fake.meetings[0] ?? {}, { phase: 'ended' })
    await screen.findByRole('radio', { name: 'Changes' }, SOON)
    fake.change(fake.say('One last thing, it slips.'))
    expect(await screen.findByText('1 change on 1 card', {}, SOON)).toBeTruthy()
    expect(await screen.findByText('Cut the ledger over')).toBeTruthy()
  }, 10_000)

  it('sees a paused meeting go on again', async () => {
    fake.meeting({ started_by: PEOPLE.aditi, phase: 'paused', pause_reason: 'pressed' })
    await open('/p/ATL/meetings/m1')
    await screen.findByText('Paused, not listening')
    Object.assign(fake.meetings[0] ?? {}, { phase: 'live', pause_reason: null })
    expect(await screen.findByText('Listening', {}, SOON)).toBeTruthy()
  })
})

describe('trouble that is over', () => {
  /** Two meetings: `m1` held here, and `m2`, which cannot be resumed meanwhile. */
  async function refusedByAnother(): Promise<void> {
    fake.meeting()
    await listenHere()
    fake.meeting({ title: 'Retro', phase: 'paused', pause_reason: 'pressed' })
    act(() => router.history.push('/p/ATL/meetings/m2'))
    await press('Resume')
    expect(await alerted()).toContain('Platform sync')
  }

  /** On the screen, and not in the region that says it to a screen reader. */
  const shown = (text: string | RegExp) => screen.queryByText(text, { ignore: '.visually-hidden' })

  it('does not follow anybody off the page as a bar about the wrong meeting', async () => {
    await refusedByAnother()
    act(() => router.history.push('/p/ATL/meetings'))
    await screen.findByText('Retro')
    const bar = await screen.findByRole('region', { name: 'Meeting' })
    await userEvent.click(within(bar).getByRole('button', { name: 'Pause' }))
    await screen.findByRole('region', { name: 'Voice' })
    expect(screen.queryByRole('region', { name: 'Meeting' })).toBeNull()
  })

  it('goes when the meeting in the way stops', async () => {
    await refusedByAnother()
    await userEvent.click(
      within(await screen.findByRole('region', { name: 'Meeting' })).getByRole('button', {
        name: 'Pause',
      }),
    )
    await waitFor(() => expect(shown(/Platform sync.* is still listening/)).toBeNull())
  })

  it('goes when the meeting in the way, in another tab, stops', async () => {
    fake.meeting({ phase: 'paused', pause_reason: 'pressed' })
    const other = fake.meeting({ title: 'Retro' })
    await open('/p/ATL/meetings/m1')
    await press('Resume')
    await act(() => session().allow())
    expect(await alerted()).toContain('Retro')
    Object.assign(other, { phase: 'ended' })
    await waitFor(() => expect(shown(/is still listening/)).toBeNull(), SOON)
  })

  it('goes when the meeting is seen being listened to again', async () => {
    fake.meeting()
    await listenHere()
    act(() => router.history.push('/p/ATL/meetings'))
    await screen.findByRole('region', { name: 'Meeting' })
    act(() => session().fail({ reason: 'connection-lost' }))
    const lost = 'Connection lost. Nothing is being heard.'
    await waitFor(() => expect(shown(lost)).toBeTruthy())
    Object.assign(fake.meetings[0] ?? {}, { phase: 'paused', pause_reason: 'connection_lost' })
    await nudge()
    expect(shown(lost)).toBeTruthy()
    Object.assign(fake.meetings[0] ?? {}, { phase: 'live', pause_reason: null })
    await nudge()
    await waitFor(() => expect(shown(lost)).toBeNull())
  })
})

describe('away from its page', () => {
  it('gives the corner to the board’s voice once that is on', async () => {
    fake.meeting()
    await listenHere()
    act(() => router.history.push('/p/ATL/meetings'))
    await screen.findByRole('region', { name: 'Meeting' })
    act(() => session().fail({ reason: 'connection-lost' }))
    await screen.findByRole('region', { name: 'Meeting' })
    await userEvent.keyboard('{Control>}.{/Control}')
    expect(await button('End voice session')).toBeTruthy()
  })

  it('goes on listening, says so everywhere, and can be paused there', async () => {
    fake.meeting()
    await listenHere()
    act(() => router.history.push('/p/ATL/meetings'))

    const bar = within(await screen.findByRole('region', { name: 'Meeting' }))
    expect(bar.getByText('Platform sync')).toBeTruthy()
    expect(session().micOpen).toBe(true)
    expect(screen.queryByRole('region', { name: 'Voice' })).toBeNull()

    await userEvent.click(bar.getByRole('button', { name: 'Pause' }))
    expect(session().micOpen).toBe(false)
    await screen.findByRole('region', { name: 'Voice' })
  })

  it('refuses the board’s voice, and names the meeting', async () => {
    fake.meeting()
    await listenHere()
    await userEvent.keyboard('{Control>}.{/Control}')
    expect(await alerted()).toContain('Platform sync')
    expect(session().micOpen).toBe(true)
  })

  it('says it was cut off until that is read or dismissed', async () => {
    fake.meeting()
    await listenHere()
    act(() => router.history.push('/p/ATL/meetings'))
    await screen.findByRole('region', { name: 'Meeting' })
    act(() => session().fail({ reason: 'connection-lost' }))

    const bar = within(screen.getByRole('region', { name: 'Meeting' }))
    expect(bar.getByText('Connection lost. Nothing is being heard.')).toBeTruthy()
    await userEvent.click(bar.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('region', { name: 'Meeting' })).toBeNull()
  })

  it('has the browser ask before the tab is closed, and only while it listens', async () => {
    fake.meeting()
    await listenHere()
    const leave = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
    expect(leave()).toBe(true)
    await press('Pause')
    await button('Resume')
    expect(leave()).toBe(false)
  })
})
