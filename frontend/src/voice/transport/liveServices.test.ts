// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE } from '../../api/http'
import type { VoiceCommand } from '../commands'
import type { VoicePhase, VoiceSession } from '../session'
import { fakePipecat, fakeVoqalize, line, newLine } from '../testing/fakeClient'
import { voiceServices } from '../services'

vi.mock('@pipecat-ai/client-js', () => fakePipecat)
vi.mock('@voqalize/client-transport', () => fakeVoqalize)

const CONNECT = {
  webrtc_request_params: { endpoint: 'https://voice.test/offer', headers: { 'X-Token': 'once' } },
  ice_config: { iceServers: [] },
  session_id: 'theirs',
}
const STARTED = { id: 'v1', kind: 'board', started_at: '2026-12-25T10:00:00Z', connect: CONNECT }

/** What the server is asked, as "POST /voice/sessions", oldest first. */
let asked: string[]
let answer: () => Promise<Response>
let session: VoiceSession
let phases: VoicePhase[]
let commands: VoiceCommand[]

const failure = () => session.snapshot().failure
const phase = () => session.snapshot().phase

function watch(watched: VoiceSession): VoiceSession {
  phases = []
  commands = []
  watched.subscribe(() => {
    const now = watched.snapshot().phase
    if (phases.at(-1) !== now) phases.push(now)
  })
  watched.onCommand((command) => commands.push(command))
  return watched
}

/** On, and listening. */
async function live(): Promise<void> {
  session.start()
  await vi.waitFor(() => expect(phase()).toBe('listening'))
}

function refuse(status: number, reason: string, details = {}): void {
  const error = { code: 'refused', reason, message: 'No.', details }
  answer = () => Promise.resolve(Response.json({ error }, { status }))
}

/** A promise, and the way to settle it. */
function held<T>() {
  let settle: (value: T) => void = () => undefined
  const promise = new Promise<T>((resolve) => (settle = resolve))
  return { promise, settle }
}

