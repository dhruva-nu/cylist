import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Person } from '../api/client'
import { daysStalled, isBlocked, isStalled, waitingOnShort } from './stall'

const person = (name: string) => ({ name }) as Person

describe('which cards are stopped', () => {
  it('counts on hold and blocked, and only blocked as blocked', () => {
    expect(isStalled({ status: 'hold', finished_at: null })).toBe(true)
    expect(isBlocked({ status: 'hold', finished_at: null })).toBe(false)
    expect(isBlocked({ status: 'blocked', finished_at: null })).toBe(true)
    expect(isStalled({ status: 'active', finished_at: null })).toBe(false)
    expect(isStalled({ status: 'cancelled', finished_at: null })).toBe(false)
  })

  it('leaves out a finished card, whatever status it finished with', () => {
    expect(isStalled({ status: 'blocked', finished_at: '2026-12-01T10:00:00Z' })).toBe(false)
  })
})

describe('how long a card has been stopped', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 24, 9, 0))
  })
  afterEach(() => vi.useRealTimers())

  it('counts calendar days, not periods of 24 hours', () => {
    expect(daysStalled(new Date(2026, 11, 24, 8, 0).toISOString())).toBe(0)
    expect(daysStalled(new Date(2026, 11, 23, 23, 0).toISOString())).toBe(1)
    expect(daysStalled(new Date(2026, 11, 21, 12, 0).toISOString())).toBe(3)
  })

  it('is never negative when the server is a little ahead', () => {
    expect(daysStalled(new Date(2026, 11, 25, 0, 1).toISOString())).toBe(0)
  })
})

describe('who a card is waiting on', () => {
  it('names the first and counts the rest', () => {
    expect(waitingOnShort([])).toBe('')
    expect(waitingOnShort([person('Priya R')])).toBe('Priya')
    expect(waitingOnShort([person('Priya R'), person('Lena W')])).toBe('Priya +1')
  })
})
