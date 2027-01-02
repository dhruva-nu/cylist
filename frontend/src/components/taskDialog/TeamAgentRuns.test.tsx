// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  api,
  type AgentFlow,
  type AgentRun,
  type FlowStep,
  type ProjectServer,
  type TeamAgent,
} from '../../api/client'
import { TeamAgentRuns } from './TeamAgentRuns'

vi.mock('../../routes/usePermissions', () => ({ usePermissions: () => () => true }))
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  Link: ({ children }: { children: ReactNode }) => <a href="#there">{children}</a>,
}))
// This jsdom has no localStorage, so what is remembered is kept here.
const stored = vi.hoisted(() => new Map<string, string>())
vi.mock('../../storage', () => ({
  readStored: (key: string) => stored.get(key) ?? null,
  writeStored: (key: string, value: string) => stored.set(key, value),
}))
vi.mock('../../routes/useViewerId', () => ({ useViewerId: () => 'me' }))

const UX = { id: 'a1', name: 'UX' } as TeamAgent
const PM = { id: 'a0', name: 'PM' } as TeamAgent
const RUN: AgentRun = {
  id: 'r1',
  task_id: 't1',
  task_reference: 'ATL-1',
  agent_id: 'a1',
  agent_name: 'UX',
  state: 'queued',
  place: 'machine',
  requested_by: 'me',
  requested_by_name: 'Aditi K',
  flow_id: null,
  step: null,
  note: null,
  harness: null,
  handover: null,
  error: null,
  created_at: '2026-12-27T10:00:00Z',
  started_at: null,
  finished_at: null,
}

const step = (name: string | null, state: FlowStep['state'], number: number): FlowStep => ({
  kind: name ? 'agent' : 'human',
  step: number,
  state,
  agent_id: name,
  name,
  note: null,
  branches: null,
})
const split = (...branches: FlowStep[][]): FlowStep => ({
  ...step(null, null, 0),
  kind: 'parallel',
  step: null,
  branches,
})

const FLOW: AgentFlow = {
  id: 'f1',
  task_id: 't1',
  name: 'Feature',
  steps: [step('PM', 'done', 0), step(null, 'waiting', 1), step('UX', 'ahead', 2)],
  state: 'waiting',
  place: 'machine',
  requested_by: 'me',
  triggered: false,
  created_at: '2026-12-27T10:00:00Z',
  updated_at: '2026-12-27T10:00:00Z',
}

const FAILED: AgentFlow = {
  ...FLOW,
  state: 'failed',
  steps: [step('PM', 'failed', 0), step('UX', 'ahead', 1)],
}

function show(runs: AgentRun[], flows: AgentFlow[] = [], enabled = false) {
  vi.spyOn(api, 'getProjectServer').mockResolvedValue({ enabled } as ProjectServer)
  vi.spyOn(api, 'listTeamAgents').mockResolvedValue([PM, UX])
  vi.spyOn(api, 'listAgentWorkflows').mockResolvedValue([])
  vi.spyOn(api, 'listAgentFlows').mockResolvedValue(flows)
  vi.spyOn(api, 'listAgentRuns').mockResolvedValue(runs)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TeamAgentRuns projectKey="ATL" taskRef="ATL-1" announce={() => {}} />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  stored.clear()
  vi.restoreAllMocks()
})