/** Long enough for anything already on its way to have arrived. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 20))

beforeEach(() => {
  newLine()
  asked = []
  answer = () => Promise.resolve(Response.json(STARTED, { status: 201 }))
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      asked.push(`${method} ${url.slice(API_BASE.length)}`)
      return method === 'POST' ? answer() : Promise.resolve(new Response(null, { status: 204 }))
    }),
  )
  vi.stubGlobal(
    'MediaStream',
    class {
      constructor(readonly tracks: unknown[]) {}
    },
  )
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue()
  // jsdom has no playback, so none of what it is given to play is kept.
  Object.defineProperty(HTMLMediaElement.prototype, 'srcObject', {
    configurable: true,
    writable: true,
    value: null,
  })
  session = watch(voiceServices().createSession())
})

afterEach(() => {
  session.stop()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('starting', () => {
  it('is connecting before start returns, and listening once the far side is there', async () => {
    session.start()
    expect(phase()).toBe('connecting')
    await vi.waitFor(() => expect(phase()).toBe('listening'))
    expect(phases).toEqual(['connecting', 'listening'])
  })

  it('has the microphone before it asks the server for a session', async () => {
    const prompt = held<'live'>()
    line.microphone = () => prompt.promise
    session.start()
    await settled()
    expect(asked).toEqual([])
    prompt.settle('live')
    await vi.waitFor(() => expect(asked).toEqual(['POST /voice/sessions']))
  })

  it('hands the client what the server answered, its headers as Headers', async () => {
    await live()
    const { webrtc_request_params, ...rest } = line.connectedWith as typeof CONNECT
    expect(rest).toEqual({ ice_config: CONNECT.ice_config, session_id: 'theirs' })
    expect(webrtc_request_params.endpoint).toBe('https://voice.test/offer')
    expect(new Headers(webrtc_request_params.headers).get('x-token')).toBe('once')
    expect(webrtc_request_params.headers).toBeInstanceOf(Headers)
  })

  it('starts one run however often it is told to', async () => {
    session.start()
    await live()
    session.start()
    await settled()
    expect(asked).toEqual(['POST /voice/sessions'])
  })
})

describe('what goes wrong', () => {
  it('says the microphone was refused, and asks the server for nothing', async () => {
    line.microphone = () => Promise.resolve('refused')
    session.start()
    await vi.waitFor(() => expect(failure()).toEqual({ reason: 'microphone' }))
    expect(phase()).toBe('idle')
    expect(asked).toEqual([])
  })

  it('says the microphone was refused when asking for it throws', async () => {
    line.microphone = () => Promise.reject(new Error('NotFoundError'))
    session.start()
    await vi.waitFor(() => expect(failure()).toEqual({ reason: 'microphone' }))
  })

  it.each([
    [503, 'voice_unavailable'],
    [503, 'voice_off'],
    [409, 'changed_concurrently'],
  ])('is unavailable when the server says %i %s, and lets the microphone go', async (...no) => {
    refuse(...no)
    session.start()
    await vi.waitFor(() => expect(failure()).toEqual({ reason: 'unavailable' }))
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
    expect(asked).toEqual(['POST /voice/sessions'])
  })

  it('names the meeting that is still listening', async () => {
    refuse(409, 'meeting_live', { title: 'Platform sync' })
    session.start()
    await vi.waitFor(() =>
      expect(failure()).toEqual({ reason: 'meeting-live', title: 'Platform sync' }),
    )
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
  })

  it('is unavailable when the call cannot be joined, and ends the session it had', async () => {
    line.answer = () => Promise.reject(new Error('unreachable'))
    session.start()
    await vi.waitFor(() => expect(failure()).toEqual({ reason: 'unavailable' }))
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
    expect(asked).toEqual(['POST /voice/sessions', 'DELETE /voice/sessions/v1'])
  })

  it('is unavailable when the far side is ready and then gives up at once', async () => {
    await live()
    line.fatal()
    expect(failure()).toEqual({ reason: 'unavailable' })
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
  })

  it('has lost its connection when the line drops in the middle of a session', async () => {
    await live()
    vi.spyOn(performance, 'now').mockReturnValue(performance.now() + 60_000)
    line.drop()
    expect(failure()).toEqual({ reason: 'connection-lost' })
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
  })

  it('passes over an error that is not the end of it', async () => {
    await live()
    line.tell('onError', { data: { error: 'a hiccup', fatal: false } })
    expect(phase()).toBe('listening')
  })

  it('says the microphone is gone when it is unplugged', async () => {
    await live()
    line.unplug()
    expect(failure()).toEqual({ reason: 'microphone' })
  })

  it.each([
    ['idle', { reason: 'silence' }],
    ['limit', { reason: 'time-limit' }],
    ['replaced', { reason: 'moved' }],
    ['worker_stopped', { reason: 'unavailable' }],
    ['failed', { reason: 'unavailable' }],
    ['lost', { reason: 'connection-lost' }],
    ['user', null],
    ['signed_out', null],
  ])('tells why the brain ended it: %s', async (code, expected) => {
    await live()
    line.command('notice', { code })
    line.drop()
    expect(phase()).toBe('idle')
    expect(failure()).toEqual(expected)
    expect(commands).toEqual([])
  })
})

describe('stopping', () => {
  it('is idle before stop returns, with the microphone let go and the server told', async () => {
    await live()
    session.stop()
    expect(session.snapshot()).toEqual({ phase: 'idle', heard: '', failure: null })
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
    expect(line.hungUp).toBe(1)
    expect(asked).toEqual(['POST /voice/sessions', 'DELETE /voice/sessions/v1'])
    expect(line.outputs).toEqual([])
  })

  it('lets go of a microphone that is allowed only after it was stopped', async () => {
    const prompt = held<'live'>()
    line.microphone = () => prompt.promise
    session.start()
    await settled()
    session.stop()
    prompt.settle('live')
    await settled()
    expect(phase()).toBe('idle')
    expect(line.micOpen).toBe(false)
    expect(asked).toEqual([])
  })

  it('ends the session the server opens after it was stopped', async () => {
    const opening = held<Response>()
    answer = () => opening.promise
    session.start()
    await vi.waitFor(() => expect(asked).toHaveLength(1))
    session.stop()
    opening.settle(Response.json(STARTED, { status: 201 }))
    await vi.waitFor(() => expect(asked).toContain('DELETE /voice/sessions/v1'))
    expect(line.connectedWith).toBeNull()
  })

  it('stops when the page goes away', async () => {
    await live()
    window.dispatchEvent(new Event('pagehide'))
    expect(phase()).toBe('idle')
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
  })

  it('hears nothing of a run that is over, during the next one either', async () => {
    await live()
    const earlier = line
    const { callbacks } = earlier
    session.stop()
    newLine()
    await live()
    earlier.callbacks = callbacks
    earlier.command('look', { target: 'card:ATL-1', label: 'ATL-1' })
    earlier.tell('onUserTranscript', { final: true, text: 'from before' })
    earlier.asked('from before')
    earlier.fatal()
    expect(commands).toEqual([])
    expect(session.snapshot()).toEqual({ phase: 'listening', heard: '', failure: null })
    expect(line.micOpen).toBe(true)
  })
})

describe('a conversation', () => {
  it('hears a question, works on it, answers, and listens again', async () => {
    await live()
    line.asked('What is blocked?')
    expect(session.snapshot()).toMatchObject({ phase: 'thinking', heard: 'What is blocked?' })
    line.tell('onBotStartedSpeaking')
    line.working(false)
    // A breath, between what it says of one card and of the next.
    line.tell('onBotStoppedSpeaking')
    line.tell('onBotStartedSpeaking')
    line.tell('onBotStoppedSpeaking')
    await vi.waitFor(() => expect(phase()).toBe('listening'))
    expect(phases).toEqual([
      'connecting',
      'listening',
      'hearing',
      'thinking',
      'speaking',
      'listening',
    ])
  })

  it('gives the floor to a person who talks over it, at once', async () => {
    await live()
    line.asked('Tell me everything.')
    line.tell('onBotStartedSpeaking')
    line.working(false)
    line.tell('onUserStartedSpeaking')
    expect(session.snapshot()).toMatchObject({ phase: 'hearing', heard: '' })
    line.tell('onBotStoppedSpeaking')
    expect(phase()).toBe('hearing')
  })

  it('goes back to listening after a sound that was no question', async () => {
    await live()
    line.tell('onUserStartedSpeaking')
    line.tell('onUserStoppedSpeaking')
    expect(phase()).toBe('listening')
  })

  it('goes on thinking between two things it says', async () => {
    await live()
    line.asked('What is blocked?')
    line.tell('onBotStartedSpeaking')
    line.tell('onBotStoppedSpeaking')
    await vi.waitFor(() => expect(phase()).toBe('thinking'))
    line.working(false)
    expect(phase()).toBe('listening')
  })

  it('plays the voice, and not the person', async () => {
    await live()
    const voice = { kind: 'audio' }
    line.tell('onTrackStarted', { kind: 'audio' }, { local: true })
    expect(line.outputs[0]?.srcObject).toBeNull()
    line.tell('onTrackStarted', voice, { local: false })
    expect(line.outputs[0]?.srcObject).toMatchObject({ tracks: [voice] })
  })

  it('reports how loud the person is, and nothing once it is over', async () => {
    await live()
    line.tell('onLocalAudioLevel', 0.4)
    expect(session.inputLevel()).toBe(0.4)
    session.stop()
    expect(session.inputLevel()).toBe(0)
    expect(session.outputLevel()).toBe(0)
  })

  it('passes on a command that can be read, and drops one that cannot', async () => {
    await live()
    line.command('look', { target: 'card:ATL-1', label: 'ATL-1' })
    line.command('look', { target: 'card:ATL-1' })
    line.command('clear_look', undefined)
    line.command('delete_everything', {})
    // The command is the envelope's to name, not the payload's.
    line.command('look', { type: 'clear_look' })
    expect(commands).toEqual([
      { type: 'look', target: 'card:ATL-1', label: 'ATL-1' },
      { type: 'clear_look' },
    ])
  })

  it('sends the brain a message by its name, and none before the call is up', async () => {
    const about = { path: '/p/ATL/board', project_key: 'ATL', card_ref: null, form_open: false }
    const told = { type: 'context', ...about } as const
    session.send(told)
    session.start()
    session.send(told)
    await vi.waitFor(() => expect(phase()).toBe('listening'))
    session.send(told)
    expect(line.sent).toEqual([{ event: 'context', payload: about }])
  })
})

describe('the two buttons', () => {
  it.each(['confirm', 'cancel'] as const)('%s and tell how the change ended', async (button) => {
    answer = () => Promise.resolve(Response.json({ id: 'p1', outcome: 'stale' }))
    await expect(voiceServices().proposals[button]('p1')).resolves.toBe('stale')
    expect(asked).toEqual([`POST /voice/proposals/p1/${button}`])
  })

  it.each(['confirm', 'cancel'] as const)('%s hand on what the server refused', async (button) => {
    refuse(403, 'role_forbids')
    await expect(voiceServices().proposals[button]('p1')).rejects.toMatchObject({ status: 403 })
  })

  it('say words in the person’s place, once there is somebody to say them to', async () => {
    session.say('I pressed the button.')
    await live()
    session.say('I pressed the button.')
    expect(line.typed).toEqual(['I pressed the button.'])
  })
})

describe('a meeting', () => {
  // Through `voiceServices`, as the page does: with nothing plugged in, it is a real call.

  const open = vi.fn<() => Promise<Record<string, unknown>>>()

  beforeEach(() => {
    open.mockReset().mockResolvedValue(CONNECT)
    session = watch(voiceServices().createMeetingSession({ open, silent: true }))
  })

  it('plays nothing it is sent, and shows nothing as said', async () => {
    const played = vi.spyOn(document, 'createElement')
    await live()
    line.tell('onTrackStarted', { kind: 'audio' }, { local: false })
    line.asked('Rahul will take it.')
    line.tell('onBotStartedSpeaking')
    line.tell('onBotStoppedSpeaking')
    expect(line.outputs).toEqual([])
    expect(played).not.toHaveBeenCalled()
    expect(session.outputLevel()).toBe(0)
    expect(phases).toEqual(['connecting', 'listening', 'hearing', 'listening'])
  })

  it('asks its caller to open it, once there is a microphone', async () => {
    const prompt = held<'live'>()
    line.microphone = () => prompt.promise
    session.start()
    await settled()
    expect(open).not.toHaveBeenCalled()
    prompt.settle('live')
    await vi.waitFor(() => expect(phase()).toBe('listening'))
    expect(line.connectedWith).toMatchObject({ session_id: 'theirs' })
    session.stop()
    expect(asked).toEqual([])
  })

  it('lets the microphone go and is unavailable when its caller could not', async () => {
    open.mockRejectedValue(new Error('No.'))
    session.start()
    await vi.waitFor(() => expect(failure()).toEqual({ reason: 'unavailable' }))
    await vi.waitFor(() => expect(line.micOpen).toBe(false))
  })
})
