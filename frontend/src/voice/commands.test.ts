import { describe, expect, it } from 'vitest'
import { parseCommand } from './commands'

const MOVE = {
  type: 'propose',
  proposal_id: 'p1',
  kind: 'move',
  card_ref: 'ATL-41',
  summary: 'move ATL-41 to Done?',
  confirm_label: 'Move to Done',
}

describe('parseCommand', () => {
  it('reads each command the page knows', () => {
    expect(parseCommand({ type: 'open', kind: 'card', ref: 'ATL-41' })).toEqual({
      type: 'open',
      open: { kind: 'card', ref: 'ATL-41' },
    })
    const onHwl = (open: object) => parseCommand({ type: 'open', project_key: 'HWL', ...open })
    expect(onHwl({ kind: 'board', ref: null })).toEqual({
      type: 'open',
      open: { kind: 'board', projectKey: 'HWL', status: null, board: null },
    })
    expect(onHwl({ kind: 'board', status: 'blocked', board: 'general' })).toEqual({
      type: 'open',
      open: { kind: 'board', projectKey: 'HWL', status: 'blocked', board: 'general' },
    })
    expect(onHwl({ kind: 'report', day: '2026-12-25' })).toEqual({
      type: 'open',
      open: { kind: 'report', projectKey: 'HWL', day: '2026-12-25' },
    })
    expect(onHwl({ kind: 'report', day: 'yesterday' })).toBeNull()
    const docId = '01a2c5ee-860d-7150-95c2-39776d638887'
    expect(onHwl({ kind: 'doc', ref: docId, section: 'Retries' })).toEqual({
      type: 'open',
      open: { kind: 'doc', projectKey: 'HWL', docId, section: 'Retries' },
    })
    expect(onHwl({ kind: 'doc', ref: docId })).toMatchObject({ open: { section: null } })
    expect(onHwl({ kind: 'doc', ref: '../vault' })).toBeNull()
    expect(onHwl({ kind: 'today' })).toEqual({
      type: 'open',
      open: { kind: 'today', projectKey: 'HWL' },
    })
    expect(parseCommand({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' })).toEqual({
      type: 'look',
      target: 'card:ATL-41',
      label: 'ATL-41',
    })
    expect(parseCommand({ type: 'clear_look' })).toEqual({ type: 'clear_look' })
    expect(parseCommand({ type: 'lookup', label: 'get_task ATL-41' })).toEqual({
      type: 'lookup',
      label: 'get_task ATL-41',
    })
    expect(parseCommand({ type: 'proposal_closed', proposal_id: 'p1', outcome: 'stale' })).toEqual({
      type: 'proposal_closed',
      proposalId: 'p1',
      outcome: 'stale',
    })
    expect(parseCommand({ type: 'notice', code: 'ending_soon' })).toEqual({
      type: 'notice',
      code: 'ending_soon',
    })
  })

  it('reads a change with the fields it would write', () => {
    expect(
      parseCommand({ ...MOVE, fields: [{ label: 'Column', from: 'Review', to: 'Done' }] }),
    ).toEqual({
      type: 'propose',
      proposal: {
        id: 'p1',
        kind: 'move',
        cardRef: 'ATL-41',
        summary: 'move ATL-41 to Done?',
        confirmLabel: 'Move to Done',
        fields: [{ label: 'Column', from: 'Review', to: 'Done' }],
      },
    })
    expect(parseCommand(MOVE)).toMatchObject({ proposal: { fields: [] } })
  })

  it('needs no card for a new one, and has to be told which for anything else', () => {
    const without = { ...MOVE, card_ref: undefined }

    expect(parseCommand({ ...without, kind: 'create_card' })).toMatchObject({
      proposal: { cardRef: null },
    })
    expect(parseCommand(without)).toBeNull()
  })

  it.each([
    ['nothing', null],
    ['a string', 'open'],
    ['a list', []],
    ['a type it does not know', { type: 'delete_card', ref: 'ATL-41' }],
    ['a kind of page it does not know', { type: 'open', kind: 'vault_secret', ref: 'x' }],
    ['a card with no reference', { type: 'open', kind: 'card' }],
    ['a reference that is not text', { type: 'open', kind: 'card', ref: 41 }],
    ['a blank target', { type: 'look', target: ' ', label: 'x' }],
    ['an outcome it does not know', { type: 'proposal_closed', proposal_id: 'p', outcome: 'ok' }],
    ['a change of a kind it does not know', { ...MOVE, kind: 'delete' }],
    ['a change with nothing to press', { ...MOVE, confirm_label: '' }],
    ['a change with a field it cannot show', { ...MOVE, fields: [{ label: 'Column' }] }],
    ['a change whose fields are not a list', { ...MOVE, fields: 'Column' }],
    ['a label longer than any it would send', { type: 'lookup', label: 'x'.repeat(10_001) }],
  ])('drops %s', (_name, raw) => {
    expect(parseCommand(raw)).toBeNull()
  })
})

it('reads a change that unblocks a card', () => {
  const command = parseCommand({
    type: 'propose',
    proposal_id: 'p2',
    kind: 'unblock',
    card_ref: 'ATL-41',
    summary: 'unblock ATL-41?',
    confirm_label: 'Unblock',
    fields: [{ label: 'Status', from: 'Blocked', to: 'Active' }],
  })
  expect(command).toMatchObject({ type: 'propose', proposal: { kind: 'unblock' } })
})

it.each(['run_agent', 'run_workflow', 'approve_step'])('reads a change that is a %s', (kind) => {
  const asked = {
    type: 'propose',
    proposal_id: 'p3',
    kind,
    card_ref: 'ATL-41',
    summary: 'send ATL-41 on to Dev?',
    confirm_label: 'Approve',
    fields: [{ label: 'Next', to: 'Dev' }],
  }
  expect(parseCommand(asked)).toMatchObject({ type: 'propose', proposal: { kind } })
  expect(parseCommand({ ...asked, card_ref: null })).toBeNull()
})
