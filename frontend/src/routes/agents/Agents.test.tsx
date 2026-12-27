// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from '../../api/http'
import { router } from '../../router'
import { FakeWebSocket, mountPage } from '../../test/dom'

const ANSWERS: Record<string, unknown> = {
  '/me': { person: null, scopes: [] },
  '/voice': { enabled: false, live: null },
  '/projects/ATL/tasks': { columns: [] },
  '/projects/ATL/agents': { items: [], next: null },
  '/projects/ATL/agent-workflows': { items: [], next: null },
  '/projects/ATL/agent-triggers': { items: [], next: null },
  '/projects/ATL/skills': { items: [], next: null },
}

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const answer = ANSWERS[url.slice(API_BASE.length).split('?')[0] ?? '']
      return Promise.resolve(
        answer
          ? Response.json(answer)
          : Response.json({ error: { code: 'not_found', message: 'Not here.' } }, { status: 404 }),
      )
    }),
  )
  FakeWebSocket.install()
})

async function open(path: string) {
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
  return screen.findByRole('navigation', { name: 'Agents' })
}

/** The headings under the page's own: one, whichever part is open. */
const parts = () =>
  within(screen.getByRole('main'))
    .getAllByRole('heading', { level: 2 })
    .map((heading) => heading.textContent?.replace(/\d+$/, ''))

const lit = (nav: HTMLElement) =>
  within(nav)
    .getAllByRole('link')
    .filter((link) => link.getAttribute('aria-current') === 'page')
    .map((link) => link.textContent)

describe('the Agents page', () => {
  it('opens on the sessions, and shows one part at a time', async () => {
    const nav = await open('/p/ATL/agents')
    expect(parts()).toEqual(['Sessions'])
    expect(lit(nav)).toEqual(['Sessions'])

    await userEvent.click(within(nav).getByRole('link', { name: 'Workflows' }))
    await waitFor(() => expect(parts()).toEqual(['Workflows']))
    expect(lit(nav)).toEqual(['Workflows'])
    expect(router.state.location.href).toBe('/p/ATL/agents?show=workflows')
  })

  it('opens on the part in the address, and on the first for one there is none of', async () => {
    await open('/p/ATL/agents?show=triggers')
    await waitFor(() => expect(parts()).toEqual(['Triggers']))

    act(() => router.history.push('/p/ATL/agents?show=nonsense'))
    await waitFor(() => expect(parts()).toEqual(['Sessions']))
  })

  it('leads from an empty Triggers to the agents it needs', async () => {
    await open('/p/ATL/agents?show=triggers')
    await userEvent.click(await screen.findByRole('link', { name: 'team agents' }))
    await waitFor(() => expect(parts()).toEqual(['Team agents']))
  })
})
