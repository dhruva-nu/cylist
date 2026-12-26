import { describe, expect, it } from 'vitest'
import { pollEvery } from './useMeetings'

describe('how often a meeting is asked about without a socket', () => {
  it('is often while it is live, however long that has been', () => {
    expect(pollEvery('live', 0)).toBe(2_500)
    expect(pollEvery('live', 3_600_000)).toBe(2_500)
  })

  it.each(['paused', 'ended'] as const)(
    'stays often while the last lines before it was %s are gone through',
    (phase) => expect(pollEvery(phase, 16_000)).toBe(2_500),
  )

  it('is slower once it is only waiting for Resume, and stops once it is over', () => {
    expect(pollEvery('paused', 20_000)).toBe(10_000)
    expect(pollEvery('ended', 20_000)).toBe(false)
  })

  it('is not at all for a meeting not read yet', () => {
    expect(pollEvery(undefined, 0)).toBe(false)
  })
})
