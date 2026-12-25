/** What every part of a meeting's page needs, so that no part hands it to the next. */

import { createContext, useCallback, useContext } from 'react'
import type { MeetingPart, MeetingQuestion, Member, Permission } from '../../api/client'
import { queryKeys, useInvalidate } from '../../api/queries'

export interface MeetingPageValue {
  meetingId: string
  projectKey: string
  viewerId: string | null
  members: Member[]
  may: (permission: Permission) => boolean
  openCard: (reference: string) => void
}

export const MeetingPageContext = createContext<MeetingPageValue | null>(null)

export function useMeetingPage(): MeetingPageValue {
  const value = useContext(MeetingPageContext)
  if (value === null) throw new Error('Drawn outside a meeting’s page.')
  return value
}

/**
 * Whether the reader may make these changes by hand, which is what it takes to
 * undo them, put them back or answer a question about them.
 */
export function mayWrite(
  may: MeetingPageValue['may'],
  parts: readonly Pick<MeetingPart, 'kind'>[],
): boolean {
  return parts.every((part) => may(part.kind === 'comment' ? 'comments' : 'tasks'))
}

/** Whether the reader may answer it, or change their mind about having left it out. */
export function mayAnswer(
  may: MeetingPageValue['may'],
  { kind, parts }: Pick<MeetingQuestion, 'kind' | 'parts'>,
): boolean {
  return kind === 'card' ? mayWrite(may, parts) : may('tasks')
}

/**
 * Read again what an undo or an answer touched.
 *
 * Waits for the meeting, so that a button is held until the page shows what
 * pressing it did. The board and the cards are behind this page and catch up by
 * themselves.
 */
export function useRefreshMeeting(): () => Promise<void> {
  const { meetingId, projectKey } = useMeetingPage()
  const invalidate = useInvalidate()
  return useCallback(async () => {
    void invalidate(
      queryKeys.meetings(projectKey),
      queryKeys.tasks(projectKey),
      queryKeys.board(projectKey),
      queryKeys.allTasks,
      queryKeys.allTaskHistory,
      queryKeys.todayPlans(projectKey),
    )
    await invalidate(queryKeys.meeting(meetingId))
  }, [invalidate, meetingId, projectKey])
}
