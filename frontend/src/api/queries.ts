/**
 * The reads more than one screen makes, each under the one key every reader
 * shares.
 *
 * react-query answers every reader of a key from one request and refreshes
 * them all when it is invalidated — which only works while they all spell the
 * key the same way. A key written out by hand at each call site is how an
 * upload appears in one list and not the one beside it, so the shared ones are
 * spelled here, once, along with the hook that reads each.
 */

import { useMutation, useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback } from 'react'
import { ApiError, api, type Task } from './client'

export const queryKeys = {
  identity: ['me'],
  setup: ['setup'],
  voice: ['voice'],
  projects: ['projects'],
  people: ['people'],
  hookEvents: ['hook-events'],
  allFeatures: ['features'],
  /** The flags on for the reader, working in this project or in none. */
  features: (projectKey: string | null) => ['features', projectKey],
  /** Everything the `/featureflag` page reads, which its sign-out forgets. */
  allFlagAdmin: ['feature-flags'],
  flags: ['feature-flags', 'flags'],
  flagTargets: (flagId: string) => ['feature-flags', 'targets', flagId],
  flagSearch: (flagId: string, kind: string, q: string) => [
    'feature-flags',
    'search',
    flagId,
    kind,
    q,
  ],
  project: (projectKey: string) => ['project', projectKey],
  members: (projectKey: string) => ['members', projectKey],
  roles: (projectKey: string) => ['roles', projectKey],
  permissions: (projectKey: string) => ['permissions', projectKey],
  board: (projectKey: string) => ['board', projectKey],
  templates: (projectKey: string) => ['templates', projectKey],
  tasks: (projectKey: string) => ['tasks', projectKey],
  /** The board's cards in cold storage — off the board, so not in `tasks`. */
  coldStorage: (projectKey: string) => ['cold-storage', projectKey],
  /** Every card's detail, whichever project it is on. */
  allTasks: ['task'],
  task: (taskId: string | null) => ['task', taskId],
  /**
   * The history under a card's timeline. A prefix of every page's key, so
   * invalidating it refreshes whichever page is showing.
   */
  taskHistory: (taskId: string) => ['task-history', taskId],
  /** One page of a card's history; a key under `taskHistory`, so that refreshes it too. */
  taskHistoryPage: (taskId: string, page: number) => ['task-history', taskId, page],
  /** Every card's history, whichever card and project. */
  allTaskHistory: ['task-history'],
  /** What the agents on a card have read, edited, run and said. */
  agentFeed: (taskId: string) => ['agent-feed', taskId],
  /** Every card's agent feed. */
  allAgentFeeds: ['agent-feed'],
  /** A project's meetings, newest first. */
  meetings: (projectKey: string) => ['meetings', projectKey],
  /**
   * One meeting. A prefix of everything read under it — its lines, changes and
   * questions — so invalidating it refreshes all that is showing.
   */
  meeting: (meetingId: string) => ['meeting', meetingId],
  /** Every meeting, whichever project it is on. */
  allMeetings: ['meeting'],
  /** A day's plan. The project's plans share the two-part prefix `todayPlans`. */
  todayPlan: (projectKey: string, day: string) => ['today', projectKey, day],
  /** Every day of the project's plans. */
  todayPlans: (projectKey: string) => ['today', projectKey],
  dayReport: (projectKey: string, day: string, zone: string) => [
    'day-report',
    projectKey,
    day,
    zone,
  ],
  /** Every day of the project's reports. */
  dayReports: (projectKey: string) => ['day-report', projectKey],
  skills: (projectKey: string) => ['skills', projectKey],
  teamAgents: (projectKey: string) => ['team-agents', projectKey],
  /** The team agents put on one card, by its reference. */
  agentRuns: (taskRef: string) => ['agent-runs', taskRef],
  agentFlows: (taskRef: string) => ['agent-flows', taskRef],
  agentWorkflows: (projectKey: string) => ['agent-workflows', projectKey],
  agentTriggers: (projectKey: string) => ['agent-triggers', projectKey],
  /** Where a project's agents run on the server. */
  projectServer: (projectKey: string) => ['project-server', projectKey],
  /** The runs waiting for the server or on it. Under `allAgentRuns`, as runs are. */
  serverRuns: (projectKey: string) => ['agent-runs', 'server', projectKey],
  /** The reader's own keys for running agents, and those a project shares. */
  myAgentKeys: ['agent-keys', 'mine'],
  sharedAgentKeys: (projectKey: string) => ['agent-keys', 'project', projectKey],
  /** Every file and link in the project, flat — the `>` picker's choices. */
  projectItems: (projectKey: string) => ['project-items', projectKey],
  folderTree: (projectKey: string) => ['folder-tree', projectKey],
  folderChildren: (folderId: string | null) => ['folder-children', folderId],
  /** Every folder's children, whichever folder. */
  allFolderChildren: ['folder-children'],
  docTree: (projectKey: string) => ['docs', projectKey],
  doc: (docId: string | null | undefined) => ['doc', docId],
  /** Every question asked of the project's docs. */
  docAnswers: (projectKey: string) => ['doc-answer', projectKey],
  docAnswer: (projectKey: string, question: string | null | undefined) => [
    'doc-answer',
    projectKey,
    question,
  ],
  hooks: (projectKey: string) => ['hooks', projectKey],
  hookDeliveries: (hookId: string) => ['hook-deliveries', hookId],
  vaultTrees: (projectKey: string) => ['vault-trees', projectKey],
  /** Every reading of the project's trees' contents, whichever trees there were. */
  vaultTreeDetailsOf: (projectKey: string) => ['vault-tree-details', projectKey],
  /** The trees' contents, keyed on which trees there are so a new one is read. */
  vaultTreeDetails: (projectKey: string, treeIds: string) => [
    'vault-tree-details',
    projectKey,
    treeIds,
  ],
  /** Every project's board cards: what a write that does not know the project refreshes. */
  allBoardCards: ['tasks'],
  /** Every project's columns. */
  allBoards: ['board'],
  /** Every project's hooks, and every hook's delivery log. */
  allHooks: ['hooks'],
  allHookDeliveries: ['hook-deliveries'],
  /** Every project's vault: its trees, and what is in them. */
  allVaultTrees: ['vault-trees'],
  allVaultTreeDetails: ['vault-tree-details'],
  /** Every project's docs: the tree, any one doc, and the answers drawn from them. */
  allDocTrees: ['docs'],
  allDocs: ['doc'],
  allDocAnswers: ['doc-answer'],
  allSkills: ['skills'],
  allTeamAgents: ['team-agents'],
  allAgentRuns: ['agent-runs'],
  allAgentFlows: ['agent-flows'],
  allAgentWorkflows: ['agent-workflows'],
  allAgentTriggers: ['agent-triggers'],
  allProjectServers: ['project-server'],
  allAgentKeys: ['agent-keys'],
  /** Every project's folders, and what is in them, and the flat list of its files. */
  allFolderTrees: ['folder-tree'],
  allProjectItems: ['project-items'],
  goals: (projectKey: string) => ['goals', projectKey],
  /** Every goal's page, whichever project it is on. */
  allGoals: ['goal'],
  goal: (goalRef: string) => ['goal', goalRef],
  /** What is read under one meeting, each beneath `meeting` so that refreshes it too. */
  meetingLines: (meetingId: string) => ['meeting', meetingId, 'lines'],
  meetingChanges: (meetingId: string) => ['meeting', meetingId, 'changes'],
  meetingQuestions: (meetingId: string) => ['meeting', meetingId, 'questions'],
} as const satisfies Record<string, QueryKey | ((...args: never[]) => QueryKey)>

