// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { queryKeys } from '../api/queries'
import { usePermissions } from './usePermissions'

import '../test/dom'

it('answers with the same function until what the reader may do changes', async () => {
  // Pages keep it in a context that memoised rows read: a new one on every
  // render draws all of them again.
  const client = new QueryClient({
    defaultOptions: {
      queries: { queryFn: () => new Promise(() => undefined), staleTime: Infinity },
    },
  })
  const grid = (mine: string[]) => client.setQueryData(queryKeys.permissions('ATL'), { mine })
  grid(['tasks'])
  const { result, rerender } = renderHook(() => usePermissions('ATL'), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
  const first = result.current
  rerender()
  expect(result.current).toBe(first)

  act(() => void grid(['comments']))
  await waitFor(() => expect(result.current('tasks')).toBe(false))
})
