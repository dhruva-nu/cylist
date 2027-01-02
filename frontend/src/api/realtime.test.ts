import frames from './fixtures/board-frames.json'
import { describe, expect, it } from 'vitest'
import { backoffDelay, boardSocketUrl, CLOSE, isFinal, parseEvent } from './realtime'

const at = (protocol: string, host: string) => ({ protocol, host }) as Location

describe('boardSocketUrl', () => {
  it('follows the scheme the page was served over', () => {
    expect(boardSocketUrl('ATL', at('https:', 'cylist.example'))).toBe(
      'wss://cylist.example/api/v1/projects/ATL/board/ws',
    )
    expect(boardSocketUrl('ATL', at('http:', 'localhost:5173'))).toBe(
      'ws://localhost:5173/api/v1/projects/ATL/board/ws',
    )
  })

  it('lives under the base path in a dev slot', () => {
    expect(boardSocketUrl('ATL', at('https:', 'box.ts.net:9443'), '/dev_1')).toBe(
      'wss://box.ts.net:9443/dev_1/api/v1/projects/ATL/board/ws',
    )
  })

  it('escapes a key that would otherwise change the path', () => {
    expect(boardSocketUrl('a/b', at('https:', 'x'))).toContain('/projects/a%2Fb/board/ws')
  })
})

describe('backoffDelay', () => {
  const middle = () => 0.5

  it('doubles up to a ceiling', () => {
    const flat = [0, 1, 2, 3, 4, 5, 6, 10].map((n) => backoffDelay(n, middle))
    expect(flat).toEqual([500, 1000, 2000, 4000, 8000, 15000, 15000, 15000])
  })

  it('spreads either side, so tabs do not return in lockstep', () => {
    expect(backoffDelay(0, () => 0)).toBe(400)
    expect(backoffDelay(0, () => 1)).toBe(600)
  })
})

describe('isFinal', () => {
  it('gives up only when retrying cannot help', () => {
    expect(isFinal(CLOSE.UNAUTHORIZED)).toBe(true)
    // A board that is gone may come back; a server that dropped us certainly
    // may. Neither is a reason to stop.
    expect(isFinal(CLOSE.NOT_FOUND)).toBe(false)
    expect(isFinal(1006)).toBe(false)
  })
})

describe('parseEvent', () => {
  it('reads the three messages the server sends', () => {
    expect(parseEvent('{"type":"ready"}')).toEqual({ type: 'ready' })
    expect(parseEvent('{"type":"board.changed","at":"2026-09-10T12:00:00Z"}')).toEqual({
      type: 'board.changed',
      at: '2026-09-10T12:00:00Z',
      // A server that names nothing is read as "anything changed".
      changed: null,
    })
    expect(parseEvent('{"type":"error","code":"unauthorized","message":"no"}')).toEqual({
      type: 'error',
      code: 'unauthorized',
      message: 'no',
    })
  })

  it("reads an agent feed's doorbell, which names its card", () => {
    expect(parseEvent('{"type":"agent.feed","task_id":"t-1","at":"2026-10-12T14:31:02Z"}')).toEqual(
      { type: 'agent.feed', task_id: 't-1', at: '2026-10-12T14:31:02Z' },
    )
  })

  it("reads a meeting's doorbell, which names the meeting and says nothing of the words", () => {
    expect(
      parseEvent('{"type":"meeting.changed","meeting_id":"m-1","at":"2026-10-12T14:31:02Z"}'),
    ).toEqual({ type: 'meeting.changed', meeting_id: 'm-1', at: '2026-10-12T14:31:02Z' })
  })

  it('ignores a feed doorbell that does not say which card', () => {
    expect(parseEvent('{"type":"agent.feed"}')).toBeNull()
    expect(parseEvent('{"type":"agent.feed","task_id":""}')).toBeNull()
  })

  it('ignores anything it does not recognise rather than throwing', () => {
    // A newer server may send messages this build has never heard of, and a
    // board that crashed on one would be a board that cannot be deployed to
    // ahead of its clients.
    expect(parseEvent('{"type":"something.new"}')).toBeNull()
    expect(parseEvent('not json')).toBeNull()
    expect(parseEvent('null')).toBeNull()
    expect(parseEvent(new Blob())).toBeNull()
  })
})

describe('the frames the server sends', () => {
  // `backend/tests/test_board_frames.py` holds the server to this file, so what
  // is parsed here is what is actually sent.
  const sent = frames as Record<string, Record<string, unknown>>

  it.each(Object.entries(sent))('parses %s', (_name, frame) => {
    const parsed = parseEvent(JSON.stringify(frame))

    expect(parsed).not.toBeNull()
    expect(parsed?.type).toBe(frame.type)
  })

  it('reads the hint a changed frame names', () => {
    const parsed = parseEvent(JSON.stringify(sent['changed, naming two things']))

    expect(parsed).toMatchObject({
      type: 'board.changed',
      changed: [
        { entity_type: 'task', entity_id: 'a' },
        { entity_type: 'goal', entity_id: 'b' },
      ],
    })
  })

  it('reads a changed frame that names nothing as "anything"', () => {
    expect(parseEvent(JSON.stringify(sent['changed, naming nothing']))).toMatchObject({
      changed: null,
    })
  })

  it.each([
    ['not JSON', 'ready'],
    ['not an object', '"ready"'],
    ['no type', '{"at":"now"}'],
    ['an unknown type', '{"type":"board.exploded"}'],
    ['a feed doorbell for no card', '{"type":"agent.feed","at":"now"}'],
    ['a meeting that is not named', '{"type":"meeting.changed","at":"now"}'],
  ])('drops a frame that is %s', (_name, data) => {
    expect(parseEvent(data)).toBeNull()
  })
})