/**
 * A mutation's `meta` for one that invalidates what it changes itself, which
 * excuses it from the refetch of everything that follows any other write
 * (`main.tsx`). Only for a write whose keys are listed in full — a key it
 * forgets is a list that stays stale until a reload.
 */
export const refreshesItself = { refreshesItself: true } as const

/**
 * A mutation's `meta` for one that says what it changes: only those queries are
 * read again, instead of every one on screen (`main.tsx`).
 *
 * Narrower than `refreshesItself`, which leaves the refetch to the write's own
 * code and so cannot be checked in one place. Where the keys are listed here,
 * a write to the hooks cannot cost the board its cards. Give it nothing for a
 * write that changes nothing anybody has cached — a secret revealed, a line
 * copied.
 */
export function invalidates(...keys: QueryKey[]) {
  return { invalidates: keys } as const
}

/**
 * What each area of the app caches, for a write there to name.
 *
 * Whole areas rather than the one project or row a write was made on: only a
 * query somebody is looking at is read again, so the width costs nothing, and a
 * write made from a dialog that does not know its project still reaches every
 * reader. An area's writes never touch the board's cards or the directory;
 * that is what puts them here rather than on the blanket refetch.
 */
export const affects = {
  hooks: [queryKeys.allHooks, queryKeys.allHookDeliveries],
  vault: [queryKeys.allVaultTrees, queryKeys.allVaultTreeDetails],
  docs: [queryKeys.allDocTrees, queryKeys.allDocs, queryKeys.allDocAnswers],
  skills: [queryKeys.allSkills],
  teamAgents: [
    queryKeys.allTeamAgents,
    queryKeys.allAgentWorkflows,
    queryKeys.allAgentTriggers,
    queryKeys.allAgentRuns,
    queryKeys.allAgentFlows,
  ],
  agentRuns: [queryKeys.allAgentRuns, queryKeys.allAgentFlows],
  projectServer: [queryKeys.allProjectServers],
  agentKeys: [queryKeys.allAgentKeys],
  files: [queryKeys.allFolderTrees, queryKeys.allFolderChildren, queryKeys.allProjectItems],
} as const satisfies Record<string, readonly QueryKey[]>

