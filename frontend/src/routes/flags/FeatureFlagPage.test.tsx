// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type * as ClientModule from '../../api/client'
import { api, ApiError, type FeatureFlag } from '../../api/client'
import { FeatureFlagPage } from './FeatureFlagPage'

import { mountPage } from '../../test/dom'

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>()
  return {
    ...actual,
    api: {
      ...actual.api,
      listFlags: vi.fn(),
      listFlagTargets: vi.fn(),
      searchFlagSubjects: vi.fn(),
      flagSignIn: vi.fn(),
      addFlagTarget: vi.fn(),
      removeFlagTarget: vi.fn(),
      setFlagEnabled: vi.fn(),
    },
  }
})

const FLAG: FeatureFlag = {
  id: 'flag-1',
  key: 'new-board',
  description: 'The new board.',
  enabled: true,
  people_count: 1,
  project_count: 0,
}

const refused = new ApiError(401, 'unauthorized', 'Sign in with the feature flag password.')

let client: QueryClient

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.mocked(api.listFlags).mockResolvedValue([FLAG])
  vi.mocked(api.listFlagTargets).mockResolvedValue({
    items: [{ id: 't-1', person_id: 'p-1', project_id: null, name: 'Aditi K' }],
    next: null,
  })
  vi.mocked(api.searchFlagSubjects).mockImplementation((_flagId, kind) =>
    Promise.resolve(
      kind === 'projects'
        ? { items: [{ id: 'pr-1', name: 'Atlas', target_id: null }], next: null }
        : { items: [{ id: 'p-1', name: 'Aditi K', target_id: 't-1' }], next: 'p-1' },
    ),
  )
  vi.mocked(api.flagSignIn).mockResolvedValue({ ok: true })
  vi.mocked(api.addFlagTarget).mockResolvedValue(FLAG)
  vi.mocked(api.removeFlagTarget).mockResolvedValue({ ok: true })
  vi.mocked(api.setFlagEnabled).mockResolvedValue(FLAG)
})

afterEach(() => {
  client.clear()
  vi.mocked(api.listFlags).mockReset()
})

function open() {
  const { app } = mountPage()
  render(
    <QueryClientProvider client={client}>
      <FeatureFlagPage />
    </QueryClientProvider>,
    { container: app },
  )
}

describe('the feature flag page', () => {
  it('asks for a password and nothing else, then shows the flags', async () => {
    vi.mocked(api.listFlags).mockRejectedValueOnce(refused)
    open()

    await userEvent.type(await screen.findByLabelText('Password'), 'cylist-flag-dev')
    expect(screen.queryByLabelText('Email')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Open' }))

    expect(await screen.findByText('new-board')).toBeTruthy()
    expect(api.flagSignIn).toHaveBeenCalledWith('cylist-flag-dev')
  })

  it('opens a flag as a card of who it is on for, and nobody else', async () => {
    open()
    await userEvent.click(await screen.findByRole('button', { name: /new-board/ }))

    expect(screen.getByText('On for 1 person.')).toBeTruthy()
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Aditi K' }))

    await waitFor(() => {
      expect(api.removeFlagTarget).toHaveBeenCalledWith('t-1')
    })
    expect(api.searchFlagSubjects).not.toHaveBeenCalled()
  })

  it('adds and removes by searching, and says when there are more than it shows', async () => {
    open()
    await userEvent.click(await screen.findByRole('button', { name: /new-board/ }))
    await userEvent.type(screen.getByLabelText('Add a person or project'), 'a')

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Atlas' }))
    const ticked = screen.getByRole<HTMLInputElement>('checkbox', { name: 'Aditi K' })
    expect(ticked.checked).toBe(true)
    await userEvent.click(ticked)

    await waitFor(() => {
      expect(api.addFlagTarget).toHaveBeenCalledWith('flag-1', { project_id: 'pr-1' })
      expect(api.removeFlagTarget).toHaveBeenCalledWith('t-1')
    })
    expect(screen.getByText(/Type more of the name/)).toBeTruthy()
  })

  it('never shows a row that does not match what is typed', async () => {
    open()
    await userEvent.click(await screen.findByRole('button', { name: /new-board/ }))
    const search = screen.getByLabelText('Add a person or project')
    await userEvent.type(search, 'a')
    await screen.findByRole('checkbox', { name: 'Aditi K' })
    vi.mocked(api.searchFlagSubjects).mockReturnValue(new Promise(() => undefined))

    await userEvent.type(search, 't')

    expect(screen.getByRole('checkbox', { name: 'Atlas' })).toBeTruthy()
    expect(screen.queryByRole('checkbox', { name: 'Aditi K' })).toBeNull()
  })

  it('switches a flag off from its row, without opening it', async () => {
    open()

    await userEvent.click(await screen.findByRole('switch', { name: 'new-board on' }))

    await waitFor(() => {
      expect(api.setFlagEnabled).toHaveBeenCalledWith('flag-1', false)
    })
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
