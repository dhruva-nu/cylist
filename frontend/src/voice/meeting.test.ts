// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/http'
import type { Meeting, MeetingStarted } from '../api/meetingTypes'
import { clearAnnouncement, currentAnnouncement } from '../components/announcements'
import { FakeMeetings } from '../routes/meetings/testing/fakeMeetings'
import { MeetingVoice, type MeetingServices } from './meeting'
import { fakeMeetingSession, type FakeMeetingSession } from './testing/fakeSession'

import '../test/dom'

const INPUT = { title: 'Platform sync', people: ['dnu'], timezone: 'Asia/Kolkata' }
const MEETING: Meeting = new FakeMeetings().meeting()
const CONNECTION = { url: 'wss://fake' }
const STARTED: MeetingStarted = {
  meeting: MEETING,
  voice: { voice_session_id: 'v1', connection: CONNECTION },
}
const PAUSED: Meeting = { ...MEETING, phase: 'paused', pause_reason: 'pressed' }

let sessions: FakeMeetingSession[]
let voice: MeetingVoice
/** The order of everything that matters the order of. */
let log: string[]
const api = {
  startMeeting: vi.fn<MeetingServices['api']['startMeeting']>(),
  resumeMeeting: vi.fn<MeetingServices['api']['resumeMeeting']>(),
  pauseMeeting: vi.fn<MeetingServices['api']['pauseMeeting']>(),
  deleteMeeting: vi.fn<MeetingServices['api']['deleteMeeting']>(),
}

beforeEach(() => {
  clearAnnouncement()
  sessions = []
  log = []
  api.startMeeting.mockReset().mockImplementation(() => {
    log.push('POST start')
    return Promise.resolve(STARTED)
  })
  api.resumeMeeting.mockReset().mockImplementation(() => {
    log.push('POST resume')
    return Promise.resolve(STARTED)
  })
  api.pauseMeeting.mockReset().mockImplementation(() => {
    log.push(`POST pause, mic ${sessions.at(-1)?.micOpen ? 'on' : 'off'}`)
    return Promise.resolve(PAUSED)
  })
  api.deleteMeeting.mockReset().mockResolvedValue({ ok: true })
  voice = new MeetingVoice({
    createSession: (options) => {
      const session = fakeMeetingSession(options)
      sessions.push(session)
      return session
    },
    api,
    remember: () => Promise.resolve(),
    makeWay: () => log.push('board voice off'),
  })
})

const session = () => sessions.at(-1) as FakeMeetingSession
const settled = () => new Promise((resolve) => setTimeout(resolve))

async function listening(): Promise<void> {
  voice.start('ATL', INPUT)
  await session().allow()
}

describe('starting', () => {
  it('creates nothing until the microphone is on', async () => {
    voice.start('ATL', INPUT)
    expect(voice.state()).toMatchObject({ phase: 'connecting', meeting: null })
    expect(api.startMeeting).not.toHaveBeenCalled()

    await session().allow()
    expect(log).toEqual(['board voice off', 'POST start'])
    expect(session().connection()).toBe(CONNECTION)
    expect(voice.state()).toMatchObject({ phase: 'listening', meeting: { id: MEETING.id } })
    expect(voice.liveTitle()).toBe('Platform sync')
  })

  it('asks for a session that plays nothing', () => {
    voice.start('ATL', INPUT)
    expect(session().options.silent).toBe(true)
  })

  it('creates nothing without a microphone, and says what to do', () => {
    voice.start('ATL', INPUT)
    session().fail({ reason: 'microphone' })

    expect(api.startMeeting).not.toHaveBeenCalled()
    expect(voice.state().phase).toBe('idle')
    expect(voice.state().trouble?.line).toMatch(/^Cylist can.t use the microphone\. Allow it/)
    expect(currentAnnouncement()).toBe(voice.state().trouble?.line)
  })

  it('says the server’s reason, and leads to the meeting in the way', async () => {
    const message = '‘Retro’ is still listening. Pause or end it first.'
    const details = { meeting_id: 'm9', project_key: 'ZED' }
    api.startMeeting.mockRejectedValue(
      new ApiError(409, 'conflict', message, details, 'meeting_live'),
    )
    await listening()

    expect(session().micOpen).toBe(false)
    expect(voice.state()).toMatchObject({
      phase: 'idle',
      trouble: { line: message, inTheWay: { id: 'm9', project_key: 'ZED' } },
    })
  })

  it('takes away a meeting that was created after everybody had given up', async () => {
    let answer: (started: MeetingStarted) => void = () => undefined
    api.startMeeting.mockReturnValue(new Promise((resolve) => (answer = resolve)))
    voice.start('ATL', INPUT)
    const allowed = session().allow()
    await settled()
    voice.letGo()
    answer(STARTED)
    await allowed

    expect(api.deleteMeeting).toHaveBeenCalledWith(MEETING.id)
    expect(voice.state()).toMatchObject({ phase: 'idle', meeting: null, trouble: null })
  })

  it('is refused while another is on, naming it, and leaves that one alone', async () => {
    await listening()
    voice.start('ATL', { ...INPUT, title: 'Another' })

    expect(sessions).toHaveLength(1)
    expect(session().micOpen).toBe(true)
    expect(voice.state().trouble).toMatchObject({ inTheWay: { id: MEETING.id } })
    expect(voice.state().trouble?.line).toContain('Platform sync')
  })

  it('pauses a meeting that was created and never connected', async () => {
    voice.start('ATL', INPUT)
    await session().options.open()
    session().fail({ reason: 'unavailable' })
    await settled()

    expect(api.pauseMeeting).toHaveBeenCalledWith(MEETING.id)
    expect(voice.state().trouble?.line).toMatch(/isn.t available right now/)
  })
})