/**
 * How long a list that hardly ever changes counts as fresh: who you are, what
 * you may do, the projects, a project and its people and templates.
 *
 * The default is half a minute, and every time the tab comes back into view
 * whatever is older than that is read again — which, for a reader moving
 * between this and a terminal, was all of these every visit. A change to one
 * from this tab still shows at once, because a write invalidates them
 * regardless of age; this only decides how soon someone else's change is
 * noticed.
 */
const SETTLED_MS = 5 * 60_000

/**
 * Who this session is.
 *
 * Not being signed in is an answer rather than a failure, so it is not retried
 * — the gate in `App.tsx` turns it into the sign-in screen straight away.
 */
/** Whether a project's agents can run on the server, and in which repository. */
export function useProjectServer(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.projectServer(projectKey),
    queryFn: ({ signal }) => api.getProjectServer(projectKey, signal),
    staleTime: SETTLED_MS,
  })
}

export function useIdentity() {
  return useQuery({
    queryKey: queryKeys.identity,
    queryFn: ({ signal }) => api.me(signal),
    staleTime: SETTLED_MS,
    retry: (failureCount, error) =>
      !(error instanceof ApiError && error.isUnauthenticated) && failureCount < 2,
  })
}

/**
 * Whether to draw anything of the voice layer.
 *
 * Off until the server says otherwise, and off if it cannot be asked: a mic
 * that is not there is a smaller loss than one that does nothing. Off, too,
 * for a session with no person behind it, which the server gives no voice.
 */
export function useVoiceOn(): boolean {
  const identity = useIdentity()
  const somebody = Boolean(identity.data?.person)
  const voice = useQuery({
    queryKey: queryKeys.voice,
    queryFn: ({ signal }) => api.voiceStatus(signal),
    enabled: somebody,
    staleTime: SETTLED_MS,
    retry: false,
  })
  return somebody && voice.data?.enabled === true
}

