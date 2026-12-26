// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  Outlet,
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router'
import { act, getConfig, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE, ApiError } from '../api/http'
import { Announcer } from '../components/Announcer'
import { Modal } from '../components/Modal'
import { OpenCard } from '../components/OpenCard'
import { mountPage, scrollIntoView } from '../test/dom'
import type { Proposal, ProposalOutcome, VoiceCommand } from './commands'
import { GRACE_MS } from './highlight'
import { connectVoiceServices } from './services'
import { voiceTarget } from './targets'
import { fakeMeetingSession, fakeSession, type FakeSession } from './testing/fakeSession'
import { VoiceProvider } from './VoiceProvider'

const PERSON = { id: 'me', name: 'Dhruva N', title: 'Tech lead', colour: '#1D7D46' }
const CARD = {
  id: 'card-id',
  reference: 'ATL-41',
  parent_id: null,
  column_id: 'todo',
  title: 'Design ledger event schema',
  description: '',
  type: 'feature',
  priority: 'p3',
  status: 'active',
  assignee: PERSON,
  due_date: null,
  next_due_date: null,
  archived_at: null,
  finished_at: null,
  goal_id: null,
  jira_ref: null,
  open_subtask_count: 0,
  sub_statuses: [],
  column_due_dates: [],
  agent_sessions: [],
  waiting_on: [],
  pr_refs: [],
  subtasks: [],
  comments: [],
  checklist: [{ id: 'item', title: 'Write it down', state: 'open' }],
}

const MOVE: Proposal = {
  id: 'p1',
  kind: 'move',
  cardRef: 'ATL-41',
  summary: 'move ATL-41 to Done?',
  confirmLabel: 'Move to Done',
  fields: [{ label: 'Column', from: 'Todo', to: 'Done' }],
}

const CREATE: Proposal = {
  id: 'p2',
  kind: 'create_card',
  cardRef: null,
  summary: 'create this card?',
  confirmLabel: 'Create card',
  fields: [{ label: 'Title', from: null, to: 'Runbook for a lost node' }],
}

let answers: Record<string, unknown>
let session: FakeSession
const confirm = vi.fn<(id: string) => Promise<ProposalOutcome>>()
const cancel = vi.fn<(id: string) => Promise<ProposalOutcome>>()
const asked = () => vi.mocked(fetch).mock.calls.map(([url]) => url)

beforeEach(() => {
  session = fakeSession()
  confirm.mockReset().mockResolvedValue('confirmed')
  cancel.mockReset().mockResolvedValue('cancelled')
  connectVoiceServices({
    createSession: () => session,
    createMeetingSession: fakeMeetingSession,
    proposals: { confirm, cancel },
  })
  const empty = { items: [], next: null }
  answers = {
    '/me': { person: PERSON, scopes: [] },
    '/voice': { enabled: true },
    '/tasks/ATL-41': CARD,
    '/tasks/ATL-42': { ...CARD, id: 'other-id', reference: 'ATL-42', title: 'The other card' },
    '/projects/ATL/columns': { columns: [{ id: 'todo', name: 'Todo', outcomes: [] }] },
    '/projects/ATL/members': { members: [PERSON] },
    '/projects/ATL/templates': empty,
    '/projects/ATL/goals': empty,
    '/projects/ATL/items': empty,
    '/people': empty,
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const path = url.slice(API_BASE.length).split('?')[0] ?? ''
      return Promise.resolve(
        path in answers
          ? Response.json(answers[path])
          : Response.json({ error: { code: 'not_found', message: 'Not here.' } }, { status: 404 }),
      )
    }),
  )
})

/** A page with a card on it, a dialog of its own, and the voice layer over both. */
function Page() {
  const [open, setOpen] = useState(false)
  const [card, setCard] = useState(false)
  return (
    <VoiceProvider>
      <article {...voiceTarget('card:ATL-41')}>The card</article>
      <button onClick={() => setOpen(true)}>Open a dialog</button>
      <button onClick={() => setCard(true)}>Open the card</button>
      {card ? (
        <OpenCard
          projectKey="ATL"
          reference="ATL-41"
          onOpen={() => undefined}
          onClose={() => setCard(false)}
        />
      ) : null}
      {open ? (
        <Modal title="A dialog" onClose={() => setOpen(false)} footer={<button>Save</button>}>
          <input aria-label="Name" />
        </Modal>
      ) : null}
      <Outlet />
    </VoiceProvider>
  )
}

