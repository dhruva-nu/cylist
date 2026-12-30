// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from '../api/http'
import { closePlanner } from '../components/today/planner'
import { router } from '../router'
import { FakeWebSocket, mountPage } from '../test/dom'
import type { OpenTarget, Proposal, ProposalOutcome } from './commands'
import { connectVoiceServices } from './services'
import { fakeSession, type FakeSession } from './testing/fakeSession'

/** The app itself, with its own routes: what is asked for has to be where it says. */

const ME = { id: 'me', name: 'Dhruva N', title: '', colour: '#1D7D46' }
const RAHUL = { id: 'rahul', name: 'Rahul S', title: '', colour: '#1D7D46' }
const COLUMN = { id: 'todo', name: 'Todo', position: 0, outcomes: [], sub_statuses: [] }

const card = (number: number, title: string, more: object = {}) => ({
  id: `card-${number}`,
  number,
  reference: `ATL-${number}`,
  parent_id: null,
  column_id: 'todo',
  title,
  type: 'feature',
  priority: 'p3',
  status: 'active',
  assignee: ME,
  due_date: null,
  finished_at: null,
  goal_id: null,
  template_id: null,
  sub_statuses: [],
  column_due_dates: [],
  waiting_on: [],
  subtask_assignees: [],
  tags: [],
  subtask_count: 0,
  checklist: [],
  pr_refs: [],
  agent_session: null,
  ...more,
})

const AGENT = {
  state: 'working',
  count: 1,
  reason: null,
  client_name: null,
  note: 'Running the tests',
  since: '2026-12-25T10:00:00Z',
  last_seen_at: '2026-12-25T10:00:00Z',
  prompt: null,
}

const CARDS = [
  card(1, 'Scrape interval'),
  card(2, 'Log shipping', { status: 'blocked', assignee: RAHUL }),
  card(3, 'Index rebuild', { agent_session: AGENT }),
]

const DOC = {
  id: '01a2c5ee-860d-7150-95c2-39776d638887',
  project_id: 'atl',
  topic_id: 'apis',
  topic_name: 'APIs',
  section: 'engineering',
  title: 'webhooks.md',
  position: 0,
  author: null,
  created_at: '2026-12-25T10:00:00Z',
  updated_at: '2026-12-25T10:00:00Z',
  body: '## Signing\n\nHMAC.\n\n## Retries\n\nFive times.',
}

const empty = { items: [], next: null }
const ANSWERS: Record<string, unknown> = {
  '/me': { person: ME, scopes: [] },
  '/voice': { enabled: true, live: null },
  '/projects/ATL/columns': { columns: [COLUMN] },
  '/projects/ATL/members': { members: [ME, RAHUL] },
  '/projects/ATL/templates': empty,
  '/projects/ATL/goals': empty,
  '/projects/ATL/docs': { sections: [], doc_count: 1 },
  [`/docs/${DOC.id}`]: DOC,
  '/projects/ATL/tasks': {
    columns: [{ column_id: 'todo', total: CARDS.length, next: null, items: CARDS }],
  },
}

let session: FakeSession
let asked: string[]
const cancel = vi.fn<(id: string) => Promise<ProposalOutcome>>()

beforeEach(() => {
  asked = []
  cancel.mockReset().mockResolvedValue('cancelled')
  closePlanner()
  session = fakeSession()
  connectVoiceServices({
    createSession: () => session,
    createMeetingSession: () => session,
    proposals: { confirm: vi.fn(), cancel },
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const path = url.slice(API_BASE.length)
      asked.push(`${init?.method ?? 'GET'} ${path}`)
      const answer = ANSWERS[path.split('?')[0] ?? '']
      return Promise.resolve(
        answer
          ? Response.json(answer)
          : Response.json({ error: { code: 'not_found', message: 'Not here.' } }, { status: 404 }),
      )
    }),
  )
  FakeWebSocket.install()
})