describe('TeamAgentRuns', () => {
  async function add(name: string, button: RegExp = /^\+/) {
    await userEvent.click(await screen.findByRole('button', { name: button }))
    await userEvent.click(screen.getByRole('button', { name }))
  }

  it('puts one agent on the card', async () => {
    const queue = vi.spyOn(api, 'queueAgentRun').mockResolvedValue(RUN)
    show([])
    await add('UX')
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(queue).toHaveBeenCalledWith('ATL-1', 'a1', 'machine')
  })

  it('offers the server only where it is on, and remembers the choice', async () => {
    const queue = vi.spyOn(api, 'queueAgentRun').mockResolvedValue({ ...RUN, place: 'server' })
    show([])
    await add('UX')
    expect(screen.queryByLabelText('Run on')).toBeNull()
    cleanup()

    show([], [], true)
    await add('UX')
    await userEvent.selectOptions(await screen.findByLabelText('Run on'), 'server')
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(queue).toHaveBeenCalledWith('ATL-1', 'a1', 'server')
    cleanup()

    show([], [], true)
    await add('UX')
    expect((await screen.findByLabelText<HTMLSelectElement>('Run on')).value).toBe('server')
  })

  it('goes back to the machine where the server has been turned off', async () => {
    stored.set('cylist.agents.place', 'server')
    const queue = vi.spyOn(api, 'queueAgentRun').mockResolvedValue(RUN)
    show([])
    await add('UX')
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(queue).toHaveBeenCalledWith('ATL-1', 'a1', 'machine')
  })

  it('leads from a missing key to where one is added', async () => {
    stored.set('cylist.agents.place', 'server')
    vi.spyOn(api, 'queueAgentRun').mockRejectedValue(
      new ApiError(409, 'conflict', 'UX needs an API key.', {}, 'agent_key_missing'),
    )
    show([], [], true)
    await add('UX')
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText(/UX needs an API key/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open the Server tab' })).toBeTruthy()
  })

  it('does not send somebody waiting for the server to their runner', async () => {
    show([{ ...RUN, place: 'server' }], [], true)
    expect(await screen.findByText('Waiting for its turn on the server.')).toBeTruthy()
    expect(screen.queryByText('cylist runner ATL')).toBeNull()
  })

  it('says what a waiting run needs, and offers no second one', async () => {
    show([RUN])
    expect(await screen.findByText('cylist runner ATL')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Add agent/ })).toBeNull()
  })

  it('keeps what a finished run handed over', async () => {
    show([{ ...RUN, state: 'done', handover: 'See the canvas.' }])
    expect(await screen.findByText('See the canvas.')).toBeTruthy()
    expect(await screen.findByRole('button', { name: '+ Add agent' })).toBeTruthy()
  })

  it('lines agents up, in the order they were put, with a wait between', async () => {
    const start = vi.spyOn(api, 'startAgentFlow').mockResolvedValue(FLOW)
    show([])
    await add('UX')
    await add('PM', /^\+$/)
    await userEvent.click(screen.getByRole('button', { name: 'Add a human after UX' }))
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(start).toHaveBeenCalledWith('ATL-1', {
      steps: [
        { agent_id: 'a1', approve: true },
        { agent_id: 'a0', approve: false },
      ],
      place: 'machine',
    })
  })

  it('approves a step, and offers no other agent meanwhile', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([{ ...RUN, state: 'done', handover: 'The spec.', flow_id: 'f1', step: 0 }], [FLOW])
    expect((await screen.findByText('The spec.')).closest('details')?.open).toBe(true)
    await userEvent.click(await screen.findByRole('button', { name: 'Approve → UX' }))
    expect(resume).toHaveBeenCalledWith('f1', { step: 1, again: false, note: null })
    expect(screen.queryByRole('button', { name: /Add agent/ })).toBeNull()
  })

  it('shows branches, and answers the check in one while the other goes on', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    const branches = split(
      [step('PM', 'done', 0), step(null, 'waiting', 1)],
      [step('Coding', 'running', 2)],
    )
    show([], [{ ...FLOW, state: 'running', steps: [branches, step('UX', 'ahead', 3)] }])
    expect(await screen.findByText(/^Coding is on it\. PM is done\./)).toBeTruthy()
    expect(screen.getByRole('list', { name: 'Branch 2' }).textContent).toContain('Coding')
    await userEvent.click(screen.getByRole('button', { name: 'Approve PM' }))
    expect(resume).toHaveBeenCalledWith('f1', { step: 1, again: false, note: null })
  })

  it('sends a step back with a note', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([], [FLOW])
    await userEvent.click(await screen.findByRole('button', { name: 'Send back…' }))
    await userEvent.type(screen.getByLabelText('Note for the agent'), 'Keep it small')
    await userEvent.click(screen.getByRole('button', { name: 'Run PM again' }))
    expect(resume).toHaveBeenCalledWith('f1', { step: 1, again: true, note: 'Keep it small' })
  })

  it('clears a lineup before it starts, and removes a failed one', async () => {
    const cancel = vi.spyOn(api, 'cancelAgentFlow').mockResolvedValue(FLOW)
    show([], [FAILED])
    await add('UX', /Add agent/)
    await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.queryByRole('button', { name: 'Start' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(cancel).toHaveBeenCalledWith('f1')
  })

  it('offers a failed step again, and nothing to approve', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([], [FAILED])
    await userEvent.click(await screen.findByRole('button', { name: 'Run PM again…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Run PM again' }))
    expect(resume).toHaveBeenCalledWith('f1', { step: null, again: true, note: null })
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  })
})
