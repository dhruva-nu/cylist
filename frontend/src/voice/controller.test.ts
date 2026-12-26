// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/http'
import { clearAnnouncement, currentAnnouncement } from '../components/announcements'
import type { Proposal, ProposalOutcome } from './commands'
import { FOLLOW_KEY, VoiceController } from './controller'
import type { VoiceFailure } from './session'
import { fakeSession, type FakeSession } from './testing/fakeSession'

import '../test/dom'

const MOVE: Proposal = {
  id: 'p1',
  kind: 'move',
  cardRef: 'ATL-41',
  summary: 'move ATL-41 to Done?',
  confirmLabel: 'Move to Done',
  fields: [],
}

const confirm = vi.fn<(id: string) => Promise<ProposalOutcome>>()
const cancel = vi.fn<(id: string) => Promise<ProposalOutcome>>()
let session: FakeSession
let voice: VoiceController

function begin(): VoiceController {
  session = fakeSession()
  const controller = new VoiceController({
    createSession: () => session,
    proposals: { confirm, cancel },
  })
  controller.attach()
  return controller
}

/** On, and asking about `proposal`. */
function asking(proposal: Proposal = MOVE): void {
  voice.start()
  session.connect()
  session.command({ type: 'propose', proposal })
}

const change = () => voice.state().change
const refusal = () => new ApiError(409, 'conflict', 'It has open sub-tasks.')
const offline = () => new ApiError(0, 'network_error', 'Cannot reach the Cylist API.')
/** Let every promise that is settled be heard. */
const settle = () => new Promise((resolve) => setTimeout(resolve))

beforeEach(() => {
  clearAnnouncement()
  confirm.mockReset().mockResolvedValue('confirmed')
  cancel.mockReset().mockResolvedValue('cancelled')
  voice = begin()
})

describe('the mic', () => {
  it('slides out on the first press, starts on the next and ends on the next', () => {
    expect(voice.state().tucked).toBe(true)

    voice.press()
    expect(voice.state()).toMatchObject({ tucked: false, phase: 'idle' })
    expect(session.micOpen).toBe(false)

    voice.press()
    expect(voice.state().phase).toBe('connecting')

    session.connect()
    voice.press()
    expect(voice.state().phase).toBe('idle')
    expect(session.micOpen).toBe(false)
  })

  it('says when it is on, only once the microphone is live, and when it is off', () => {
    voice.start()
    expect(currentAnnouncement()).toBe('')

    session.connect()
    expect(currentAnnouncement()).toBe('Voice on. Listening.')

    voice.stop()
    expect(currentAnnouncement()).toBe('Voice off.')
  })

  it('does not say every phase, which the microphone would hear', () => {
    voice.start()
    session.connect()
    clearAnnouncement()

    session.become('hearing')
    session.become('thinking', 'What’s blocked?')
    session.become('speaking')

    expect(currentAnnouncement()).toBe('')
  })

  it('ends the session when the app lets go of it', () => {
    session = fakeSession()
    const controller = new VoiceController({
      createSession: () => session,
      proposals: { confirm, cancel },
    })
    const detach = controller.attach()
    controller.start()
    session.connect()

    detach()

    expect(session.micOpen).toBe(false)
  })
})

describe('what is remembered', () => {
  it('keeps the highlight switch and where the mic was across a reload', () => {
    expect(voice.state().follow).toBe(true)
    voice.setFollow(false)
    voice.press()

    expect(begin().state()).toMatchObject({ follow: false, tucked: false })
    expect(window.localStorage.getItem(FOLLOW_KEY)).toBe('off')
  })
})

const HERE = { type: 'context', path: '/p/ATL/board', project_key: 'ATL' }

describe('the page', () => {
  it('is told to the brain when a session begins and whenever it changes', () => {
    voice.setContext('/p/ATL/board', 'ATL')
    expect(session.sent).toEqual([])

    voice.start()
    session.connect()
    voice.setContext('/', null)

    expect(session.sent).toEqual([
      { ...HERE, card_ref: null, form_open: false },
      { type: 'context', path: '/', project_key: null, card_ref: null, form_open: false },
    ])
  })

  it('says which card is in front, and again as the person starts to speak', () => {
    voice.setContext('/p/ATL/board', 'ATL')
    voice.start()
    session.connect()
    const away = voice.dialogDrawn(null, {
      about: 'ATL-41',
      asks: true,
      inFront: true,
      holdsText: () => false,
    })
    expect(session.sent.at(-1)).toEqual({ ...HERE, card_ref: 'ATL-41', form_open: false })

    away()
    expect(session.sent.at(-1)).toEqual({ ...HERE, card_ref: null, form_open: false })

    document.body.innerHTML = '<form><textarea>A runbook</textarea></form>'
    session.become('hearing')
    expect(session.sent.at(-1)).toEqual({ ...HERE, card_ref: null, form_open: true })
    document.body.innerHTML = ''
  })
})

