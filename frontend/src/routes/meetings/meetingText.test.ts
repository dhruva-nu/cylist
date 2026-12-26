import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MeetingChange, MeetingQuestion } from '../../api/client'
import {
  addLine,
  byCard,
  cardState,
  changedCards,
  changesOnCards,
  clock,
  lengthOf,
  marked,
  nameOf,
  rowOf,
} from './meetingText'
import { FakeMeetings, part } from './testing/fakeMeetings'

const COLUMNS = [
  { id: 'todo', name: 'Todo' },
  { id: 'done', name: 'Done' },
]

describe('the clock', () => {
  it.each([
    [0, '0:00'],
    [125_900, '2:05'],
    [3_723_000, '1:02:03'],
    [-5, '0:00'],
  ])('reads %i ms as %s', (ms, text) => expect(clock(ms)).toBe(text))

  it.each([
    [20_000, 'under a minute'],
    [180_000, '3 min'],
    [3_600_000, '1 h'],
    [3_900_000, '1 h 5 min'],
    // Rounded before it is divided, or this is "60 min".
    [3_590_000, '1 h'],
  ])('says how long %i ms was: %s', (ms, text) => expect(lengthOf(ms)).toBe(text))
})

describe('the counts', () => {
  it.each([
    [9, 5, '9 changes on 5 cards'],
    [1, 1, '1 change on 1 card'],
    [0, 0, 'Nothing was changed on the board'],
  ])('are the server’s: %i on %i', (change_count, card_count, text) => {
    expect(changesOnCards({ change_count, card_count })).toBe(text)
  })
})

describe('the words behind a change', () => {
  const LINE = 'Fine, it’ll slip to Monday, and block it.'
  const picked = (...quotes: (string | null)[]) =>
    marked(LINE, quotes)
      .filter((stretch) => stretch.marked)
      .map((stretch) => stretch.text)

  it('are marked, and the line is otherwise as it was said', () => {
    expect(picked('slip to Monday')).toEqual(['slip to Monday'])
    expect(
      marked(LINE, ['slip to Monday', 'block it'])
        .map(({ text }) => text)
        .join(''),
    ).toBe(LINE)
  })

  it('are one mark where they overlap or one holds the other', () => {
    expect(picked('slip to', 'to Monday')).toEqual(['slip to Monday'])
    expect(picked('it’ll slip to Monday', 'slip')).toEqual(['it’ll slip to Monday'])
    expect(picked('slip', 'slip')).toEqual(['slip'])
  })

  it('mark nothing when they are gone, empty or not in the line', () => {
    expect(picked(null, '', 'Tuesday')).toEqual([])
  })
})

describe('a change in words', () => {
  it('says what a date and a person were, and what they are', () => {
    expect(rowOf(part('due_date', { before: '2026-12-18', after: '2026-12-21' }))).toEqual({
      label: 'Due',
      from: 'Fri 18 Dec',
      to: 'Mon 21 Dec',
    })
    expect(rowOf(part('due_date', { before: '2026-12-18' })).to).toBe('No date')
    expect(rowOf(part('assignee', { before: 'Aditi' })).to).toBe('Nobody')
  })

  it('gives a status its reason, and whoever it waits on', () => {
    const blocked = part('status', {
      before: 'active',
      after: 'blocked',
      text: 'No reply',
      waiting_on: ['Aditi', 'Rahul'],
    })
    expect(rowOf(blocked)).toEqual({
      label: 'Status',
      from: 'Active',
      to: 'Blocked: No reply (waiting on Aditi, Rahul)',
    })
  })

  it('names what an undo button undoes', () => {
    const fake = new FakeMeetings()
    const line = fake.say('It slips.')
    expect(nameOf(fake.change(line))).toBe('due date on ATL-41')
    expect(nameOf(fake.change(line, { is_new_card: true }))).toBe('new card ATL-41')
  })

  it('asks with the date only where one was heard', () => {
    const question = { title: 'Check it', due_date: null } as MeetingQuestion
    expect(addLine(question)).toBe('Add “Check it”?')
    expect(addLine({ ...question, due_date: '2026-12-22' })).toBe('Add “Check it”, due Tue 22 Dec?')
  })
})

describe('a card in the rail', () => {
  beforeEach(() => void vi.useFakeTimers({ now: new Date('2026-12-18T10:00:00') }))
  afterEach(() => void vi.useRealTimers())

  const task = {
    status: 'active',
    agent_session: null,
    next_due_date: null,
    finished_at: null,
    column_id: 'todo',
  } as Parameters<typeof cardState>[0]
  const working = { state: 'working' } as typeof task.agent_session

  it.each([
    ['its column', {}, 'Todo', 'plain'],
    ['when it is due', { next_due_date: '2026-12-21' }, 'Due Mon 21 Dec', 'plain'],
    ['that it is late', { next_due_date: '2026-12-10' }, 'Overdue', 'blocked'],
    [
      'the agent before the date',
      { agent_session: working, next_due_date: '2026-12-10' },
      'Agent working',
      'agent',
    ],
    [
      'that it is blocked before all else',
      { status: 'blocked' as const, agent_session: working },
      'Blocked',
      'blocked',
    ],
    [
      'that it is done, and not that it was late',
      { finished_at: '2026-12-11T00:00:00Z', next_due_date: '2026-12-10', column_id: 'done' },
      'Done',
      'ok',
    ],
  ])('says %s', (_what, given, text, tone) => {
    expect(cardState({ ...task, ...given }, COLUMNS)).toEqual({ text, tone })
  })
})

describe('changes by card', () => {
  const made = () => {
    const fake = new FakeMeetings()
    const line = fake.say('All of it.')
    const other = { task_id: 'task-35', task_reference: 'ATL-35', task_title: 'Webhooks' }
    return [fake.change(line), fake.change(line, other), fake.change(line)] as MeetingChange[]
  }

  it('keeps each card where it first came up, with all that was done to it', () => {
    const cards = byCard(made())
    expect(cards.map(({ reference }) => reference)).toEqual(['ATL-41', 'ATL-35'])
    expect(cards.map(({ changes }) => changes.length)).toEqual([2, 1])
  })

  it('lists the latest changed first in the rail, and none whose changes were undone', () => {
    const changes = made()
    expect(changedCards(changes).map(({ reference }) => reference)).toEqual(['ATL-41', 'ATL-35'])
    Object.assign(changes[2] ?? {}, { status: 'undone' })
    expect(changedCards(changes).map(({ reference }) => reference)).toEqual(['ATL-35', 'ATL-41'])
    Object.assign(changes[0] ?? {}, { status: 'undone' })
    expect(changedCards(changes).map(({ reference }) => reference)).toEqual(['ATL-35'])
  })
})
