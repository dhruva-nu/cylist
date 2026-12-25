/**
 * Reading meetings, and keeping what is read up to date.
 *
 * The project's socket says when a meeting has something new in it, and
 * everything read under `queryKeys.meeting` is then read again. Where there is
 * no socket for the project — a proxy that will not carry one, or a page on
 * another project while the meeting runs on — a live meeting is polled instead,
 * at about the pace somebody reading along would notice.
 */

import { useInfiniteQuery, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError, api, type Meeting, type MeetingLine } from '../../api/client'
import { queryKeys } from '../../api/queries'
import { useBoardSocket } from '../useBoardSocket'

const POLL_MS = 2_500

/**
 * How a meeting is read. Never from a cache alone: what was missed while the
 * page was elsewhere was missed for good, because no socket was listening.
 */
function useKeptLive(projectKey: string, live: boolean) {
  const { connected } = useBoardSocket(projectKey)
  return { staleTime: 0, refetchInterval: live && !connected ? POLL_MS : (false as const) }
}

/** A project's meetings, newest first, a page at a time. */
export function useMeetingList(projectKey: string) {
  return useInfiniteQuery({
    queryKey: queryKeys.meetings(projectKey),
    queryFn: ({ pageParam, signal }) => api.listMeetings(projectKey, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next,
    staleTime: 0,
  })
}

export function useMeeting(meetingId: string, projectKey: string) {
  const { staleTime, refetchInterval } = useKeptLive(projectKey, true)
  return useQuery({
    queryKey: queryKeys.meeting(meetingId),
    queryFn: ({ signal }) => api.getMeeting(meetingId, signal),
    staleTime,
    refetchInterval: (query) => (query.state.data?.phase === 'live' ? refetchInterval : false),
    // A meeting that is not there will not be there in a second either.
    retry: (failures, error) =>
      !(error instanceof ApiError && error.code === 'not_found') && failures < 2,
  })
}

/** Keep what an answer said of a meeting, where everything that draws it looks. */
export async function rememberMeeting(queryClient: QueryClient, said: Meeting): Promise<void> {
  const queryKey = queryKeys.meeting(said.id)
  // A read that set off before this answer would otherwise land after it.
  await queryClient.cancelQueries({ queryKey, exact: true })
  queryClient.setQueryData(queryKey, said)
  void queryClient.invalidateQueries({ queryKey: queryKeys.meetings(said.project_key) })
}

/** The lines as far as they have been read, in the pages they were read in. */
export interface LinePages {
  pages: { after: string | null; items: MeetingLine[] }[]
}

/** How many of the last lines may still be growing. More than one, because speech overlaps. */
const UNSETTLED = 10

/**
 * Read the transcript, again only from where it can have changed.
 *
 * Lines are only ever added at the end, but one can grow, and its state change,
 * after it first appears. So a page that is full and settled is kept as it is:
 * an hour's meeting is hundreds of lines, and a nudge comes with every one.
 */
export async function fetchLines(
  meetingId: string,
  previous: LinePages | undefined,
  signal?: AbortSignal,
): Promise<LinePages> {
  const kept = previous?.pages.slice(0, firstUnsettled(previous.pages)) ?? []
  const pages = [...kept]
  let after = previous?.pages[kept.length]?.after ?? null
  do {
    let page
    try {
      page = await api.listMeetingLines(meetingId, after, signal)
    } catch (error) {
      // The line a page began after has gone: the transcript was deleted.
      if (kept.length > 0 && error instanceof ApiError && error.code === 'unprocessable') {
        return fetchLines(meetingId, undefined, signal)
      }
      throw error
    }
    pages.push({ after, items: page.items })
    after = page.next
  } while (after !== null)
  return { pages }
}

/** The first page holding a line that may still change. */
function firstUnsettled(pages: LinePages['pages']): number {
  let settled = pages.reduce((total, page) => total + page.items.length, 0) - UNSETTLED
  const at = pages.findIndex(({ items }) => {
    settled -= items.length
    return settled < 0 || items.some((line) => line.state === 'checking')
  })
  return at === -1 ? 0 : at
}

/** Everything said, changed and asked in a meeting. */
export function useMeetingRecord(meetingId: string, projectKey: string, live: boolean) {
  const queryClient = useQueryClient()
  const kept = useKeptLive(projectKey, live)
  const lines = useQuery({
    queryKey: queryKeys.meetingLines(meetingId),
    queryFn: ({ signal }) =>
      fetchLines(
        meetingId,
        queryClient.getQueryData<LinePages>(queryKeys.meetingLines(meetingId)),
        signal,
      ),
    ...kept,
  })
  const changes = useQuery({
    queryKey: queryKeys.meetingChanges(meetingId),
    queryFn: ({ signal }) => api.listMeetingChanges(meetingId, signal),
    ...kept,
  })
  const questions = useQuery({
    queryKey: queryKeys.meetingQuestions(meetingId),
    queryFn: ({ signal }) => api.listMeetingQuestions(meetingId, signal),
    ...kept,
  })
  const said = useMemo(() => lines.data?.pages.flatMap((page) => page.items), [lines.data])
  return {
    lines: said,
    changes: changes.data,
    questions: questions.data,
    error: lines.error ?? changes.error ?? questions.error,
  }
}