/** The app, on a page, with a session on. */
async function speakTo(path = '/p/ATL/goals') {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
  // The router is the app's own one, so it starts from where the last test left it.
  act(() => router.history.push(path))
  await waitFor(() => expect(router.state.resolvedLocation?.href).toBe(path))
  await screen.findByRole('region', { name: 'Voice' })
  await userEvent.keyboard('{Control>}.{/Control}')
  act(() => session.connect())
}

const open = (target: OpenTarget) => act(() => session.command({ type: 'open', open: target }))
const address = () => router.state.location.href
const cardOnBoard = (title: string) => screen.queryByText(title)

describe('what the voice opens', () => {
  it.each<[OpenTarget, string]>([
    [{ kind: 'board', projectKey: 'HWL', status: null, board: null }, '/p/HWL/board'],
    [{ kind: 'goal', ref: 'ATL-G1' }, '/p/ATL/goals/ATL-G1'],
    [{ kind: 'area', projectKey: 'ATL', area: 'vault' }, '/p/ATL/vault'],
    [{ kind: 'area', projectKey: 'ATL', area: 'agents' }, '/p/ATL/agents'],
    [{ kind: 'area', projectKey: 'ATL', area: 'meetings' }, '/p/ATL/meetings'],
  ])('goes to %o', async (target, there) => {
    await speakTo()
    open(target)
    await waitFor(() => expect(address()).toBe(there))
    expect(asked.filter((request) => !request.startsWith('GET'))).toEqual([])
  })

  it('stays where it is for a page there is none of', async () => {
    await speakTo()
    open({ kind: 'area', projectKey: 'ATL', area: '../../admin' })
    expect(address()).toBe('/p/ATL/goals')
  })

  it('shows everybody’s blocked cards, on a board that is already open', async () => {
    await speakTo('/p/ATL/board')
    await screen.findByText('Scrape interval')
    expect(cardOnBoard('Log shipping')).toBeNull()

    open({ kind: 'board', projectKey: 'ATL', status: 'blocked', board: 'general' })

    await screen.findByText('Log shipping')
    expect(cardOnBoard('Scrape interval')).toBeNull()

    // Back is the way back to the board as it was.
    act(() => router.history.back())
    await screen.findByText('Scrape interval')
    expect(cardOnBoard('Log shipping')).toBeNull()
  })

  it('lets go of what was searched for on the board, which would hide them', async () => {
    await speakTo('/p/ATL/board')
    await screen.findByText('Scrape interval')
    await userEvent.type(screen.getByLabelText('Search tasks'), 'scrape')

    open({ kind: 'board', projectKey: 'ATL', status: 'blocked', board: 'general' })

    await screen.findByText('Log shipping')
    expect(screen.getByLabelText<HTMLInputElement>('Search tasks').value).toBe('')

    // Asked again, of a board that has been searched since.
    await userEvent.type(screen.getByLabelText('Search tasks'), 'scrape')
    await waitFor(() => expect(cardOnBoard('Log shipping')).toBeNull())
    open({ kind: 'board', projectKey: 'ATL', status: 'blocked', board: 'general' })
    await screen.findByText('Log shipping')
  })

  it('opens the board of the template its cards have, whichever was looked at last', async () => {
    const { '/projects/ATL/tasks': tasks, '/projects/ATL/templates': templates } = ANSWERS
    const bug = { id: 'bug-id', name: 'Bug', allowed_column_ids: [], stages: [] }
    const loop = card(9, 'Login loop', { status: 'blocked', template_id: 'bug-id' })
    ANSWERS['/projects/ATL/templates'] = { items: [bug], next: null }
    ANSWERS['/projects/ATL/tasks'] = {
      columns: [{ column_id: 'todo', total: 4, next: null, items: [...CARDS, loop] }],
    }
    try {
      await speakTo('/p/ATL/board')
      await screen.findByText('Scrape interval')
      open({ kind: 'board', projectKey: 'ATL', status: 'blocked', board: 'bug-id' })
      await screen.findByText('Login loop')
      expect(cardOnBoard('Log shipping')).toBeNull()
      open({ kind: 'board', projectKey: 'ATL', status: 'blocked', board: 'general' })
      await screen.findByText('Log shipping')
    } finally {
      ANSWERS['/projects/ATL/tasks'] = tasks
      ANSWERS['/projects/ATL/templates'] = templates
    }
  })

  it('opens Today over the board of the project it is of', async () => {
    await speakTo('/')
    open({ kind: 'today', projectKey: 'ATL' })
    expect(await screen.findByRole('dialog', { name: 'Today' })).toBeTruthy()
    expect(address()).toBe('/p/ATL/board')
  })

  it('opens the report on the day asked for, and puts it away for the next thing', async () => {
    await speakTo()
    open({ kind: 'report', projectKey: 'ATL', day: '2026-12-24' })
    const report = await screen.findByRole('dialog', { name: 'Day report' })
    expect(within(report).getByDisplayValue('2026-12-24')).toBeTruthy()
    expect(address()).toBe('/p/ATL/goals')

    open({ kind: 'today', projectKey: 'ATL' })
    await screen.findByRole('dialog', { name: 'Today' })
    expect(screen.queryByRole('dialog', { name: 'Day report' })).toBeNull()

    open({ kind: 'goal', ref: 'ATL-G1' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('opens the doc an answer came from, at its section, and looks at it', async () => {
    const target = {
      kind: 'doc',
      projectKey: 'ATL',
      docId: DOC.id,
      section: 'Retries',
    } as const
    const marked = (heading: string) => screen.getByRole('heading', { name: heading }).className
    await speakTo()
    open(target)
    const retries = await screen.findByRole('heading', { name: 'Retries' })
    expect(address()).toBe(`/p/ATL/docs?doc=${DOC.id}&section=Retries`)
    await waitFor(() => expect(retries.className).not.toBe(''))
    expect(marked('Signing')).toBe('')

    act(() => session.command({ type: 'look', target: `doc:${DOC.id}`, label: 'webhooks' }))
    await waitFor(() => expect(retries.closest('[data-voice-looking]')).toBeTruthy())

    // Another section of the same doc: the mark moves.
    open({ ...target, section: 'Signing' })
    await waitFor(() => expect(marked('Signing')).not.toBe(''))
    expect(marked('Retries')).toBe('')
    expect(asked.filter((request) => !request.startsWith('GET'))).toEqual([])
  })

  it('leaves what it opened when the session ends', async () => {
    await speakTo()
    open({ kind: 'report', projectKey: 'ATL', day: null })
    await screen.findByRole('dialog', { name: 'Day report' })
    act(() => session.fail({ reason: 'silence' }))
    expect(screen.getByRole('dialog', { name: 'Day report' })).toBeTruthy()
  })

  it('leaves a page whose only text is what the page suggested', async () => {
    await speakTo('/p/ATL/agents?show=connect')
    await screen.findByDisplayValue('Claude Code')
    open({ kind: 'goal', ref: 'ATL-G1' })
    await waitFor(() => expect(address()).toBe('/p/ATL/goals/ATL-G1'))
  })

  it('goes nowhere while something typed would be lost, and says why', async () => {
    await speakTo('/p/ATL/agents?show=connect')
    const box = await screen.findByLabelText('Which machine this is for')
    await userEvent.clear(box)
    await userEvent.type(box, 'The laptop')

    open({ kind: 'goal', ref: 'ATL-G1' })

    expect(address()).toBe('/p/ATL/agents?show=connect')
    expect(screen.getByDisplayValue('The laptop')).toBeTruthy()
    expect(screen.getByText('You have a form open. Save or close it, then ask again.')).toBeTruthy()
  })
})

describe('a change the voice made, on the board', () => {
  const MOVE: Proposal = {
    id: 'p1',
    kind: 'move',
    cardRef: 'ATL-2',
    summary: 'move ATL-2 to Done?',
    confirmLabel: 'Move to Done',
    fields: [],
  }
  const ask = (proposal = MOVE) => act(() => session.command({ type: 'propose', proposal }))
  const close = (outcome: ProposalOutcome) =>
    act(() => session.command({ type: 'proposal_closed', proposalId: 'p1', outcome }))
  const searched = () => screen.getByLabelText<HTMLInputElement>('Search tasks').value

  /** On a board that shows only your own cards, and only those searched for. */
  async function narrowed() {
    await speakTo('/p/ATL/board')
    await screen.findByText('Scrape interval')
    await userEvent.type(screen.getByLabelText('Search tasks'), 'scrape')
    await waitFor(() => expect(cardOnBoard('Index rebuild')).toBeNull())
  }

  it.each([
    ['moved', MOVE],
    ['written', { ...MOVE, kind: 'create_card' as const, cardRef: null }],
  ])('is seen, though the card %s is somebody else’s', async (_, proposal) => {
    await narrowed()
    ask(proposal)
    expect(cardOnBoard('Log shipping')).toBeNull()

    close('confirmed')

    await screen.findByText('Log shipping')
    expect(searched()).toBe('')
  })

  it('leaves which template’s board it is', async () => {
    await speakTo('/p/ATL/board?board=general&status=active')
    await screen.findByText('Scrape interval')
    ask()
    close('confirmed')
    await waitFor(() => expect(address()).toBe('/p/ATL/board?who=everyone&board=general'))
  })

  it('changes no filter when it was not made', async () => {
    await narrowed()
    ask()
    close('stale')
    expect(address()).toBe('/p/ATL/board')
    expect(searched()).toBe('scrape')
  })

  it('changes no filter once voice is off', async () => {
    cancel.mockResolvedValue('confirmed')
    await narrowed()
    ask()
    await userEvent.keyboard('{Control>}.{/Control}')
    await waitFor(() => expect(cancel).toHaveBeenCalled())
    await act(() => Promise.resolve())
    expect(address()).toBe('/p/ATL/board')
    expect(searched()).toBe('scrape')
  })

  it('changes no filter behind a form that is being filled in', async () => {
    await narrowed()
    await userEvent.click(screen.getByRole('button', { name: '+ Add a task' }))
    const form = within(await screen.findByRole('dialog', { name: 'New task' }))
    const [box] = await form.findAllByRole('textbox')
    if (!box) throw new Error('The form has nothing to type in.')
    await userEvent.type(box, 'Half a thought')
    ask()
    close('confirmed')
    expect(address()).toBe('/p/ATL/board')
    expect(searched()).toBe('scrape')
  })

  it('goes nowhere from another page, or from another project’s board', async () => {
    await speakTo('/p/ATL/goals')
    ask()
    close('confirmed')
    expect(address()).toBe('/p/ATL/goals')

    act(() => router.history.push('/p/ATL/board'))
    await screen.findByText('Scrape interval')
    ask({ ...MOVE, cardRef: 'HWL-2' })
    close('confirmed')
    expect(address()).toBe('/p/ATL/board')
  })
})

describe('the agents at work', () => {
  it('are listed, looked at, and opened by the card they are on', async () => {
    await speakTo('/p/ATL/agents')
    const row = await screen.findByRole('button', { name: /Index rebuild/ })
    expect(row.textContent).toBe('ATL-3Index rebuildRunning the testsWorking')
    expect(screen.queryByRole('button', { name: /Scrape interval/ })).toBeNull()

    act(() => session.command({ type: 'look', target: 'session:ATL-3', label: 'ATL-3' }))
    await waitFor(() => expect(row.closest('[data-voice-looking]')).toBeTruthy())

    await userEvent.click(row)
    await waitFor(() => expect(asked).toContain('GET /tasks/ATL-3'))
  })

  it('says so when there are none', async () => {
    ANSWERS['/projects/ATL/tasks'] = {
      columns: [{ column_id: 'todo', total: 1, next: null, items: CARDS.slice(0, 1) }],
    }
    await speakTo('/p/ATL/agents')
    expect(await screen.findByText('No agents are working right now.')).toBeTruthy()
  })
})