describe('trying again at once', () => {
  /** An answer that comes when the test says so. */
  function late<T>() {
    let come: (value: T) => void = () => undefined
    const promise = new Promise<T>((resolve) => (come = resolve))
    return { promise, come }
  }

  it('starts another only when the one just cancelled has been taken away', async () => {
    const started = late<MeetingStarted>()
    const deleted = late<unknown>()
    api.startMeeting.mockReturnValueOnce(started.promise)
    api.deleteMeeting.mockReturnValueOnce(deleted.promise)
    voice.start('ATL', INPUT)
    void session().allow()
    await settled()
    voice.letGo()
    voice.start('ATL', INPUT)
    const second = session().allow()

    await settled()
    expect(api.startMeeting).toHaveBeenCalledTimes(1)
    started.come(STARTED)
    await settled()
    expect(api.deleteMeeting).toHaveBeenCalledWith(MEETING.id)
    expect(api.startMeeting).toHaveBeenCalledTimes(1)
    deleted.come({ ok: true })
    await second
    expect(api.startMeeting).toHaveBeenCalledTimes(2)
    expect(voice.state()).toMatchObject({ phase: 'listening', trouble: null })
  })

  it('pauses a resume that was cancelled, and waits for that before the next', async () => {
    const resumed = late<MeetingStarted>()
    const paused = late<Meeting>()
    api.resumeMeeting.mockReturnValueOnce(resumed.promise)
    voice.resume(MEETING)
    void session().allow()
    await settled()
    voice.letGo()
    api.pauseMeeting.mockReturnValueOnce(paused.promise)
    resumed.come(STARTED)
    await settled()
    expect(api.pauseMeeting).toHaveBeenCalledWith(MEETING.id)
    expect(api.deleteMeeting).not.toHaveBeenCalled()

    voice.resume(MEETING)
    const second = session().allow()
    await settled()
    expect(api.resumeMeeting).toHaveBeenCalledTimes(1)
    paused.come(PAUSED)
    await second
    expect(api.resumeMeeting).toHaveBeenCalledTimes(2)
    expect(voice.state()).toMatchObject({ phase: 'listening', trouble: null })
  })

  it('waits for Pause to be answered before it resumes', async () => {
    await listening()
    const paused = late<Meeting>()
    api.pauseMeeting.mockReturnValueOnce(paused.promise)
    void voice.pause(MEETING)
    voice.resume(MEETING)
    const allowed = session().allow()
    await settled()
    expect(api.resumeMeeting).not.toHaveBeenCalled()
    paused.come(PAUSED)
    await allowed
    expect(voice.state()).toMatchObject({ phase: 'listening', meeting: { id: MEETING.id } })
  })

  it('asks for nothing when it is cancelled again while it waits', async () => {
    const started = late<MeetingStarted>()
    api.startMeeting.mockReturnValueOnce(started.promise)
    voice.start('ATL', INPUT)
    void session().allow()
    await settled()
    voice.letGo()
    voice.start('ATL', INPUT)
    const second = session().allow()
    voice.letGo()
    started.come(STARTED)
    await second
    expect(api.startMeeting).toHaveBeenCalledTimes(1)
  })
})

describe('pausing and resuming', () => {
  it('turns the microphone off before it tells the server', async () => {
    await listening()
    await voice.pause(MEETING)

    expect(log.at(-1)).toBe('POST pause, mic off')
    expect(voice.state()).toMatchObject({ phase: 'idle', meeting: null })
  })

  it('leaves the microphone off when the server cannot be told, and says so', async () => {
    await listening()
    api.pauseMeeting.mockRejectedValue(new TypeError('offline'))
    await voice.pause(MEETING)

    expect(session().micOpen).toBe(false)
    expect(voice.state().trouble?.meeting?.id).toBe(MEETING.id)
  })

  it('resumes on a session of its own', async () => {
    await listening()
    await voice.pause(MEETING)
    voice.resume(MEETING)
    await session().allow()

    expect(sessions).toHaveLength(2)
    expect(log.at(-1)).toBe('POST resume')
    expect(voice.state().phase).toBe('listening')
  })
})

describe('being cut off', () => {
  it('says nothing is being heard, and leaves the server to record why', async () => {
    await listening()
    session().fail({ reason: 'connection-lost' })

    expect(voice.state()).toMatchObject({
      phase: 'idle',
      trouble: { line: 'Connection lost. Nothing is being heard.', meeting: { id: MEETING.id } },
    })
    expect(api.pauseMeeting).not.toHaveBeenCalled()
  })

  it('pauses first when resumed, since the server may still think it is live', async () => {
    await listening()
    session().fail({ reason: 'connection-lost' })
    voice.resume(MEETING)
    await session().allow()

    expect(log.slice(-2)).toEqual(['POST pause, mic on', 'POST resume'])
    expect(voice.state()).toMatchObject({ phase: 'listening', trouble: null })
  })

  it('warns five minutes before the hour, and says when it is up', async () => {
    await listening()
    session().command({ type: 'notice', code: 'ending_soon' })
    expect(voice.state().notice).toBe('Voice stops in 5 minutes.')
    expect(currentAnnouncement()).toBe('Voice stops in 5 minutes.')

    session().fail({ reason: 'time-limit' })
    expect(voice.state()).toMatchObject({
      notice: null,
      trouble: { line: 'Listening stopped after an hour.' },
    })
  })

  it('lets go at once when it is stopped from somewhere else', async () => {
    await listening()
    voice.stoppedElsewhere('The meeting was ended.')

    expect(session().micOpen).toBe(false)
    expect(voice.liveTitle()).toBeNull()
    expect(voice.state().trouble?.line).toBe('The meeting was ended.')
  })
})
