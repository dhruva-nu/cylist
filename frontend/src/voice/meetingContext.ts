/** How the app reaches the meeting this tab is listening to, and what is drawn for it where. */

import { useMatchRoute } from '@tanstack/react-router'
import { createContext, useContext, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { SCRIM_ATTRIBUTE } from '../components/modalInert'
import { OVERLAY_ID } from '../components/Overlay'
import { NO_MEETING, type MeetingVoice, type MeetingVoiceState } from './meeting'

/** Null where voice is off: meetings can be read there, and not listened to. */
export const MeetingVoiceContext = createContext<MeetingVoice | null>(null)

const silent = () => () => undefined
const none = () => NO_MEETING

export function useMeetingVoice(): { voice: MeetingVoice | null; state: MeetingVoiceState } {
  const voice = useContext(MeetingVoiceContext)
  const state = useSyncExternalStore(voice?.subscribe ?? silent, voice?.state ?? none)
  return { voice, state }
}

/**
 * What stands in the corner of the window.
 *
 * - `mic` — the board's voice, as everywhere.
 * - `meeting` — the meeting's own bar, while its page is not what is showing,
 *   or is behind a dialog. A microphone that is on can always be turned off
 *   from where one is.
 * - `nothing` — the meeting's page is showing, and has the controls itself.
 */
export function useCorner(): 'mic' | 'meeting' | 'nothing' {
  const dialogOpen = useDialogOpen()
  const showing = useShowingMeeting()
  const { state } = useMeetingVoice()
  const { meeting, phase, trouble } = state

  if (phase !== 'idle') {
    // One being created is only ever on its own page: leaving that calls it off.
    const here = meeting === null || meeting.id === showing
    return here && !dialogOpen ? 'nothing' : 'meeting'
  }
  return trouble?.meeting && trouble.meeting.id !== showing ? 'meeting' : 'mic'
}

/** The meeting whose page is showing, or null. */
export function useShowingMeeting(): string | null {
  const matchRoute = useMatchRoute()
  const page = matchRoute({ to: '/p/$projectKey/meetings/$meetingId' })
  return page ? page.meetingId : null
}

/** Whether any dialog is open. Every one is a child of the overlay. */
function useDialogOpen(): boolean {
  const [open, setOpen] = useState(false)
  useLayoutEffect(() => {
    const overlay = document.getElementById(OVERLAY_ID)
    if (!overlay) return
    const look = () => setOpen(overlay.querySelector(`[${SCRIM_ATTRIBUTE}]`) !== null)
    look()
    const observer = new MutationObserver(look)
    observer.observe(overlay, { childList: true })
    return () => observer.disconnect()
  }, [])
  return open
}