describe('commands', () => {
  it('drops what it is looking at when the session ends', () => {
    voice.start()
    session.connect()
    session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' })
    session.command({ type: 'lookup', label: 'get_task ATL-41' })
    expect(voice.state().look?.target).toBe('card:ATL-41')

    voice.stop()

    expect(voice.state()).toMatchObject({ look: null, lookup: null })
  })

  it('still knows that something is not on this view when it is looked at again', () => {
    voice.start()
    session.connect()
    session.command({ type: 'look', target: 'card:ATL-99', label: 'ATL-99' })
    voice.setLookDrawn(false)

    session.command({ type: 'look', target: 'card:ATL-99', label: 'ATL-99 · due date' })
    expect(voice.state().look).toMatchObject({ label: 'ATL-99 · due date', drawn: false })

    session.command({ type: 'look', target: 'card:ATL-41', label: 'ATL-41' })
    expect(voice.state().look?.drawn).toBe(true)
  })

  it('obeys nothing that arrives with no session on', () => {
    session.command({ type: 'open', open: { kind: 'card', ref: 'ATL-41' } })
    session.command({ type: 'propose', proposal: MOVE })

    expect(voice.state()).toMatchObject({ dialogs: [], change: null })
  })

  it('opens one thing at a time, and hands on only a page to go to', () => {
    const went = vi.fn()
    const goal = { kind: 'goal', ref: 'ATL-G1' } as const
    voice.onGo(went)
    voice.start()
    session.connect()

    session.command({ type: 'open', open: { kind: 'card', ref: 'ATL-41' } })
    expect(voice.state().dialogs).toMatchObject([{ about: 'ATL-41' }])

    session.command({ type: 'open', open: { kind: 'report', projectKey: 'ATL', day: null } })
    expect(voice.state()).toMatchObject({ dialogs: [], report: { projectKey: 'ATL', day: null } })
    expect(went).not.toHaveBeenCalled()

    session.command({ type: 'open', open: goal })
    expect(voice.state()).toMatchObject({ dialogs: [], report: null })
    expect(went.mock.calls).toEqual([[goal]])
  })

  it('shows a notice it knows and ignores one it does not', () => {
    voice.start()
    session.connect()

    session.command({ type: 'notice', code: 'constructor' })
    expect(voice.state().notice).toBeNull()

    session.command({ type: 'notice', code: 'ending_soon' })
    expect(voice.state().notice).toBe('Voice stops in 5 minutes.')
    expect(currentAnnouncement()).toBe('Voice stops in 5 minutes.')
  })
})

