import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { api } from '../api/client'
import { useVoiceOn } from '../api/queries'
import { rememberMeeting } from '../routes/meetings/useMeetings'
import { VoiceContext } from './context'
import { VoiceController } from './controller'
import { MeetingVoice } from './meeting'
import { MeetingVoiceContext } from './meetingContext'
import { MeetingLayer } from './MeetingLayer'
import { voiceServices } from './services'
import { VoiceLayer } from './VoiceLayer'

/** Both uses of the one microphone. Never both at once: each asks after the other. */
interface Voices {
  board: VoiceController
  meeting: MeetingVoice
}

/**
 * Voice, over the whole signed-in app: one session, held above the pages so
 * that moving between them does not end it.
 *
 * Where voice is off this is its children and nothing else: no session, no
 * mic, no listener. The children stay mounted either way, so finding out that
 * voice is on does not throw away the page that was being read.
 */
export function VoiceProvider({ children }: { children: ReactNode }) {
  const on = useVoiceOn()
  const queryClient = useQueryClient()
  const [voices, setVoices] = useState<Voices | null>(null)

  useEffect(() => {
    if (!on) return
    const services = voiceServices()
    const meeting = new MeetingVoice({
      createSession: (options) => services.createMeetingSession(options),
      api,
      remember: (said) => rememberMeeting(queryClient, said),
      makeWay: () => board.stop(),
    })
    const board = new VoiceController(services, () => meeting.liveTitle())
    const detach = board.attach()
    setVoices({ board, meeting })
    return () => {
      detach()
      meeting.letGo()
      setVoices(null)
    }
  }, [on, queryClient])

  return (
    <VoiceContext.Provider value={voices?.board ?? null}>
      <MeetingVoiceContext.Provider value={voices?.meeting ?? null}>
        {children}
        {voices ? (
          <>
            <VoiceLayer controller={voices.board} />
            <MeetingLayer voice={voices.meeting} />
          </>
        ) : null}
      </MeetingVoiceContext.Provider>
    </VoiceContext.Provider>
  )
}
