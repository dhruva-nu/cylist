import { useEffect, useRef } from 'react'
import type { MeetingChange, MeetingQuestion } from '../../api/client'
import { announce } from '../../components/announcements'
import { nameOf, questionText } from './meetingText'

/**
 * Say what a live meeting has just done and asked, to whoever is not looking.
 *
 * What is there when the page opens is not news, and neither is what the reader
 * does: a question answered brings a change with it, and that was announced as
 * the answer. The lines themselves are never read out. The reader is in the
 * room, and heard them.
 */
export function useAnnounceNews(
  live: boolean,
  changes: MeetingChange[] | undefined,
  questions: MeetingQuestion[] | undefined,
): void {
  const known = useRef<Set<string> | null>(null)
  useEffect(() => {
    if (!changes || !questions) return
    const before = known.current
    known.current = new Set([...changes, ...questions].map(({ id }) => id))
    if (before === null || !live) return
    const news = [
      ...changes
        .filter(({ id, question_id: asked }) => !before.has(id) && asked === null)
        .map(
          (change) =>
            `${change.status === 'not_changed' ? 'Not changed' : 'Changed'}: ${nameOf(change)}.`,
        ),
      ...questions
        .filter(({ id, status }) => !before.has(id) && status === 'open')
        .map((question) => `Question: ${questionText(question)}`),
    ]
    if (news.length > 0) announce(news.join(' '))
  }, [live, changes, questions])
}