/**
 * Whether the feature `key` is on for the reader (CYLIST-219):
 * `if (useFeature('new-board', projectKey))`. Off until the answer arrives, and
 * off for a key nobody has made. Pass the project when the feature is in one,
 * so a flag turned on for that project counts.
 */
export function useFeature(key: string, projectKey?: string): boolean {
  const features = useQuery({
    queryKey: queryKeys.features(projectKey ?? null),
    queryFn: ({ signal }) => api.features(projectKey, signal),
    staleTime: SETTLED_MS,
  })
  return features.data?.keys.includes(key) ?? false
}

/** What this deployment is, and whether anybody can sign in to it yet. */
export function useSetup() {
  return useQuery({ queryKey: queryKeys.setup, queryFn: ({ signal }) => api.setup(signal) })
}

export function useProjects() {
  return useQuery({
    queryKey: queryKeys.projects,
    queryFn: ({ signal }) => api.listProjects(signal),
    staleTime: SETTLED_MS,
  })
}

export function useProject(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.project(projectKey),
    queryFn: ({ signal }) => api.getProject(projectKey, signal),
    staleTime: SETTLED_MS,
  })
}

/** The whole directory, every project's people together. */
export function usePeople() {
  return useQuery({ queryKey: queryKeys.people, queryFn: ({ signal }) => api.listPeople(signal) })
}

export function useMembers(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.members(projectKey),
    queryFn: ({ signal }) => api.listMembers(projectKey, signal),
    staleTime: SETTLED_MS,
  })
}

/** The project's roles, as the screen that manages them lists them. */
export function useRoles(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.roles(projectKey),
    queryFn: ({ signal }) => api.listRoles(projectKey, signal),
  })
}

/**
 * The project's permission grid: what each role may do, the words to draw it
 * with, and what the reader may do here.
 */
export function usePermissionGrid(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.permissions(projectKey),
    queryFn: ({ signal }) => api.getPermissions(projectKey, signal),
    staleTime: SETTLED_MS,
  })
}

/** The board's columns, and the limits the server holds them to. */
/** Read nothing until `enabled` says there is something to read — see `useTasks`. */
interface ReadOptions {
  enabled?: boolean | undefined
}

export function useBoard(projectKey: string, { enabled = true }: ReadOptions = {}) {
  return useQuery({
    queryKey: queryKeys.board(projectKey),
    queryFn: ({ signal }) => api.listColumns(projectKey, signal),
    enabled,
  })
}

export function useTemplates(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.templates(projectKey),
    queryFn: ({ signal }) => api.listTemplates(projectKey, signal),
    staleTime: SETTLED_MS,
  })
}

/** How far down one column of the board has been read. */
export interface ColumnCards {
  column_id: string
  /** Cards in the column in all, read or not. */
  total: number
  /** The cursor for the cards below the ones read. Null once all are. */
  next: string | null
  /** How many pages of it have been read — what a refetch reads again. */
  pages: number
}

/**
 * The board's cards as far as they have been read.
 *
 * A column arrives a page at a time (CYLIST-130): the board reads the top of
 * every column, and the reader asks for more of one. `tasks` is every card
 * read so far, left to right and top to bottom, which is the shape everything
 * that draws or searches the board already took.
 */
export interface BoardCards {
  tasks: Task[]
  columns: ColumnCards[]
}

/**
 * Read the board, as deep into each column as `previous` had read it.
 *
 * A refetch — the socket ringing, a write landing — reads the board again,
 * and one that went back to the first page of every column would take away
 * the cards the reader had asked for. A cursor whose card has since left the
 * column is refused, and the column then stops where it got to.
 */
