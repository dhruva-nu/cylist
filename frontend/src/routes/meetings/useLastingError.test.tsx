// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/http'
import { useLastingError } from './useLastingError'

import '../../test/dom'

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

const lost = new ApiError(0, 'network_error', 'Cannot reach it.')
const well = { error: null, errorUpdatedAt: 0, dataUpdatedAt: 1 }
const failed = { error: lost, errorUpdatedAt: 2, dataUpdatedAt: 1 }
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
const watch = (read: Parameters<typeof useLastingError>[0]) =>
  renderHook(useLastingError, { initialProps: read })

it('says nothing of a failure that is soon over', async () => {
  const { result, rerender } = watch(failed)
  await pass(10_000)
  expect(result.current).toBeNull()
  rerender({ error: null, errorUpdatedAt: 2, dataUpdatedAt: 3 })
  await pass(60_000)
  expect(result.current).toBeNull()
})

it('says what is wrong once it has failed for a while, and until it is read', async () => {
  const { result, rerender } = watch(failed)
  // Failing again is not a new failure, and asking again is not the end of it.
  await pass(8_000)
  rerender({ ...failed, errorUpdatedAt: 3 })
  rerender({ error: null, errorUpdatedAt: 3, dataUpdatedAt: 1 })
  await pass(8_000)
  expect(result.current).toBe(lost)
  rerender({ error: null, errorUpdatedAt: 3, dataUpdatedAt: 4 })
  expect(result.current).toBeNull()
  // The next one is given its own while.
  rerender({ error: lost, errorUpdatedAt: 5, dataUpdatedAt: 4 })
  expect(result.current).toBeNull()
})

it('says at once what asking again will not change', () => {
  const refused = new ApiError(403, 'forbidden', 'Not yours.')
  expect(watch({ ...failed, error: refused }).result.current).toBe(refused)
  expect(watch(well).result.current).toBeNull()
})
