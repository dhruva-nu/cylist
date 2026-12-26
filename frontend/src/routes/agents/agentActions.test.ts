import { describe, expect, it } from 'vitest'
import type { Task } from '../../api/client'
import { AGENT_ACTIONS, actionLabels, canTake, runCommand, toggled } from './agentActions'

describe('actions', () => {
  it('are worded in the form’s order, however they are held', () => {
    expect(actionLabels(['comment', 'read_files'])).toEqual(['Read files', 'Comment'])
  })

  it('toggle on and off without disturbing the rest', () => {
    expect(toggled(['comment'], 'read_files')).toEqual(['read_files', 'comment'])
    expect(toggled(['read_files', 'comment'], 'read_files')).toEqual(['comment'])
  })

  it('are each offered once', () => {
    expect(new Set(AGENT_ACTIONS.map((action) => action.value)).size).toBe(AGENT_ACTIONS.length)
  })
})

describe('canTake', () => {
  const open: Pick<Task, 'agent_id' | 'finished_at' | 'status'> = {
    agent_id: null,
    finished_at: null,
    status: 'active',
  }

  it('offers open cards, another agent’s among them', () => {
    expect(canTake(open, 'a')).toBe(true)
    expect(canTake({ ...open, agent_id: 'b' }, 'a')).toBe(true)
  })

  it('does not offer its own, finished or cancelled cards', () => {
    expect(canTake({ ...open, agent_id: 'a' }, 'a')).toBe(false)
    expect(canTake({ ...open, finished_at: '2026-01-01T00:00:00Z' }, 'a')).toBe(false)
    expect(canTake({ ...open, status: 'cancelled' }, 'a')).toBe(false)
  })
})

describe('runCommand', () => {
  it('runs a card by its reference, and a sub-task not at all', () => {
    expect(runCommand({ reference: 'ATL-41', parent_id: null })).toBe('cylist run ATL-41')
    expect(runCommand({ reference: 'ATL-41-2', parent_id: 'x' })).toBeNull()
  })
})