export async function fetchBoardCards(
  projectKey: string,
  previous?: BoardCards,
  signal?: AbortSignal,
): Promise<BoardCards> {
  const board = await api.listTasks(projectKey, undefined, signal)
  const tasks: Task[] = []
  const columns: ColumnCards[] = []
  for (const column of board.columns) {
    const wanted = previous?.columns.find((read) => read.column_id === column.column_id)?.pages ?? 1
    let { next } = column
    let pages = 1
    tasks.push(...column.items)
    while (next && pages < wanted) {
      try {
        const page = await api.listColumnTasks(column.column_id, next, undefined, signal)
        tasks.push(...page.items)
        next = page.next
        pages += 1
      } catch (error) {
        if (error instanceof ApiError && error.code === 'unprocessable') break
        throw error
      }
    }
    columns.push({ column_id: column.column_id, total: column.total, next, pages })
  }
  return { tasks, columns }
}

/** The board's cards, as far as each column has been read — see `BoardCards`. */
export function useTasks(projectKey: string, { enabled = true }: ReadOptions = {}) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: queryKeys.tasks(projectKey),
    enabled,
    queryFn: ({ signal }) =>
      fetchBoardCards(
        projectKey,
        queryClient.getQueryData<BoardCards>(queryKeys.tasks(projectKey)),
        signal,
      ),
  })
}

/**
 * Read the next page of one column into the board's cards.
 *
 * Appended to what is in hand rather than refetched, so the cards above stay
 * where the reader left them; a card that has since moved into the page is
 * not drawn twice.
 */
export function useLoadMoreCards(projectKey: string) {
  const queryClient = useQueryClient()
  const key = queryKeys.tasks(projectKey)
  return useMutation({
    // A read, not a write: it changes nothing anybody else has on screen, and
    // the refetch after a write would read every page it just appended again.
    meta: refreshesItself,
    mutationFn: async (columnId: string) => {
      const cursor = queryClient
        .getQueryData<BoardCards>(key)
        ?.columns.find((column) => column.column_id === columnId)?.next
      return cursor ? { columnId, page: await api.listColumnTasks(columnId, cursor) } : null
    },
    onSuccess: (loaded) => {
      if (!loaded) return
      queryClient.setQueryData<BoardCards>(key, (current) => {
        if (!current) return current
        const known = new Set(current.tasks.map((task) => task.id))
        return {
          tasks: [...current.tasks, ...loaded.page.items.filter((task) => !known.has(task.id))],
          columns: current.columns.map((column) =>
            column.column_id === loaded.columnId
              ? { ...column, next: loaded.page.next, pages: column.pages + 1 }
              : column,
          ),
        }
      })
    },
    // The cursor's card left the column; read the board again from the top.
    onError: () => queryClient.invalidateQueries({ queryKey: key }),
  })
}

/**
 * One card by its number, for the search box: the card may sit below what its
 * column has loaded. Null when there is no such card (or nothing asked for).
 */
export function useCardByNumber(projectKey: string, number: number | null) {
  return useQuery({
    queryKey: ['card-by-number', projectKey, number],
    enabled: number !== null,
    queryFn: async ({ signal }): Promise<Task | null> => {
      try {
        return await api.getTask(`${projectKey}-${number}`, signal)
      } catch (error) {
        if (error instanceof ApiError && error.code === 'not_found') return null
        throw error
      }
    },
    retry: false,
  })
}

export function useGoals(projectKey: string) {
  return useQuery({
    queryKey: queryKeys.goals(projectKey),
    queryFn: ({ signal }) => api.listGoals(projectKey, undefined, signal),
  })
}

/**
 * Mark several keys stale at once, and wait for what is on screen to refetch.
 *
 * What a screen calls after a change: the change touched more than the one
 * list it was made from, and each reader of the others should see it too.
 */
export function useInvalidate() {
  const queryClient = useQueryClient()
  return useCallback(
    async (...keys: QueryKey[]) => {
      await Promise.all(keys.map((queryKey) => queryClient.invalidateQueries({ queryKey })))
    },
    [queryClient],
  )
}
