// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from '../../api/http'
import { FakeMeetings } from './testing/fakeMeetings'
import { fetchLines, type LinePages } from './useMeetings'

let fake: FakeMeetings

beforeEach(() => {
  fake = new FakeMeetings()
  fake.meeting()
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) =>
    Promise.resolve(fake.respond(init?.method ?? 'GET', url.slice(API_BASE.length))),
  )
  for (let index = 0; index < 230; index += 1) fake.say(`Line ${index}`)
})

const read = (previous?: LinePages) => fetchLines('m1', previous)
const said = ({ pages }: LinePages) => pages.flatMap(({ items }) => items.map(({ text }) => text))

describe('reading the lines of a meeting', () => {
  it('reads all of them, in the order they were said', async () => {
    const lines = said(await read())
    expect(lines).toHaveLength(230)
    expect(lines.at(-1)).toBe('Line 229')
  })

  it('reads only the end again, and finds what was added and what grew', async () => {
    const before = await read()
    fake.asked.length = 0
    Object.assign(fake.lines[229] ?? {}, { text: 'Line 229, and more' })
    fake.say('Line 230')

    const lines = said(await read(before))
    expect(fake.asked).toHaveLength(1)
    expect(lines.slice(-2)).toEqual(['Line 229, and more', 'Line 230'])
    expect(lines).toHaveLength(231)
  })

  it('goes back as far as a line that is still being checked', async () => {
    const checking = fake.lines[20]
    if (checking) checking.state = 'checking'
    const before = await read()
    if (checking) checking.state = 'not_checked'

    const [first] = (await read(before)).pages
    expect(first?.items[20]?.state).toBe('not_checked')
  })

  it('starts over when the lines it had have been deleted', async () => {
    const before = await read()
    fake.lines.length = 0
    expect(said(await read(before))).toEqual([])
  })
})