describe('a waiting change', () => {
  it('is asked aloud to a screen reader, and writes nothing by itself', () => {
    asking()

    expect(change()).toMatchObject({ id: 'p1', status: 'waiting' })
    expect(currentAnnouncement()).toBe('Voice asks: move ATL-41 to Done?')
    expect(confirm).not.toHaveBeenCalled()
  })

  it('is confirmed once, however often the button is pressed', async () => {
    asking()
    voice.confirm()
    voice.confirm()
    expect(change()?.status).toBe('saving')
    await settle()

    expect(confirm.mock.calls).toEqual([['p1']])
    expect(change()).toBeNull()
    expect(currentAnnouncement()).toBe('ATL-41 moved.')
    expect(session.sent).toContainEqual({ type: 'proposal_decided', proposal_id: 'p1' })
  })

  it('has the voice say what came of the button', async () => {
    asking()
    voice.confirm()
    await settle()
    expect(session.said).toEqual(['I pressed the button.'])

    confirm.mockResolvedValue('stale')
    asking({ ...MOVE, id: 'p2' })
    voice.confirm()
    await settle()
    expect(session.said).toHaveLength(2)
  })

  it('does not speak over a yes said aloud that is already being answered', async () => {
    asking()
    voice.confirm()
    session.command({ type: 'proposal_closed', proposalId: 'p1', outcome: 'confirmed' })
    await settle()
    expect(session.said).toEqual([])
  })

  it('has nothing said about one that was cancelled', async () => {
    asking()
    voice.cancel()
    await settle()
    expect(session.said).toEqual([])
  })

  it('cannot be cancelled once the yes is on its way', () => {
    confirm.mockReturnValue(new Promise(() => undefined))
    asking()
    voice.confirm()

    voice.cancel()

    expect(cancel).not.toHaveBeenCalled()
    expect(change()?.status).toBe('saving')
  })

  it('closes when a yes was said aloud, taking the card it opened with it', () => {
    asking()
    voice.openCard('ATL-41')

    session.command({ type: 'proposal_closed', proposalId: 'p1', outcome: 'confirmed' })

    expect(voice.state()).toMatchObject({ change: null, dialogs: [] })
    expect(confirm).not.toHaveBeenCalled()
  })

  it('is not closed by news of an earlier one', () => {
    asking()
    session.command({ type: 'propose', proposal: { ...MOVE, id: 'p2' } })

    session.command({ type: 'proposal_closed', proposalId: 'p1', outcome: 'cancelled' })

    expect(change()?.id).toBe('p2')
  })

  it('is dropped by Cancel, and by closing the card it is on', async () => {
    asking()
    voice.cancel()
    await settle()
    expect(cancel.mock.calls).toEqual([['p1']])
    expect(change()).toBeNull()
    expect(currentAnnouncement()).toBe('Nothing was changed.')

    session.command({ type: 'propose', proposal: { ...MOVE, id: 'p2' } })
    voice.openCard('ATL-41')
    voice.state().dialogs.forEach(({ key }) => voice.closeDialog(key))
    expect(cancel).toHaveBeenLastCalledWith('p2')
    expect(change()).toBeNull()
  })

  it('comes back if the server never heard it was cancelled, for a yes would still make it', async () => {
    cancel.mockRejectedValue(offline())
    asking()

    voice.cancel()
    await settle()

    expect(change()).toMatchObject({ id: 'p1', status: 'waiting' })
    expect(change()?.error).toBeInstanceOf(ApiError)
  })

  it('says it was made when a yes said aloud beat the Cancel', async () => {
    cancel.mockResolvedValue('confirmed')
    asking()

    voice.cancel()
    await settle()

    expect(currentAnnouncement()).toBe('ATL-41 moved.')
  })

  it('is over when the server refuses it, and may be tried again when it could not be reached', async () => {
    confirm.mockRejectedValueOnce(offline())
    asking()
    voice.confirm()
    await settle()
    expect(change()?.status).toBe('waiting')

    confirm.mockRejectedValueOnce(refusal())
    voice.confirm()
    await settle()
    expect(change()).toMatchObject({ status: 'refused', error: refusal() })

    voice.confirm()
    expect(confirm).toHaveBeenCalledTimes(2)
  })

  it('is dropped with the session', () => {
    asking()
    voice.stop()

    expect(cancel).toHaveBeenCalledWith('p1')
    expect(change()).toBeNull()
    expect(currentAnnouncement()).toBe('Voice off.')
  })

  it.each<[ProposalOutcome, string]>([
    ['cancelled', 'Nothing was changed.'],
    ['confirmed', 'ATL-41 moved.'],
  ])(
    'says what became of it once that is known, with the session over: %s',
    async (outcome, line) => {
      cancel.mockResolvedValue(outcome)
      asking()

      voice.stop()
      await settle()

      expect(currentAnnouncement()).toBe(line)
    },
  )

  it('does not claim to know what became of it when the session ends and nobody answers', async () => {
    cancel.mockRejectedValue(offline())
    asking()

    voice.stop()
    await settle()

    expect(currentAnnouncement()).toBe('Open ATL-41 to see whether the change was made.')
  })

  it('stays away when the server refuses to cancel it, which it would every time', async () => {
    cancel.mockRejectedValue(refusal())
    asking()

    voice.cancel()
    await settle()

    expect(change()).toBeNull()
    expect(currentAnnouncement()).toBe('Open ATL-41 to see whether the change was made.')
  })

  it.each([
    ['is lost', () => Promise.reject(offline())],
    ['arrives', () => Promise.resolve<ProposalOutcome>('confirmed')],
  ])('is over once the voice says so, though the answer to Cancel %s', async (_how, answer) => {
    let release: () => void = () => undefined
    const held = new Promise<void>((resolve) => (release = resolve))
    cancel.mockReturnValue(held.then(answer))
    asking()
    voice.cancel()

    session.command({ type: 'proposal_closed', proposalId: 'p1', outcome: 'confirmed' })
    expect(currentAnnouncement()).toBe('ATL-41 moved.')
    clearAnnouncement()
    release()
    await settle()

    expect(change()).toBeNull()
    expect(currentAnnouncement()).toBe('')
  })

  it('says why it was refused, and forgets that when another session starts', async () => {
    confirm.mockRejectedValue(refusal())
    asking()
    voice.confirm()
    await settle()
    expect(currentAnnouncement()).toBe('It has open sub-tasks. Nothing was changed.')

    voice.stop()
    voice.start()

    expect(change()).toBeNull()
  })

  it('cannot be given a yes in the next session, however the last one’s failed', async () => {
    let fail: (error: Error) => void = () => undefined
    confirm.mockReturnValue(new Promise((_, reject) => (fail = reject)))
    asking()
    voice.confirm()
    voice.stop()
    voice.start()
    session.connect()

    fail(offline())
    await settle()

    expect(change()?.status).toBe('refused')
    expect(currentAnnouncement()).toBe('Open ATL-41 to see whether the change was made.')
  })

  it('has its answer told though another is being asked by then', async () => {
    let answer: (outcome: ProposalOutcome) => void = () => undefined
    confirm.mockReturnValue(new Promise((resolve) => (answer = resolve)))
    asking()
    voice.confirm()
    session.command({ type: 'propose', proposal: { ...MOVE, id: 'p2' } })

    answer('confirmed')
    await settle()

    expect(currentAnnouncement()).toBe('ATL-41 moved.')
    expect(change()).toMatchObject({ id: 'p2', status: 'waiting' })
  })
})

