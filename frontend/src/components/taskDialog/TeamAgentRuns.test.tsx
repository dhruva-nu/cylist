// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type AgentRun, type TeamAgent } from '../../api/client'
import { TeamAgentRuns } from './TeamAgentRuns'

vi.mock('../../routes/usePermissions', () => ({ usePermissions: () => () => true }))
vi.mock('../../routes/useViewerId', () => ({ useViewerId: () => 'me' }))

const UX = { id: 'a1', name: 'UX' } as TeamAgent
const RUN: AgentRun = {
  id: 'r1',
  task_id: 't1',
  task_reference: 'ATL-1',
  agent_id: 'a1',
  agent_name: 'UX',
  state: 'queued',
  requested_by: 'me',
  requested_by_name: 'Aditi K',
  harness: null,
  handover: null,
  error: null,
  created_at: '2026-12-27T10:00:00Z',
  started_at: null,
  finished_at: null,
}

function show(runs: AgentRun[]) {
  vi.spyOn(api, 'listTeamAgents').mockResolvedValue([UX])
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
})
