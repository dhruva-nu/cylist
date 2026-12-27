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
  it('puts the chosen agent on the card', async () => {
    const queue = vi.spyOn(api, 'queueAgentRun').mockResolvedValue(RUN)
    show([])
    await userEvent.selectOptions(await screen.findByLabelText('Agent to run'), 'UX')
    await userEvent.click(screen.getByRole('button', { name: 'Run agent' }))
    expect(queue).toHaveBeenCalledWith('ATL-1', 'a1')
  })

  it('says what a waiting run needs, and offers no second one', async () => {
    show([RUN])
    expect(await screen.findByText('cylist runner ATL')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeTruthy()
    expect(screen.queryByLabelText('Agent to run')).toBeNull()
  })

  it('keeps what a finished run handed over', async () => {
    show([{ ...RUN, state: 'done', handover: 'See the canvas.' }])
    expect(await screen.findByText('See the canvas.')).toBeTruthy()
    expect(await screen.findByLabelText('Agent to run')).toBeTruthy()
  })

  it('sends the card through steps of its own, in the order they were put', async () => {
    const start = vi.spyOn(api, 'startAgentFlow').mockResolvedValue(FLOW)
    show([])
    await userEvent.selectOptions(await screen.findByLabelText('Agent to run'), 'steps')
    await userEvent.click(screen.getByRole('button', { name: '+ Add a step' }))
    await userEvent.click(screen.getByRole('button', { name: '+ Add a step' }))
    await userEvent.click(screen.getByLabelText('Approve before the next'))
    await userEvent.click(screen.getByRole('button', { name: 'Move step 2 up' }))
    await userEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(start).toHaveBeenCalledWith('ATL-1', {
      steps: [
        { agent_id: 'a1', approve: false },
        { agent_id: 'a0', approve: true },
      ],
    })
  })

  it('approves a step with a note, and offers no other agent meanwhile', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue({ ...FLOW, position: 1 })
    show([{ ...RUN, state: 'done', handover: 'The spec.' }], [FLOW])
    expect((await screen.findByText('The spec.')).closest('details')?.open).toBe(true)
    await userEvent.type(await screen.findByLabelText('Note for the agent'), 'Keep it small')
    await userEvent.click(screen.getByRole('button', { name: 'Approve, on to UX' }))
    expect(resume).toHaveBeenCalledWith('f1', { again: false, note: 'Keep it small' })
    expect(screen.queryByLabelText('Agent to run')).toBeNull()
  })

  it('offers a failed step again, and nothing to approve', async () => {
    const resume = vi.spyOn(api, 'resumeAgentFlow').mockResolvedValue(FLOW)
    show([], [{ ...FLOW, state: 'failed' }])
    await userEvent.click(await screen.findByRole('button', { name: 'Run PM again' }))
    expect(resume).toHaveBeenCalledWith('f1', { again: true, note: null })
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  })
})