describe('a session that ends by itself', () => {
  it.each<[VoiceFailure, string]>([
    [
      { reason: 'microphone' },
      'Cylist can’t use the microphone. Allow it in your browser’s site settings, then try again.',
    ],
    [{ reason: 'unavailable' }, 'Voice isn’t available right now. Try again in a minute.'],
    [{ reason: 'connection-lost' }, 'Voice lost its connection. Nothing was changed.'],
    [{ reason: 'time-limit' }, 'A session lasts an hour at most.'],
    [{ reason: 'silence' }, 'Nobody spoke for 2 minutes.'],
    [{ reason: 'moved' }, 'Voice is on in another tab now.'],
    [
      { reason: 'meeting-live', title: 'Platform sync' },
      'The meeting ‘Platform sync’ is still listening. Pause or end it first.',
    ],
  ])('says why: %j', (failure, line) => {
    voice.start()
    session.fail(failure)

    expect(voice.state()).toMatchObject({ phase: 'idle', trouble: { line } })
    expect(currentAnnouncement()).toBe(line)
  })

  it('forgets why once another is started', () => {
    voice.start()
    session.fail({ reason: 'unavailable' })
    voice.start()

    expect(voice.state().trouble).toBeNull()
  })

  it('says why again when the next one fails for the very same reason', () => {
    const failure: VoiceFailure = { reason: 'microphone' }
    voice.start()
    session.fail(failure)
    voice.start()
    session.fail(failure)

    expect(voice.state().trouble).not.toBeNull()
  })

  it.each<[ProposalOutcome, string]>([
    ['cancelled', 'Voice lost its connection. Nothing was changed.'],
    ['confirmed', 'Voice lost its connection. The change was made.'],
  ])('says what became of a change that was waiting: %s', async (outcome, line) => {
    cancel.mockResolvedValue(outcome)
    asking()

    session.fail({ reason: 'connection-lost' })
    expect(change()).toBeNull()
    await settle()

    expect(voice.state().trouble?.line).toBe(line)
  })

  it('waits for a yes already given with the button, and says that it was made', async () => {
    let answer: (outcome: ProposalOutcome) => void = () => undefined
    confirm.mockReturnValue(new Promise((resolve) => (answer = resolve)))
    asking()
    voice.confirm()

    session.fail({ reason: 'connection-lost' })
    expect(voice.state().trouble?.line).toBe('Voice lost its connection.')
    answer('confirmed')
    await settle()

    expect(cancel).not.toHaveBeenCalled()
    expect(voice.state().trouble?.line).toBe('Voice lost its connection. The change was made.')
  })

  it('does not claim to know when it could not find out', async () => {
    cancel.mockRejectedValue(offline())
    asking()

    session.fail({ reason: 'connection-lost' })
    await settle()

    expect(voice.state().trouble?.line).toBe(
      'Voice lost its connection. Open ATL-41 to see whether the change was made.',
    )
  })

  it('does not speak over a session started since', async () => {
    asking()
    session.fail({ reason: 'connection-lost' })
    voice.start()
    await settle()

    expect(voice.state()).toMatchObject({ phase: 'connecting', trouble: null })
  })
})
