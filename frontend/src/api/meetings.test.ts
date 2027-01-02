import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { meetingsApi } from './meetings'

/** A line that takes the question and never brings an answer. */
let signals: AbortSignal[]

beforeEach(() => {
  vi.useFakeTimers()
  signals = []
  vi.stubGlobal('fetch', (_url: string, { signal }: RequestInit) => {
    if (signal) signals.push(signal)
    return new Promise((_resolve, reject) =>
      signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError'))),
    )
  })
})
afterEach(() => vi.useRealTimers())

describe.each([
  ['the meeting', (signal?: AbortSignal) => meetingsApi.getMeeting('m1', signal)],
  ['its lines', (signal?: AbortSignal) => meetingsApi.listMeetingLines('m1', null, signal)],
  ['its changes', (signal?: AbortSignal) => meetingsApi.listMeetingChanges('m1', signal)],
  ['its questions', (signal?: AbortSignal) => meetingsApi.listMeetingQuestions('m1', signal)],
])('a read of %s that hangs', (_what, read) => {
  it('is given up after five seconds, as a failure', async () => {
    const outcome = expect(read()).rejects.toMatchObject({ code: 'network_error' })
    await vi.advanceTimersByTimeAsync(4_900)
    expect(signals[0]?.aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(200)
    expect(signals[0]?.aborted).toBe(true)
    await outcome
  })

  it('can still be called off before that', async () => {
    const caller = new AbortController()
    const outcome = expect(read(caller.signal)).rejects.toThrow()
    caller.abort()
    expect(signals[0]?.aborted).toBe(true)
    await outcome
    expect(vi.getTimerCount()).toBe(0)
  })
})

it('gives every page of a long list its own five seconds', async () => {
  vi.stubGlobal('fetch', async (url: string) => {
    await new Promise((resolve) => setTimeout(resolve, 3_000))
    const second = url.includes('after=c1')
    return Response.json({ items: [{ id: second ? 'c2' : 'c1' }], next: second ? null : 'c1' })
  })
  const read = meetingsApi.listMeetingChanges('m1')
  await vi.advanceTimersByTimeAsync(6_000)
  expect(await read).toHaveLength(2)
})
