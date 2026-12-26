/** Meetings: listening to one, reading what was said and done, and correcting it. */

import { jsonBody, request } from './http'
import type {
  Meeting,
  MeetingAnswer,
  MeetingChange,
  MeetingInput,
  MeetingLine,
  MeetingQuestion,
  MeetingStarted,
} from './meetingTypes'
import { everyPage, fetchPage } from './paging'

export * from './meetingTypes'

/** How many meetings the list reads at a time. */
const MEETINGS_PAGE = 30

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', ...(body === undefined ? {} : { body: jsonBody(body) }) })

/** How long to wait for one answer about a meeting before asking again is quicker. */
const READ_LIMIT_MS = 5_000

/**
 * Read with a time limit, past which it fails as if there were no network.
 *
 * On a line that loses packets a request can hang for half a minute without
 * failing, and everything that would have asked again waits for it. A person is
 * reading along with these, and a microphone is turned off by one of them.
 */
async function inTime<T>(
  signal: AbortSignal | undefined,
  read: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  // By hand, because `AbortSignal.any` is newer than some browsers in use.
  const either = new AbortController()
  const giveUp = () => either.abort()
  if (signal?.aborted) giveUp()
  signal?.addEventListener('abort', giveUp)
  const timer = setTimeout(giveUp, READ_LIMIT_MS)
  try {
    return await read(either.signal)
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', giveUp)
  }
}

/** One page of what is under a meeting. The limit is each page's own, however many there are. */
const pageOf = <T>(path: string, after: string | null, signal?: AbortSignal) =>
  inTime(signal, (limited) => fetchPage<T>(path, after, undefined, limited))

export const meetingsApi = {
  listMeetings: (projectKey: string, after: string | null, signal?: AbortSignal) =>
    fetchPage<Meeting>(`/projects/${projectKey}/meetings`, after, MEETINGS_PAGE, signal),
  /** Creates it, already listening: have the microphone before calling this. */
  startMeeting: (projectKey: string, input: MeetingInput) =>
    post<MeetingStarted>(`/projects/${projectKey}/meetings`, input),
  getMeeting: (meetingId: string, signal?: AbortSignal) =>
    inTime(signal, (limited) => request<Meeting>(`/meetings/${meetingId}`, { signal: limited })),
  deleteMeeting: (meetingId: string) =>
    request<{ ok: true }>(`/meetings/${meetingId}`, { method: 'DELETE' }),
  pauseMeeting: (meetingId: string) => post<Meeting>(`/meetings/${meetingId}/pause`),
  /** Listens again, on a session of its own: have the microphone first here too. */
  resumeMeeting: (meetingId: string) => post<MeetingStarted>(`/meetings/${meetingId}/resume`),
  endMeeting: (meetingId: string) => post<Meeting>(`/meetings/${meetingId}/end`),

  listMeetingLines: (meetingId: string, after: string | null, signal?: AbortSignal) =>
    pageOf<MeetingLine>(`/meetings/${meetingId}/lines`, after, signal),
  listMeetingChanges: (meetingId: string, signal?: AbortSignal) =>
    everyPage((after) => pageOf<MeetingChange>(`/meetings/${meetingId}/changes`, after, signal)),
  listMeetingQuestions: (meetingId: string, signal?: AbortSignal) =>
    everyPage((after) =>
      pageOf<MeetingQuestion>(`/meetings/${meetingId}/questions`, after, signal),
    ),

  undoMeetingChange: (changeId: string) => post<MeetingChange>(`/meeting-changes/${changeId}/undo`),
  putBackMeetingChange: (changeId: string) =>
    post<MeetingChange>(`/meeting-changes/${changeId}/put-back`),
  answerMeetingQuestion: (questionId: string, answer: MeetingAnswer) =>
    post<MeetingQuestion>(`/meeting-questions/${questionId}/answer`, answer),
  askMeetingQuestionAgain: (questionId: string) =>
    post<MeetingQuestion>(`/meeting-questions/${questionId}/ask-again`),
}
