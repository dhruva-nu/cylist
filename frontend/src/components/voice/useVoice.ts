/**
 * The voice call: the only file in the page that knows Voqalize.
 *
 * It asks our server for a session — the server holds the secret key and
 * decides what the brain is told — and connects to it. From then on the
 * microphone, the speech and the voice are Voqalize's; what comes back to the
 * page is the brain's commands, handed to `onCommand`, and what goes to the
 * brain is the page's own events, through `send`.
 *
 * Leaving Voqalize means rewriting this hook and `voice/voqalize_adapter.py`.
 *
 * The client and its WebRTC transport are fetched when the mic is first
 * pressed, as their own chunk: most visits never start a call, and every page
 * would otherwise carry them.
 *
 * The transport plays nothing by itself: the agent's voice is a track the page
 * puts on an audio element of its own, which it hands to the media manager so
 * a blocked autoplay, a speaker change or a stalled element is taken care of.
 */

import type { PipecatClient } from '@pipecat-ai/client-js'
import { useCallback, useEffect, useRef, useState } from 'react'
import { errorMessage, request } from '../../api/http'
import type { WireCommand } from './commands'

export type VoiceState = 'off' | 'connecting' | 'live' | 'error'

interface ConnectParams {
  webrtc_request_params: { endpoint: string; headers: Record<string, string> }
  session_id: string
  [other: string]: unknown
}

/** The transport wants a real `Headers`; JSON gives a plain object, and the
 * offer then fails with a TypeError that never mentions headers. */
function withRealHeaders(params: ConnectParams) {
  return {
    ...params,
    webrtc_request_params: {
      ...params.webrtc_request_params,
      headers: new Headers(params.webrtc_request_params.headers),
    },
  }
}

interface Call {
  client: PipecatClient
  /** Stops playing the agent and lets go of the element. */
  silence: () => void
}

/** A client ready to connect, its libraries loaded on first use, and the agent
 * played on an element of its own. */
async function connectable(): Promise<Call> {
  const [{ PipecatClient }, { createVoqalizeTransport, VoqalizeMediaManager }] = await Promise.all([
    import('@pipecat-ai/client-js'),
    import('@voqalize/client-transport'),
  ])
  const mediaManager = new VoqalizeMediaManager()
  const client = new PipecatClient({
    transport: createVoqalizeTransport({ mediaManager }),
    enableMic: true,
  })
  const speaker = document.createElement('audio')
  speaker.autoplay = true
  const unbind = mediaManager.bindOutputElement(speaker)
  // The agent's track comes with no participant; our own mic's is marked local.
  client.on('trackStarted', (track, participant) => {
    if (track.kind === 'audio' && !participant?.local) {
      speaker.srcObject = new MediaStream([track])
    }
  })
  return {
    client,
    silence: () => {
      unbind()
      speaker.pause()
      speaker.srcObject = null
    },
  }
}

export function useVoice(onCommand: (data: WireCommand) => void) {
  const [state, setState] = useState<VoiceState>('off')
  const [speaking, setSpeaking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const call = useRef<Call | null>(null)
  const handler = useRef(onCommand)

  useEffect(() => {
    handler.current = onCommand
  }, [onCommand])

  const stop = useCallback(async () => {
    const current = call.current
    call.current = null
    setState('off')
    setSpeaking(false)
    if (!current) return
    current.silence()
    try {
      current.client.disconnectBot()
      await current.client.disconnect()
    } catch {
      // Already gone; nothing left to close.
    }
  }, [])

  const start = useCallback(async () => {
    if (call.current) return
    setError(null)
    setState('connecting')
    let ours: Call
    try {
      ours = await connectable()
    } catch (caught) {
      setError(errorMessage(caught, 'Voice could not load.'))
      setState('error')
      return
    }
    if (call.current) {
      ours.silence()
      return
    }
    call.current = ours
    const voice = ours.client
    voice.on('uiCommand', (data) => handler.current(data))
    voice.on('botStartedSpeaking', () => setSpeaking(true))
    voice.on('botStoppedSpeaking', () => setSpeaking(false))
    voice.on('disconnected', () => {
      if (call.current !== ours) return
      call.current = null
      ours.silence()
      setState('off')
      setSpeaking(false)
    })
    try {
      const params = await request<ConnectParams>('/voice/session', { method: 'POST' })
      if (call.current !== ours) return // stopped while we waited
      await voice.connect(withRealHeaders(params))
      if (call.current === ours) setState('live')
    } catch (caught) {
      if (call.current === ours) call.current = null
      ours.silence()
      setError(errorMessage(caught, 'Voice could not start.'))
      setState('error')
      void voice.disconnect().catch(() => undefined)
    }
  }, [])

  /** Tell the brain something the page did. Dropped, not thrown, when no call is up. */
  const send = useCallback((event: string, payload: Record<string, unknown>) => {
    try {
      call.current?.client.sendUIEvent(event, payload)
    } catch {
      // Not ready yet, or already ended: the brain asks again if it needs to.
    }
  }, [])

  // Leaving the app hangs up.
  useEffect(() => () => void stop(), [stop])

  return { state, speaking, error, start, stop, send }
}
