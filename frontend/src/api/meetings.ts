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
import { fetchAllPages, fetchPage } from './paging'

export * from './meetingTypes'

/** How many meetings the list reads at a time. */
const MEETINGS_PAGE = 30

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', ...(body === undefined ? {} : { body: jsonBody(body) }) })

export const meetingsApi = {
  listMeetings: (projectKey: string, after: string | null, signal?: AbortSignal) =>
    fetchPage<Meeting>(`/projects/${projectKey}/meetings`, after, MEETINGS_PAGE, signal),
  /** Creates it, already listening: have the microphone before calling this. */
  startMeeting: (projectKey: string, input: MeetingInput) =>
    post<MeetingStarted>(`/projects/${projectKey}/meetings`, input),
  getMeeting: (meetingId: string, signal?: AbortSignal) =>
    request<Meeting>(`/meetings/${meetingId}`, { signal }),
  deleteMeeting: (meetingId: string) =>
    request<{ ok: true }>(`/meetings/${meetingId}`, { method: 'DELETE' }),
  pauseMeeting: (meetingId: string) => post<Meeting>(`/meetings/${meetingId}/pause`),
  /** Listens again, on a session of its own: have the microphone first here too. */
  resumeMeeting: (meetingId: string) => post<MeetingStarted>(`/meetings/${meetingId}/resume`),
  endMeeting: (meetingId: string) => post<Meeting>(`/meetings/${meetingId}/end`),

  listMeetingLines: (meetingId: string, after: string | null, signal?: AbortSignal) =>
    fetchPage<MeetingLine>(`/meetings/${meetingId}/lines`, after, undefined, signal),
  listMeetingChanges: (meetingId: string, signal?: AbortSignal) =>
    fetchAllPages<MeetingChange>(`/meetings/${meetingId}/changes`, signal),
  listMeetingQuestions: (meetingId: string, signal?: AbortSignal) =>
    fetchAllPages<MeetingQuestion>(`/meetings/${meetingId}/questions`, signal),

  undoMeetingChange: (changeId: string) => post<MeetingChange>(`/meeting-changes/${changeId}/undo`),
  putBackMeetingChange: (changeId: string) =>
    post<MeetingChange>(`/meeting-changes/${changeId}/put-back`),
  answerMeetingQuestion: (questionId: string, answer: MeetingAnswer) =>
    post<MeetingQuestion>(`/meeting-questions/${questionId}/answer`, answer),
  askMeetingQuestionAgain: (questionId: string) =>
    post<MeetingQuestion>(`/meeting-questions/${questionId}/ask-again`),
}
