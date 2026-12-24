// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { CHIME_MS, chimeTask, useIsChiming } from './chimes'

describe('chimeTask', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('rings a card, then stops', () => {
    const { result } = renderHook(() => useIsChiming('t1'))
    expect(result.current).toBe(false)
    act(() => {
      chimeTask('t1')
    })
    expect(result.current).toBe(true)
    act(() => {
      vi.advanceTimersByTime(CHIME_MS)
    })
    expect(result.current).toBe(false)
  })
})
