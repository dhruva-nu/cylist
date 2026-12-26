// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as ClientModule from '../../api/client'
import { api, type ProjectAgent } from '../../api/client'
import { AgentDialog } from './AgentDialog'

import { mountPage } from '../../test/dom'

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>()
  return {
    ...actual,
    api: { ...actual.api, createAgent: vi.fn(), updateAgent: vi.fn(), deleteAgent: vi.fn() },
  }
})

const REVIEWER: ProjectAgent = {
  id: 'agent-1',
  project_id: 'project-1',
  name: 'Reviewer',
  prompt: 'Comment only.',
  actions: ['read_files', 'comment'],
  open_task_count: 2,
  created_at: '2026-12-26T10:00:00Z',
}

const onClose = vi.fn()

function open(agent: ProjectAgent | null) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentDialog projectKey="ATL" agent={agent} announce={vi.fn()} onClose={onClose} />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.createAgent).mockResolvedValue(REVIEWER)
  vi.mocked(api.updateAgent).mockResolvedValue(REVIEWER)
  vi.mocked(api.deleteAgent).mockResolvedValue({ ok: true })
})

describe('AgentDialog', () => {
  it('adds an agent once it has a name and a prompt, with the actions ticked', async () => {
    open(null)
    const add = screen.getByRole<HTMLButtonElement>('button', { name: 'Add agent' })
    expect(add.disabled).toBe(true)

    await userEvent.type(screen.getByPlaceholderText('Reviewer'), 'Coder')
    await userEvent.type(screen.getByPlaceholderText(/^Review the change/), 'Small diffs.')
    await userEvent.click(screen.getByRole('checkbox', { name: /^Edit files/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: /^Comment/ }))
    await userEvent.click(add)

    expect(api.createAgent).toHaveBeenCalledWith('ATL', {
      name: 'Coder',
      prompt: 'Small diffs.',
      actions: ['read_files', 'edit_files'],
    })
    await waitFor(() => expect(onClose).toHaveBeenCalled())
  })

  it('stays open and says why when the server refuses', async () => {
    vi.mocked(api.updateAgent).mockRejectedValue(new Error('That name is taken.'))
    open(REVIEWER)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findByRole('alert')).textContent).toContain('That name is taken.')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('deletes only on the second press', async () => {
    open(REVIEWER)
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(api.deleteAgent).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: /its cards stay/ }))
    expect(api.deleteAgent).toHaveBeenCalledWith('agent-1')
  })
})
