// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type AgentFlow, type AgentRun, type TeamAgent } from '../../api/client'
import { TeamAgentRuns } from './TeamAgentRuns'

vi.mock('../../routes/usePermissions', () => ({ usePermissions: () => () => true }))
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

const FLOW: AgentFlow = {
  id: 'f1',
  task_id: 't1',
  name: 'Feature',
  steps: [
    { agent_id: 'a0', agent_name: 'PM', approve: true },
    { agent_id: 'a1', agent_name: 'UX', approve: false },
  ],
  position: 0,
  state: 'waiting',
  requested_by: 'me',
  triggered: false,
  created_at: '2026-12-27T10:00:00Z',
  updated_at: '2026-12-27T10:00:00Z',
}

function show(runs: AgentRun[], flows: AgentFlow[] = []) {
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
    expect(queue).toHaveBeenCalledWith('ATL-1', 'a1')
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
    })
  })

  it('approves a step, and offers no other agent meanwhile', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue({ ...FLOW, position: 1 })
    show([{ ...RUN, state: 'done', handover: 'The spec.' }], [FLOW])
    expect((await screen.findByText('The spec.')).closest('details')?.open).toBe(true)
    await userEvent.click(await screen.findByRole('button', { name: 'Approve → UX' }))
    expect(resume).toHaveBeenCalledWith('f1', { again: false, note: null })
    expect(screen.queryByRole('button', { name: /Add agent/ })).toBeNull()
  })

  it('sends a step back with a note', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([], [FLOW])
    await userEvent.click(await screen.findByRole('button', { name: 'Send back…' }))
    await userEvent.type(screen.getByLabelText('Note for the agent'), 'Keep it small')
    await userEvent.click(screen.getByRole('button', { name: 'Run PM again' }))
    expect(resume).toHaveBeenCalledWith('f1', { again: true, note: 'Keep it small' })
  })

  it('clears a lineup before it starts, and removes a failed one', async () => {
    const cancel = vi.spyOn(api, 'cancelAgentFlow').mockResolvedValue(FLOW)
    show([], [{ ...FLOW, state: 'failed' }])
    await add('UX', /Add agent/)
    await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.queryByRole('button', { name: 'Start' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(cancel).toHaveBeenCalledWith('f1')
  })

  it('offers a failed step again, and nothing to approve', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([], [{ ...FLOW, state: 'failed' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Run PM again…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Run PM again' }))
    expect(resume).toHaveBeenCalledWith('f1', { again: true, note: null })
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  })
})