async function show() {
  const root = createRootRoute({ component: Page })
  const project = createRoute({ getParentRoute: () => root, path: '/p/$projectKey' })
  const board = createRoute({ getParentRoute: () => root, path: '/p/$projectKey/board' })
  const router = createRouter({
    routeTree: root.addChildren([project, board]),
    history: createMemoryHistory({ initialEntries: ['/p/ATL/board'] }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
      <Announcer />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
  await screen.findByText('The card')
}

const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))

/** Voice on, with the mic pressed twice and live. */
async function speakTo() {
  await show()
  await userEvent.click(await screen.findByRole('button', { name: 'Slide out the mic' }))
  await press('Start voice session')
  act(() => session.connect())
}

const dock = () => within(screen.getByRole('region', { name: 'Voice' }))
/** What can be used: every dialog but the innermost is inert. */
function inFront() {
  const dialog = screen.getAllByRole('dialog').find((one) => one.parentElement?.inert !== true)
  if (!dialog) throw new Error('No dialog is in front.')
  return within(dialog)
}

/** A button that can be used, once there is one. */
const button = (name: string) => waitFor(() => inFront().getByRole('button', { name }))

/**
 * Not in `act`, but as `waitFor` does it: a dialog this opens takes focus,
 * user-event has wrapped `focus` in an `act` of its own, and one inside another
 * that is already flushing leaves the rest of the flush outside both.
 */
const tell = (command: VoiceCommand) =>
  getConfig().asyncWrapper(() => {
    session.command(command)
    return Promise.resolve()
  })
const ask = (proposal: Proposal = MOVE) => tell({ type: 'propose', proposal })
const open = (ref: string) => tell({ type: 'open', open: { kind: 'card', ref } })

describe('where voice is off', () => {
  it.each([
    ['the server has no keys for it', () => void (answers['/voice'] = { enabled: false })],
    ['the server does not know the address', () => void delete answers['/voice']],
  ])('draws nothing when %s', async (_why, arrange) => {
    arrange()
    await show()
    await waitFor(() => expect(asked()).toContain(`${API_BASE}/voice`))

    expect(screen.queryByRole('region', { name: 'Voice' })).toBeNull()
    expect(document.getElementById('overlay')?.querySelector('[data-phase]')).toBeNull()
  })

  it('is not even asked about for the bootstrap session, which is nobody', async () => {
    answers['/me'] = { person: null, scopes: [] }
    await show()
    await waitFor(() => expect(asked()).toContain(`${API_BASE}/me`))

    expect(asked()).not.toContain(`${API_BASE}/voice`)
    expect(screen.queryByRole('region', { name: 'Voice' })).toBeNull()
  })

  it('leaves a dialog as closed off as it has always been', async () => {
    answers['/voice'] = { enabled: false }
    await show()
    await press('Open a dialog')

    expect(screen.getByRole('dialog').getAttribute('aria-modal')).toBe('true')
  })
})

describe('the mic and the bubble', () => {
  it('slides out, starts, ends and tucks away', async () => {
    await show()
    await userEvent.click(await screen.findByRole('button', { name: 'Slide out the mic' }))
    expect(session.micOpen).toBe(false)

    await press('Start voice session')
    expect(dock().getByText('Connecting')).toBeTruthy()
    act(() => session.connect())
    expect(dock().getByText('Listening')).toBeTruthy()

    await press('End voice session')
    expect(session.micOpen).toBe(false)
    expect(dock().queryByText('Listening')).toBeNull()

    await press('Tuck the mic away')
    expect(screen.getByRole('button', { name: 'Slide out the mic' })).toBeTruthy()
  })

  it('names each phase, and shows the words it heard until there is something to look at', async () => {
    await speakTo()
    expect(dock().getByText('Say something')).toBeTruthy()

    act(() => session.become('thinking', 'What’s blocked?'))
    act(() => session.command({ type: 'lookup', label: 'list_tasks blocked' }))
    expect(dock().getByText('Thinking')).toBeTruthy()
    expect(dock().getByText('You: What’s blocked?')).toBeTruthy()
    expect(dock().getByText('list_tasks blocked')).toBeTruthy()

    act(() => session.become('speaking'))
    act(() => session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41 · due date' }))
    expect(dock().getByText('Speaking')).toBeTruthy()
    expect(dock().getByText('Looking at ATL-41 · due date')).toBeTruthy()
  })

  it('says why there is no session, and starts again from there', async () => {
    await speakTo()
    act(() => session.fail({ reason: 'microphone' }))
    expect(dock().getByText(/Cylist can’t use the microphone/)).toBeTruthy()
    expect(screen.getByRole('status').textContent).toMatch(/Cylist can’t use the microphone/)

    await press('Try again')
    expect(session.snapshot().phase).toBe('connecting')

    act(() => session.fail({ reason: 'unavailable' }))
    await press('Dismiss')
    expect(dock().queryByText(/isn’t available/)).toBeNull()
  })

  it('starts and ends with the keyboard shortcut, from anywhere', async () => {
    await show()
    await screen.findByRole('region', { name: 'Voice' })

    await userEvent.keyboard('{Control>}.{/Control}')
    expect(session.micOpen).toBe(true)
    await userEvent.keyboard('{Control>}.{/Control}')
    expect(session.micOpen).toBe(false)
  })
})

describe('looking at something', () => {
  const card = () => screen.getByText('The card')

  it('outlines it while the switch is on, and not while it is off', async () => {
    await speakTo()
    act(() => session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' }))
    expect(card().hasAttribute('data-voice-looking')).toBe(true)

    const follow = screen.getByRole('switch', { name: 'Highlight what it looks at' })
    await userEvent.click(follow)
    expect(follow.getAttribute('aria-checked')).toBe('false')
    expect(card().hasAttribute('data-voice-looking')).toBe(false)
    expect(dock().queryByText(/Looking at/)).toBeNull()
  })

  it('lets go of it when the session ends', async () => {
    await speakTo()
    act(() => session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' }))

    await press('End voice session')

    expect(card().hasAttribute('data-voice-looking')).toBe(false)
  })

  it('stops scrolling the page once the person presses something, until they ask again', async () => {
    await speakTo()
    await userEvent.click(card())
    act(() => session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' }))
    expect(scrollIntoView).not.toHaveBeenCalled()

    act(() => session.command({ type: 'clear_look' }))
    act(() => session.become('hearing'))
    act(() => session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' }))
    expect(scrollIntoView).toHaveBeenCalledOnce()
  })
})

describe('with a dialog open', () => {
  it('goes on with Tab from the dialog to the mic, the switch, and back round', async () => {
    await speakTo()
    await press('Open a dialog')
    const mic = screen.getByRole('button', { name: 'End voice session' })
    const follow = screen.getByRole('switch')
    const close = screen.getByRole('button', { name: 'Close' })
    const save = screen.getByRole('button', { name: 'Save' })

    save.focus()
    await userEvent.tab()
    expect(document.activeElement).toBe(mic)
    await userEvent.tab()
    expect(document.activeElement).toBe(follow)
    await userEvent.tab()
    expect(document.activeElement).toBe(close)

    await userEvent.tab({ shift: true })
    expect(document.activeElement).toBe(follow)
    await userEvent.tab({ shift: true })
    await userEvent.tab({ shift: true })
    expect(document.activeElement).toBe(save)
  })

  it('works by pointer and by keyboard, and leaves the dialog open', async () => {
    await speakTo()
    await press('Open a dialog')

    await userEvent.click(screen.getByRole('switch'))
    expect(screen.getByRole('switch').getAttribute('aria-checked')).toBe('false')
    screen.getByRole('button', { name: 'End voice session' }).focus()
    await userEvent.keyboard('{Enter}')

    expect(session.micOpen).toBe(false)
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('does not hide the controls from a screen reader, and still shuts out the page', async () => {
    await speakTo()
    await press('Open a dialog')

    expect(screen.getByRole('dialog').hasAttribute('aria-modal')).toBe(false)
    expect(document.getElementById('root')?.inert).toBe(true)
  })

  it('gives Escape to the voice from its own controls and to the dialog from anywhere else', async () => {
    await speakTo()
    await press('Open a dialog')

    screen.getByRole('switch').focus()
    await userEvent.keyboard('{Escape}')
    expect(session.micOpen).toBe(false)
    expect(screen.getByRole('dialog')).toBeTruthy()

    screen.getByRole('button', { name: 'Save' }).focus()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('leaves focus on the mic when a dialog closes behind it', async () => {
    await speakTo()
    await open('ATL-41')
    await screen.findByRole('heading', { name: 'Design ledger event schema' })
    await ask()
    const mic = screen.getByRole('button', { name: 'End voice session' })
    mic.focus()

    act(() => session.command({ type: 'proposal_closed', proposalId: 'p1', outcome: 'confirmed' }))

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(mic)
  })
})

describe('a change that is waiting', () => {
  it('opens the card, shows what would change, and puts the card’s own edits away', async () => {
    await speakTo()
    await ask()

    const dialog = within(await screen.findByRole('dialog', { name: 'ATL-41' }))
    expect(dialog.getByText('Voice asks: move ATL-41 to Done?')).toBeTruthy()
    expect(dialog.getByRole('definition').textContent).toMatch(/Todo.*to Done/)
    expect(dialog.queryByRole('button', { name: /Edit/ })).toBeNull()
    expect(document.activeElement).not.toBe(dialog.getByRole('button', { name: 'Move to Done' }))
    expect(confirm).not.toHaveBeenCalled()
  })

  it('is made once by the button, and gives the page back', async () => {
    await speakTo()
    await ask()
    await userEvent.dblClick(await screen.findByRole('button', { name: 'Move to Done' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(confirm.mock.calls).toEqual([['p1']])
    expect(screen.getByRole('status').textContent).toBe('ATL-41 moved.')
  })

  it('goes on Escape before the dialog does, and leaves focus in the dialog', async () => {
    await speakTo()
    await ask()
    ;(await screen.findByRole('button', { name: 'Move to Done' })).focus()

    await userEvent.keyboard('{Escape}')
    expect(cancel.mock.calls).toEqual([['p1']])
    expect(screen.queryByText(/Voice asks/)).toBeNull()
    expect(document.activeElement).toBe(screen.getByRole('dialog'))

    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(confirm).not.toHaveBeenCalled()
  })

  it('goes when the dialog is closed over it', async () => {
    await speakTo()
    await ask()
    await screen.findByRole('button', { name: 'Move to Done' })

    await press('Close')

    expect(cancel.mock.calls).toEqual([['p1']])
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('is asked in the dialog the person already has the card open in', async () => {
    await speakTo()
    await press('Open the card')
    await screen.findByRole('heading', { name: CARD.title })

    await ask()

    expect(await screen.findByRole('button', { name: 'Move to Done' })).toBeTruthy()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
  })

  it('is asked over a card that is being edited, without touching the edit', async () => {
    await speakTo()
    await press('Open the card')
    await userEvent.click(await screen.findByRole('button', { name: 'Edit task' }))
    const title = screen.getByDisplayValue(CARD.title)
    await userEvent.type(title, ', again')

    await ask()
    await userEvent.click(await screen.findByRole('button', { name: 'Move to Done' }))
    await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))

    expect(screen.getByDisplayValue(`${CARD.title}, again`)).toBe(title)
  })

  it('is asked in front when its card is open under another', async () => {
    await speakTo()
    await press('Open the card')
    await screen.findByRole('heading', { name: CARD.title })
    await open('ATL-42')
    await screen.findByRole('heading', { name: 'The other card' })

    await ask()
    await userEvent.click(await button('Move to Done'))

    // Answered, it goes back to what was being read.
    await waitFor(() => expect(inFront().getByText('The other card')).toBeTruthy())
    expect(confirm.mock.calls).toEqual([['p1']])
  })

  it('comes back in front when the voice opens another card over it', async () => {
    await speakTo()
    await ask()
    await screen.findByRole('button', { name: 'Move to Done' })

    await open('ATL-42')
    await screen.findByRole('heading', { name: 'The other card' })

    expect(await button('Move to Done')).toBeTruthy()
    expect(cancel).not.toHaveBeenCalled()
  })

  it('comes back in front as a new card too', async () => {
    await speakTo()
    await ask(CREATE)
    await open('ATL-42')
    await screen.findByRole('heading', { name: 'The other card' })

    expect(await button('Create card')).toBeTruthy()
  })

  it('is asked over a card the voice opened and the person is editing', async () => {
    await speakTo()
    await open('ATL-41')
    await userEvent.click(await screen.findByRole('button', { name: 'Edit task' }))
    await userEvent.type(screen.getByDisplayValue(CARD.title), ', again')

    await ask()
    await userEvent.click(await button('Move to Done'))
    await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))

    expect(screen.getByDisplayValue(`${CARD.title}, again`)).toBeTruthy()
  })

  it('is asked over the form of the very card it was asked about before', async () => {
    await speakTo()
    await ask()
    await userEvent.click(await button('Cancel'))
    await userEvent.click(await button('Edit task'))

    await ask({ ...MOVE, id: 'p3' })

    expect(await button('Move to Done')).toBeTruthy()
  })

  it('is asked again under an id that was settled before, and can be settled again', async () => {
    await speakTo()
    await ask()
    await userEvent.click(await button('Cancel'))

    await ask()
    await userEvent.click(await button('Move to Done'))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('opens the card again to say it was refused, when it was closed meanwhile', async () => {
    let refuse: (error: Error) => void = () => undefined
    confirm.mockReturnValue(new Promise((_, reject) => (refuse = reject)))
    await speakTo()
    await ask()
    await userEvent.click(await screen.findByRole('button', { name: 'Move to Done' }))
    await press('Close')
    expect(screen.queryByRole('dialog')).toBeNull()

    act(() => refuse(new ApiError(409, 'conflict', 'It has open sub-tasks.')))
    expect(await screen.findByText('It has open sub-tasks.')).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe(
      'It has open sub-tasks. Nothing was changed.',
    )

    await userEvent.click(screen.getAllByRole('button', { name: 'Close' })[0] as HTMLElement)
    await press('Open the card')
    await screen.findByRole('heading', { name: CARD.title })
    expect(screen.queryByText('It has open sub-tasks.')).toBeNull()
  })

  it('says in the dialog why the server would not make it', async () => {
    confirm.mockRejectedValue(new Error('It has open sub-tasks.'))
    await speakTo()
    await ask()
    await userEvent.click(await screen.findByRole('button', { name: 'Move to Done' }))

    expect(await screen.findByText('It has open sub-tasks.')).toBeTruthy()
  })

  it('shows a card that does not exist yet as it would be written', async () => {
    await speakTo()
    await ask(CREATE)

    const draft = within(await screen.findByRole('dialog', { name: 'New card' }))
    expect(draft.getByText('Runbook for a lost node')).toBeTruthy()
    await userEvent.click(draft.getByRole('button', { name: 'Cancel' }))

    expect(cancel.mock.calls).toEqual([['p2']])
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('what the person has typed', () => {
  const MOVE_OTHER: Proposal = { ...MOVE, id: 'p4', cardRef: 'ATL-42' }

  const typeComment = async () =>
    userEvent.type(await waitFor(() => inFront().getByLabelText('Add a comment')), 'Numbers sent.')
  const typeTitle = async () => {
    await userEvent.click(await button('Edit task'))
    await userEvent.type(inFront().getByDisplayValue(CARD.title), ', again')
  }
  const answerNo = async () => userEvent.click(await button('Cancel'))
  const inFrontIs = (title: string) =>
    waitFor(() => inFront().getByRole('heading', { name: title }))
  /** Close what is in front, and what comes to the front behind it. */
  const close = async () => {
    const [cross] = inFront().getAllByRole('button', { name: 'Close' })
    await userEvent.click(cross as HTMLElement)
  }

  it('is there under another card opened while a question waits', async () => {
    await speakTo()
    await ask()
    await typeComment()

    await open('ATL-42')
    await inFrontIs('ATL-41')
    await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(3))
    await close()
    await inFrontIs('ATL-42')
    await close()

    expect(inFront().getByDisplayValue('Numbers sent.')).toBeTruthy()
  })

  it('is there under a question about another card', async () => {
    await speakTo()
    await ask()
    await answerNo()
    await typeComment()

    await ask(MOVE_OTHER)
    await inFrontIs('ATL-42')
    await close()

    expect(inFront().getByDisplayValue('Numbers sent.')).toBeTruthy()
  })

  it('is there under a question about another card when it was typed in the form', async () => {
    await speakTo()
    await ask()
    await answerNo()
    await typeTitle()

    await ask(MOVE_OTHER)
    await inFrontIs('ATL-42')
    await close()

    expect(inFront().getByDisplayValue(`${CARD.title}, again`)).toBeTruthy()
  })

  it('is there under another card the voice opens, and is gone back to when asked for', async () => {
    await speakTo()
    await open('ATL-41')
    await typeTitle()

    await open('ATL-42')
    await inFrontIs('ATL-42')
    await open('ATL-41')

    await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))
    expect(inFront().getByDisplayValue(`${CARD.title}, again`)).toBeTruthy()
  })

  it('comes back in front, with what was typed, from under another somebody typed in', async () => {
    await speakTo()
    await open('ATL-41')
    await typeTitle()
    await open('ATL-42')
    await inFrontIs('ATL-42')
    await typeComment()

    await open('ATL-41')

    await waitFor(() => expect(inFront().getByDisplayValue(`${CARD.title}, again`)).toBeTruthy())
    expect(document.activeElement?.closest('[role="dialog"]')).toBe(
      screen.getAllByRole('dialog', { hidden: true }).at(-1),
    )
    expect(screen.getAllByRole('dialog', { hidden: true })).toHaveLength(2)
  })

  it('outlasts a yes given in the dialog it was typed in', async () => {
    await speakTo()
    await ask()
    await typeComment()

    await userEvent.click(inFront().getByRole('button', { name: 'Move to Done' }))
    await waitFor(() => expect(screen.queryByText(/Voice asks/)).toBeNull())

    expect(inFront().getByDisplayValue('Numbers sent.')).toBeTruthy()
  })
})

describe('a card the voice opens', () => {
  it('takes the place of the last one, and may be the last one again', async () => {
    await speakTo()
    await ask()
    await userEvent.click(await button('Cancel'))

    await open('ATL-42')
    await screen.findByRole('heading', { name: 'The other card' })
    await open('ATL-41')

    await waitFor(() => expect(inFront().getByRole('heading', { name: CARD.title })).toBeTruthy())
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
  })

  it('is itself what is looked at, read or edited, whether or not the page shows it', async () => {
    await speakTo()
    await open('ATL-42')
    act(() => session.command({ type: 'look', target: 'card:ATL-42', label: 'ATL-42' }))
    const looking = () => screen.getByRole('dialog').hasAttribute('data-voice-looking')

    await waitFor(() => expect(looking()).toBe(true))
    await userEvent.click(inFront().getByRole('button', { name: 'Edit task' }))
    await waitFor(() => expect(looking()).toBe(true))
    // Longer than the page is given before the bubble says it is not there.
    await act(() => new Promise((resolve) => setTimeout(resolve, GRACE_MS + 50)))
    expect(dock().getByText('Looking at ATL-42')).toBeTruthy()

    act(() => session.command({ type: 'clear_look' }))
    expect(looking()).toBe(false)
  })

  it('has its checklist outlined once it has loaded', async () => {
    await speakTo()
    await open('ATL-41')
    act(() => session.command({ type: 'look', target: 'check:item', label: 'ATL-41 · checklist' }))

    const item = await screen.findByText('Write it down')

    await waitFor(() => expect(item.closest('[data-voice-looking]')).toBeTruthy())
  })
})
