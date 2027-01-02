import { useEffect, useRef } from 'react'
import type { MeetingChange, MeetingQuestion } from '../../api/client'
import { announce } from '../../components/announcements'
import { nameOf, questionText } from './meetingText'

/**
 * Say what a meeting has just done and asked, to whoever is not looking.
 *
 * What is there when the page opens is not news, and neither is what the reader
 * does: a question they answered brings a change with it, and that was announced
 * as the answer. The lines themselves are never read out. The reader is in the
 * room, and heard them.
 */
export function useAnnounceNews(
  viewerId: string | null,
  changes: MeetingChange[] | undefined,
  questions: MeetingQuestion[] | undefined,
): void {
  const known = useRef<Map<string, string> | null>(null)
  useEffect(() => {
    if (!changes || !questions) return
    const before = known.current
    known.current = new Map([...changes, ...questions].map(({ id, status }) => [id, status]))
    if (before === null) return
    const mine = new Set(
      questions
        .filter(({ answered_by: by }) => viewerId !== null && by?.id === viewerId)
        .map(({ id }) => id),
    )
    const news = [
      ...changes
        .filter(
          ({ id, question_id: asked }) => !before.has(id) && (asked === null || !mine.has(asked)),
        )
        .map(
          (change) =>
            `${change.status === 'not_changed' ? 'Not changed' : 'Changed'}: ${nameOf(change)}.`,
        ),
      ...questions
        // A settled one is open again when what settled it turns out to say something else.
        .filter(
          ({ id, status }) =>
            status === 'open' && (!before.has(id) || before.get(id) === 'settled'),
        )
        .map((question) => `Question: ${questionText(question)}`),
    ]
    if (news.length > 0) announce(news.join(' '))
  }, [viewerId, changes, questions])
}
