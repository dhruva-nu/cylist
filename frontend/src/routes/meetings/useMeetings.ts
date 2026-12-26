/**
 * Reading meetings, and keeping what is read up to date.
 *
 * The project's socket says when a meeting has something new in it, and
 * everything read under `queryKeys.meeting` is then read again. Where there is
 * no socket for the project — a proxy that will not carry one, or a page on
 * another project while the meeting runs on — a live meeting is polled instead,
 * at about the pace somebody reading along would notice. A read that fails is
 * asked again at that pace either way.
 */

import { useInfiniteQuery, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef } from 'react'
import { ApiError, api, type Meeting, type MeetingLine, type MeetingPhase } from '../../api/client'
import { queryKeys } from '../../api/queries'
import { readAgain } from '../../api/readAgain'
import { useBoardSocket } from '../useBoardSocket'
import { isRefusal, useLastingError } from './useLastingError'

const POLL_MS = 2_500
/** Nothing is being said while it is paused, but somebody may press Resume. */
const PAUSED_POLL_MS = 10_000
/**
 * How long after it stops there may still be something to come. What was heard
 * before Pause or End is gone through for up to 15 seconds after it, and the
 * rest is for the last of that to be asked about.
 */
const STILL_FINISHING_MS = 20_000

/** How long to wait before asking again of a meeting that has been in `phase` for a while. */
export function pollEvery(phase: MeetingPhase | undefined, forMs: number): number | false {
  if (phase === undefined) return false
  if (phase === 'live' || forMs < STILL_FINISHING_MS) return POLL_MS
  return phase === 'paused' ? PAUSED_POLL_MS : false
}

/**
 * The pace at which a meeting is asked about where no socket tells of it.
 *
 * Timed from when this page learnt of the phase and not from the server's
 * clock, which need not agree with this one.
 */
function usePace(projectKey: string): (phase: MeetingPhase | undefined) => number | false {
  const { connected } = useBoardSocket(projectKey)
  const since = useRef<{ phase: MeetingPhase | undefined; at: number }>({ phase: undefined, at: 0 })
  return (phase) => {
    if (since.current.phase !== phase) since.current = { phase, at: Date.now() }
    return connected ? false : pollEvery(phase, Date.now() - since.current.at)
  }
}

/**
 * How everything about a meeting is read: never from a cache alone, because
 * what was missed while the page was elsewhere was missed for good, with no
 * socket listening.
 *
 * One that fails is not retried but read again, by `soon`. A retry waits for the
 * tab to be looked at, and every later read, whoever asks for it, waits with
 * it: one failure in a hidden tab would leave a microphone on with nobody
 * asking after its meeting. A read begun while offline would wait for the same
 * thing, and `offlineFirst` sends it.
 */
const READING = { staleTime: 0, retry: false, networkMode: 'offlineFirst' } as const

/**
 * When to read again: after a failure soon, whatever the phase and whether or
 * not a socket is up, since the nudge that asked for it has been and gone; and
 * otherwise at the `usual` pace.
 */
function soon(error: Error | null, usual: number | false): number | false {
  return error !== null && !isRefusal(error) ? POLL_MS : usual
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

export function useMeeting(
  meetingId: string,
  projectKey: string,
  {
    watched = false,
  }: {
    /** Ask whatever the socket says, and in a hidden tab too: a microphone hangs on the answer. */
    watched?: boolean
  } = {},
) {
  const pace = usePace(projectKey)
  return useQuery({
    ...READING,
    queryKey: queryKeys.meeting(meetingId),
    queryFn: ({ signal }) => api.getMeeting(meetingId, signal),
    refetchInterval: ({ state: { data, error } }) =>
      watched ? POLL_MS : soon(error, pace(data?.phase)),
    refetchIntervalInBackground: watched,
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
export function useMeetingRecord(meetingId: string, projectKey: string, phase: MeetingPhase) {
  const queryClient = useQueryClient()
  const pace = usePace(projectKey)
  const kept = {
    ...READING,
    refetchInterval: ({ state: { error } }: { state: { error: Error | null } }) =>
      soon(error, pace(phase)),
  }

  // Read once more whenever it stops or goes on, socket or no socket: the last
  // thing before the change may be what the change was heard ahead of.
  const read = useRef(phase)
  useEffect(() => {
    if (read.current === phase) return
    read.current = phase
    void readAgain(queryClient, queryKeys.meetingLines(meetingId))
    void readAgain(queryClient, queryKeys.meetingChanges(meetingId))
    void readAgain(queryClient, queryKeys.meetingQuestions(meetingId))
  }, [queryClient, meetingId, phase])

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
  const linesError = useLastingError(lines)
  const changesError = useLastingError(changes)
  const questionsError = useLastingError(questions)
  const said = useMemo(() => lines.data?.pages.flatMap((page) => page.items), [lines.data])
  // One that was asked again, better, is not asked twice.
  const asked = useMemo(
    () =>
      questions.data?.filter(
        ({ status, replaced_by: better }) => status !== 'settled' || better === null,
      ),
    [questions.data],
  )
  return {
    lines: said,
    changes: changes.data,
    questions: asked,
    /** What has kept one of them from being read for a while. */
    error: linesError ?? changesError ?? questionsError,
  }
}
