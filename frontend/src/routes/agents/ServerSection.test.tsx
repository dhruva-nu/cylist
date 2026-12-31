// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  api,
  type AgentCredential,
  type AgentRun,
  type ProjectPermissions,
  type ProjectServer,
} from '../../api/client'
import { mountPage } from '../../test/dom'
import { Server } from './ServerSection'

const SERVER: ProjectServer = {
  available: true,
  enabled: false,
  harnesses: ['claude', 'codex'],
  repo_url: 'https://github.com/acme/atlas',
  base_branch: 'main',
  token_hint: 'wxyz',
  updated_at: '2027-01-01T10:00:00Z',
}
const EMPTY = { ...SERVER, repo_url: null, base_branch: null, token_hint: null }
const KEY: AgentCredential = {
  harness: 'claude',
  secret_hint: 'abcd',
  created_at: '2027-01-01T10:00:00Z',
  updated_at: '2027-01-01T10:00:00Z',
}

function show(
  server: ProjectServer,
  { manages = true, mine = [] as AgentCredential[], shared = [] as AgentCredential[] } = {},
) {
  vi.spyOn(api, 'getProjectServer').mockResolvedValue(server)
  vi.spyOn(api, 'getPermissions').mockResolvedValue({ may_manage: manages } as ProjectPermissions)
  vi.spyOn(api, 'listAgentKeys').mockImplementation((owner) =>
    Promise.resolve('mine' in owner ? mine : shared),
  )
  vi.spyOn(api, 'listServerRuns').mockResolvedValue([
    {
      id: 'r1',
      agent_name: 'UX',
      task_reference: 'ATL-1',
      state: 'running',
      created_at: '2027-01-01T10:00:00Z',
      started_at: '2027-01-01T10:01:00Z',
      requested_by_name: 'Aditi K',
    } as AgentRun,
  ])
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Server projectKey="ATL" announce={() => {}} />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
}

const button = (name: string) => screen.findByRole('button', { name })

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('the Server tab', () => {
  it('adds a repository, in the address the server takes', async () => {
    const save = vi.spyOn(api, 'saveProjectServer').mockResolvedValue(SERVER)
    show(EMPTY)
    await userEvent.click(await button('Add repository'))
    await userEvent.type(
      screen.getByLabelText('GitHub repository'),
      ' https://github.com/acme/atlas.git/ ',
    )
    const submit = screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })
    expect(submit.disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('GitHub token'), 'github_pat_long_enough')
    await userEvent.click(submit)
    expect(save).toHaveBeenCalledWith('ATL', {
      enabled: true,
      repo_url: 'https://github.com/acme/atlas',
      base_branch: 'main',
      repo_token: 'github_pat_long_enough',
    })
  })

  it.each([
    ['git@github.com:acme/atlas.git', 'https://github.com/acme/atlas'],
    ['acme/atlas.js', 'https://github.com/acme/atlas.js'],
    ['github.com/acme/atlas/', 'https://github.com/acme/atlas'],
    ['https://gitlab.com/acme/atlas', null],
    ['https://github.com/acme', null],
  ])('takes %s as %s', async (typed, taken) => {
    const save = vi.spyOn(api, 'saveProjectServer').mockResolvedValue(SERVER)
    show(EMPTY)
    await userEvent.click(await button('Add repository'))
    await userEvent.type(screen.getByLabelText('GitHub repository'), typed)
    await userEvent.type(screen.getByLabelText('GitHub token'), 'github_pat_long_enough')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    if (taken) expect(save.mock.calls[0]?.[1].repo_url).toBe(taken)
    else {
      expect(await screen.findByText(/Give a repository on GitHub/)).toBeTruthy()
      expect(save).not.toHaveBeenCalled()
    }
  })

  it('keeps the token when only the branch changes, and asks for one for another repository', async () => {
    const save = vi.spyOn(api, 'saveProjectServer').mockResolvedValue(SERVER)
    show(SERVER)
    await userEvent.click(await button('Edit'))
    const url = screen.getByLabelText('GitHub repository')
    const submit = screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })
    await userEvent.type(url, '2')
    expect(submit.disabled).toBe(true)
    await userEvent.type(url, '{Backspace}')
    await userEvent.clear(screen.getByLabelText('Base branch'))
    await userEvent.type(screen.getByLabelText('Base branch'), 'staging')
    await userEvent.click(submit)
    expect(save).toHaveBeenCalledWith('ATL', {
      enabled: false,
      repo_url: 'https://github.com/acme/atlas',
      base_branch: 'staging',
    })
  })

  it('turns on from the page', async () => {
    const save = vi.spyOn(api, 'saveProjectServer').mockResolvedValue({ ...SERVER, enabled: true })
    show(SERVER)
    await userEvent.click(await button('Turn on'))
    expect(save.mock.calls[0]?.[1]).toMatchObject({ enabled: true, base_branch: 'main' })
  })

  it('says so where this Cylist cannot start agents, and still takes the repository', async () => {
    show({ ...SERVER, available: false })
    expect(await screen.findByText(/can't start agents on its server yet/)).toBeTruthy()
    expect(await button('Edit')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Turn on' })).toBeNull()
  })

  it('leaves the repository and shared keys to an admin, and your own to you', async () => {
    show(SERVER, { manages: false, shared: [KEY] })
    expect(await button('Add Your Claude key')).toBeTruthy()
    expect(await screen.findByText(/Ends in abcd/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Shared/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
  })

  it('saves a shared key as the project’s, and deletes your own as yours', async () => {
    const save = vi.spyOn(api, 'saveAgentKey').mockResolvedValue(KEY)
    const remove = vi.spyOn(api, 'deleteAgentKey').mockResolvedValue({ ok: true })
    show(SERVER, { mine: [KEY] })
    await userEvent.click(await button('Add Shared Codex key'))
    await userEvent.type(screen.getByLabelText('Shared Codex key'), 'sk-1{Enter}')
    expect(await screen.findByText('That is too short to be an API key.')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Shared Codex key'), '23456789012345678901{Enter}')
    expect(save).toHaveBeenCalledWith({ projectKey: 'ATL' }, 'codex', 'sk-123456789012345678901')

    await userEvent.click(await button('Delete Your Claude key'))
    await userEvent.click(await button('Delete'))
    expect(remove).toHaveBeenCalledWith({ mine: true }, 'claude')
  })

  it('lists what is there now', async () => {
    show(SERVER)
    expect(await screen.findByText('UX on ATL-1')).toBeTruthy()
    expect(await button('Open ATL-1')).toBeTruthy()
  })
})
