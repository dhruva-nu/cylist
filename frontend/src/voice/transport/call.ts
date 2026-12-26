/**
 * One call: the microphone, the line, and the sound that comes back.
 *
 * The only file that knows the voice client, and the one that brings it, so it
 * is loaded when the microphone is first asked for and by nobody else: see
 * `liveSession.ts`, which decides what any of what is reported here means.
 */

import { LogLevel, PipecatClient, type RTVIMessage } from '@pipecat-ai/client-js'
import { VoqalizeMediaManager, createVoqalizeTransport } from '@voqalize/client-transport'
import type { VoiceConnection } from '../services'
import { loudness, type Loudness } from './loudness'

/** What a call reports. Every one may come late, after `close`. */
export interface CallEvents {
  /** The microphone was taken away: unplugged, or forbidden. */
  onMicrophoneLost(): void
  /** The far side is there, and hears. */
  onReady(): void
  /** The far side gave up. The line is about to go, or has. */
  onFatal(): void
  /** The line is gone. */
  onGone(): void
  onPersonSpeaking(speaking: boolean): void
  /** What was heard of the person, better as it goes on. */
  onHeard(text: string): void
  onVoiceSpeaking(speaking: boolean): void
  /** Whether an answer is being worked out. */
  onWorking(working: boolean): void
  onCommand(command: string, payload: unknown): void
}

export interface Call {
  /** Ask for the microphone. Rejects when there is none to be had. */
  openMicrophone(): Promise<void>
  /** Join. Resolves once the far side is ready, and rejects if it never is. */
  connect(connection: VoiceConnection): Promise<void>
  send(event: string, payload: Record<string, unknown>): void
  /** Typed rather than spoken, and answered the same. */
  say(words: string): void
  inputLevel(): number
  outputLevel(): number
  /** Hang up and let go of the microphone, however far this got. Safe to call twice. */
  close(): Promise<void>
}

export interface CallOptions {
  /** Whether to play what the far side says. */
  playsVoice: boolean
  /** How long to wait for the far side before giving up on it, in milliseconds. */
  patience: number
}

export function openCall(events: CallEvents, { playsVoice, patience }: CallOptions): Call {
  const media = new VoqalizeMediaManager()
  const speaker = playsVoice ? speakerFor(media) : null
  let input = 0
  let hadMicrophone = false

  const client = new PipecatClient({
    transport: createVoqalizeTransport({ mediaManager: media }),
    enableMic: true,
    enableCam: false,
    connectionTimeoutMs: patience,
    callbacks: {
      onLocalAudioLevel: (level) => (input = level),
      onTrackStarted: (track, participant) => {
        if (!participant?.local && track.kind === 'audio') speaker?.play(track)
      },
      onBotReady: () => events.onReady(),
      onError: (message) => {
        if (isFatal(message)) events.onFatal()
      },
      onDisconnected: () => events.onGone(),
      onUserStartedSpeaking: () => events.onPersonSpeaking(true),
      onUserStoppedSpeaking: () => events.onPersonSpeaking(false),
      onUserTranscript: ({ text }) => events.onHeard(text),
      onBotStartedSpeaking: () => events.onVoiceSpeaking(true),
      onBotStoppedSpeaking: () => events.onVoiceSpeaking(false),
      onServerMessage: (message: unknown) => {
        const working = workingIn(message)
        if (working !== null) events.onWorking(working)
      },
      onUICommand: ({ command, payload }) => events.onCommand(command, payload),
    },
  })
  // It logs every message it is sent, and those hold what was said.
  client.setLogLevel(LogLevel.NONE)
  const unwatch = media.onCallHealthChanged(({ mic }) => {
    if (hadMicrophone && mic.state === 'failed') events.onMicrophoneLost()
  })

  return {
    async openMicrophone() {
      // Being refused is not an error to the client, only a missing track.
      await client.initDevices()
      if (client.tracks().local.audio?.readyState !== 'live') throw new Error('No microphone')
      hadMicrophone = true
    },
    async connect(connection) {
      await client.connect(connectable(connection))
    },
    send: (event, payload) => client.sendUIEvent(event, payload),
    say(words) {
      // Lost with the line if it goes, which is told of in its own way.
      client.sendText(words).catch(() => undefined)
    },
    inputLevel: () => input,
    outputLevel: () => speaker?.level() ?? 0,
    async close() {
      unwatch()
      input = 0
      speaker?.close()
      try {
        // Without it the far side waits a while to see whether we come back.
        client.disconnectBot()
      } catch {
        // There is nobody to tell until the call is up, which is no failure.
      }
      // Both: hanging up a call that never began leaves its microphone open.
      await Promise.allSettled([client.disconnect(), media.disconnect()])
    },
  }
}

/** The server's answer as the client wants it: it takes headers only as `Headers`. */
function connectable(connection: VoiceConnection): VoiceConnection {
  const request = connection.webrtc_request_params
  if (typeof request !== 'object' || request === null) return connection
  const { headers } = request as { headers?: Record<string, string> }
  return { ...connection, webrtc_request_params: { ...request, headers: new Headers(headers) } }
}

function isFatal(message: RTVIMessage): boolean {
  return (message.data as { fatal?: unknown } | undefined)?.fatal === true
}

/** The state Voqalize sends for whoever draws the agent, or null for its other messages. */
function workingIn(message: unknown): boolean | null {
  if (typeof message !== 'object' || message === null) return null
  const { type, cmd, state } = message as Record<string, unknown>
  return type === 'avatar' && cmd === 'state' ? state === 'THINKING' : null
}

interface Speaker {
  play(track: MediaStreamTrack): void
  level(): number
  close(): void
}

/**
 * Where the voice is heard. Never in the page: it has nothing to show. The
 * media manager sees to a browser that will not play it yet.
 */
function speakerFor(media: VoqalizeMediaManager): Speaker {
  const element = document.createElement('audio')
  element.autoplay = true
  const release = media.bindOutputElement(element)
  let meter: Loudness | null = null
  return {
    play(track) {
      const stream = new MediaStream([track])
      element.srcObject = stream
      meter?.close()
      meter = loudness(stream)
    },
    level: () => meter?.level() ?? 0,
    close() {
      release()
      meter?.close()
      meter = null
      element.pause()
      element.srcObject = null
    },
  }
}
