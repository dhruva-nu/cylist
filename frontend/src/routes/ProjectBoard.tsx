/**
 * The Kanban board.
 *
 * Two rules from the API are visible in the UI rather than only enforced by
 * it: "+ Add a task" appears under the first column alone, because that is
 * where new work lands; and "Add a column" in the Board menu counts its
 * columns up to eight and then goes grey, because that is where a board stops
 * being readable.
 *
 * This file is the page: it loads the board, holds what the reader has asked
 * of it, and puts the pieces together. The pieces live in `./board/` — the
 * columns and cards, the toolbar, the drag and drop, and the arithmetic of
 * which cards are drawn where.
 *
 * A board per template: each of the project's templates is a board of its own,
 * its stages the columns, and cards with no template sit on General with the
 * project's own columns. The dial at the board's left edge switches between
 * them — see `board/boards.ts` and `board/BoardDial.tsx`.
 *
 * Dragging is not only a pointer gesture. A focused card is picked up with
 * space and walked between columns with the arrow keys, which is the same
 * operation through the same code path — see `board/keyboardDrag.ts`.
 */

import { closestCenter, DndContext, DragOverlay } from '@dnd-kit/core'
import { useLocation, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { Board, BoardColumn, Goal, Person, Task, Template } from '../api/client'
import { useCardByNumber, useIdentity, useLoadMoreCards, type ColumnCards } from '../api/queries'
import { TaskDialog } from '../components/TaskDialog'
import { isBlocked } from '../components/stall'
import { TemplateDialog } from '../components/TemplateDialog'
import { EmptyState, ErrorNotice, useAnnouncer } from '../components/ui'
import { readStored, writeStored } from '../storage'
import { anyAgentCounted } from './agentState'
import { hidesHold, type StatusChoice } from './boardHiding'
import { cardNumberIn, parseQuery, tokenize } from './boardSearch'
import { BoardDial, type DialBoard } from './board/BoardDial'
import { BoardGrid, type SharedColumnProps } from './board/BoardGrid'
import {
  boardsFor,
  cardsOnBoard,
  pickBoard,
  rememberedBoardKey,
  summariseBoard,
} from './board/boards'
import { peopleFromSearch, rememberedPeopleKey, searchFromPeople } from './board/boardPeople'
import { BoardToolbar, type ChosenFilters } from './board/BoardToolbar'
import { BulkBar } from './board/BulkBar'
import { summariseBulk, useBulkActions, type BulkOperation } from './board/bulkActions'
import { CardActionsContext, type CardActions } from './board/cardActions'
import { ColdStorageDialog } from './board/ColdStorageDialog'
import type { ColumnMore } from './board/Column'
import { ColumnDialog } from './board/ColumnDialog'
import { SCREEN_READER_INSTRUCTIONS } from './board/keyboardDrag'
import { narrowBoard, tasksByColumn } from './board/narrowBoard'
import { NobodysCards } from './board/PeopleFilter'
import { ReopenDialog } from './board/ReopenDialog'
import { LiftedTaskCard } from './board/TaskCard'
import { useBoardData } from './board/useBoardData'
import { useBoardDrag } from './board/useBoardDrag'
import { useBoardMutations } from './board/useBoardMutations'
import { useBoardView } from './board/useBoardView'
import { BoardAnnounce } from './CardPromptPopover'
import { usePermissions } from './usePermissions'

export function ProjectBoard() {
  const { projectKey } = useParams({ from: '/p/$projectKey/board' })
  const {
    q: initialQuery = '',
    who,
    board: boardKey,
    status = 'all',
  } = useSearch({ from: '/p/$projectKey/board' })
  const { board, tasks, members, templates, goals, live } = useBoardData(projectKey)
  // Already in hand: the sign-in gate does not draw a page until it is.
  const identity = useIdentity()

  // The members too, this time: without them the board cannot tell whether
  // to open on you, and guessing either way redraws it a moment later. And
  // the templates, which say which board this is: without them every card
  // would sit on General until they landed.
  if (board.isPending || tasks.isPending || members.isPending || templates.isPending) {
    return <EmptyState>Loading the board…</EmptyState>
  }
  if (board.error || tasks.error) return <ErrorNotice error={board.error ?? tasks.error} />

  return (
    // Keyed on the project, so walking to another board starts it afresh: a
    // search, an open card or a held drop belongs to the board it was made on.
    <LoadedBoard
      key={projectKey}
      projectKey={projectKey}
      initialQuery={initialQuery}
      who={who}
      boardKey={boardKey}
      status={status}
      meId={identity.data?.person?.id ?? null}
      board={board.data}
      tasks={tasks.data.tasks}
      columnCards={tasks.data.columns}
      members={members.data?.members ?? EMPTY}
      templates={templates.data ?? EMPTY}
      goals={goals.data ?? EMPTY}
      live={live}
    />
  )
}

/**
 * One shared empty list for whatever has not arrived yet, so a missing list is
 * the same list on every render rather than a new one each time.
 */
const EMPTY: never[] = []

/** Which dialog, if any, is open over the board. One at a time, never stacked. */
type BoardDialog =
  | { kind: 'task'; taskId: string }
  | { kind: 'newTask' }
  | { kind: 'newSubtask'; parentRef: string }
  | { kind: 'column'; column: BoardColumn | null }
  | { kind: 'templates' }
  | { kind: 'coldStorage' }

function LoadedBoard({
  projectKey,
  initialQuery,
  who,
  boardKey,
  status,
  meId,
  board,
  tasks,
  columnCards,
  members,
  templates,
  goals,
  live,
}: {
  projectKey: string
  /**
   * `?q=`, which is how a goal's page hands the board its own cards. Read once:
   * after that the box is the reader's, and rewriting it from the URL on every
   * render would take the cursor with it.
   */
  initialQuery: string
  /** `?who=`, whose cards the board shows — see `peopleFromSearch`. */
  who: string | undefined
  /** `?board=`, which template's board — see `board/boards.ts`. */
  boardKey: string | undefined
  /** `?status=`, the only cards to show. */
  status: StatusChoice
  /** The person signed in, where the session is one. */
  meId: string | null
  board: Board
  /** Every card read so far — a column arrives a page at a time. */
  tasks: Task[]
  /** How far down each column has been read, and how many cards each holds. */
  columnCards: ColumnCards[]
  members: Person[]
  templates: Template[]
  goals: Goal[]
  /** Whether the board's socket is up — see `useBoardMutations`. */
  live: boolean
}) {
  const may = usePermissions(projectKey)
  const { announce } = useAnnouncer()
  const view = useBoardView(projectKey)
  const { refresh, moveTask, moveSubStatus, setAssignee, reorderColumns } = useBoardMutations(
    projectKey,
    members,
    live,
  )
  const loadMore = useLoadMoreCards(projectKey)
  const bulk = useBulkActions(refresh)
  /** Cards picked with shift-click (CYLIST-202), in the order they were picked. */
  const [selected, setSelected] = useState<string[]>([])
  /** Whether the toolbar's blocked count is pressed, dimming every other card. */
  const [spotlight, setSpotlight] = useState(false)
  const [bulkError, setBulkError] = useState<Error | null>(null)
  const boardRef = useRef<HTMLDivElement>(null)
  const [dialog, setDialog] = useState<BoardDialog | null>(null)
  /**
   * The search box and the quick filters. The search box already parses
   * `goal:` and `blk:`/`hld:` tags, but a tag has to be known to be typed —
   * the goal and status selects are the same two questions asked as a pair of
   * dropdowns, for whoever would rather point than type, and the agent chips
   * (CYLIST-90) are every card, the ones that need you, or the busy ones.
   */
  const [chosen, setChosen] = useState<Omit<ChosenFilters, 'people' | 'status'>>(() => ({
    search: initialQuery,
    goal: 'all',
    agent: 'all',
  }))
  // Voice opens a board to show what it is talking about, and a search left
  // from before would hide it. Settled during render, like the agent chip below.
  const openedByVoice = useLocation({ select: ({ state }) => state.openedByVoice })
  const [cleared, setCleared] = useState(openedByVoice)
  if (openedByVoice !== undefined && openedByVoice !== cleared) {
    setCleared(openedByVoice)
    setChosen({ search: '', goal: 'all', agent: 'all' })
  }
  /**
   * Whose cards (CYLIST-99), which unlike the rest lives in the URL rather
   * than in this component: it is the one filter a board is opened onto, so a
   * link has to be able to carry it. Replaced rather than pushed, so Back
   * leaves the board instead of walking through every face pressed on it.
   *
   * Each pick is remembered too (CYLIST-110), and a board opened with no
   * `?who=` opens on it. Only a pick made here is: a shared link shows its
   * people without changing what your own visits open on.
   *
   * The status is in the URL beside it, because voice answers "what's blocked?"
   * by opening the board on just those cards. It is not remembered: a board
   * that opened on nothing but blocked cards would look like an empty one.
   */
  const navigate = useNavigate({ from: '/p/$projectKey/board' })
  const remembered = readStored(rememberedPeopleKey(projectKey))
  const filters: ChosenFilters = {
    ...chosen,
    status,
    people: peopleFromSearch(who, meId, members, remembered),
  }
  function setFilters(changes: Partial<ChosenFilters>) {
    const { people, status, ...rest } = changes
    if (people !== undefined) {
      writeStored(rememberedPeopleKey(projectKey), searchFromPeople(people))
      void navigate({
        search: (current) => ({ ...current, who: searchFromPeople(people) }),
        replace: true,
      })
    }
    if (status !== undefined) {
      void navigate({
        search: ({ status: _, ...current }) =>
          status === 'all' ? current : { ...current, status },
        replace: true,
      })
    }
    setChosen((current) => ({ ...current, ...rest }))
  }

  /**
   * Which template's board this is (`?board=`), and what is on it.
   *
   * The address first, so a link opens the board it names; then the board
   * last opened on this project; then General. Like the people filter, a
   * board picked here is remembered and replaces the address rather than
   * pushing it, so Back leaves the board instead of walking through every
   * board the dial turned past.
   */
  const boards = boardsFor(templates, board.columns)
  const rememberedBoard = readStored(rememberedBoardKey(projectKey))
  const current = pickBoard(boards, boardKey, rememberedBoard)
  function pickTemplateBoard(key: string) {
    writeStored(rememberedBoardKey(projectKey), key)
    void navigate({ search: (search) => ({ ...search, board: key }), replace: true })
  }
  // A card asked for by number may be further down its column than has loaded.
  const askedFor = useCardByNumber(
    projectKey,
    cardNumberIn(parseQuery(tokenize(filters.search)).freeText, projectKey),
  ).data
  const searched =
    askedFor && askedFor.column_id !== null && !tasks.some((task) => task.id === askedFor.id)
      ? [...tasks, askedFor]
      : tasks
  const boardTasks = cardsOnBoard(searched, current, boards)
  const dialBoards: DialBoard[] = boards.map((one) => ({
    key: one.key,
    name: one.name,
    summary: summariseBoard(one, one === current ? boardTasks : cardsOnBoard(tasks, one, boards)),
  }))

  // A chip pressed when the last agent on the board stops has nothing left to
  // narrow to, and the chips themselves go (CYLIST-97) — so the board lets go
  // of it rather than sitting empty under a filter nobody can see to release.
  // Settled during render, React's own pattern for state that follows props.
  if (chosen.agent !== 'all' && !anyAgentCounted(boardTasks)) {
    setChosen((current) => ({ ...current, agent: 'all' }))
  }

  /**
   * This board's columns. `board.columns` stays every column the project has,
   * for whatever rewrites them or names them — the menu, the dialogs, the
   * search box's `col:` tag.
   */
  const columns = current.columns
  const firstColumn = columns[0] ?? board.columns[0]
  const doneColumn = board.columns.at(-1)

  const { visibleTasks, cancelledCount, hidingCancelled, parsed, agentTally, peopleTally } =
    narrowBoard(
      boardTasks,
      { ...filters, showCancelled: view.showCancelled },
      board.columns,
      members,
    )
  const byColumn = tasksByColumn(columns, visibleTasks)

  // Counted off what is drawn, since those are the cards pressing it dims. Let
  // go of at none, like the agent chips above and for the same reason: the
  // button that would release it has gone.
  const blockedCount = visibleTasks.filter(isBlocked).length
  if (spotlight && blockedCount === 0) setSpotlight(false)

  const drag = useBoardDrag({
    // Every column, not this board's: a column dragged along the row is put
    // back among all of the project's, which is the order the server keeps.
    columns: board.columns,
    tasks,
    byColumn,
    templates,
    moveTask: moveTask.mutate,
    reorderColumns: reorderColumns.mutate,
    announce,
  })

  // Memoised so every card is not handed a new context value on renders where
  // nothing it can do has changed. A mutation's `mutate` is stable.
  const toggleSelected = useCallback(
    (taskId: string) =>
      setSelected((current) =>
        current.includes(taskId) ? current.filter((id) => id !== taskId) : [...current, taskId],
      ),
    [],
  )
  const selectedSet = useMemo(() => new Set(selected), [selected])
  const { mutate: mutateSubStatus } = moveSubStatus
  const { mutate: mutateAssignee } = setAssignee
  const cardActions = useMemo<CardActions>(
    () => ({
      projectKey,
      members,
      openTask: (taskId) => setDialog({ kind: 'task', taskId }),
      moveSubStatus: (taskId, index) => mutateSubStatus({ taskId, index }),
      setAssignee: (taskId, taskRef, assigneeId) => mutateAssignee({ taskId, taskRef, assigneeId }),
      selected: selectedSet,
      toggleSelected,
      spotlight,
    }),
    [projectKey, members, mutateSubStatus, mutateAssignee, selectedSet, toggleSelected, spotlight],
  )

  const mayWriteCards = may('tasks')

  // A card that has gone from the board — deleted, or taken elsewhere by
  // someone else — is no longer a card the bar is about.
  useEffect(() => {
    const present = new Set(tasks.map((task) => task.id))
    setSelected((current) =>
      current.every((id) => present.has(id)) ? current : current.filter((id) => present.has(id)),
    )
  }, [tasks])

  useEffect(() => {
    if (!selected.length) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !document.querySelector('[role="dialog"]')) setSelected([])
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [selected.length])

  function runBulk(operation: BulkOperation) {
    const picked = selected
      .map((id) => tasks.find((task) => task.id === id))
      .filter((task): task is Task => task !== undefined)
    setBulkError(null)
    bulk.mutate(
      { tasks: picked, operation },
      {
        onSuccess: (result) => {
          const said = summariseBulk(operation, result)
          announce(said)
          // Those the server refused stay picked, so they can be dealt with.
          setSelected(
            result.failed.length
              ? picked
                  .filter((task) => result.failed.some((f) => f.reference === task.reference))
                  .map((task) => task.id)
              : [],
          )
          if (result.failed.length) setBulkError(new Error(said))
        },
      },
    )
  }

  function toggleColumn(column: BoardColumn) {
    view.toggleColumn(column.id)
    announce(
      view.collapsedColumns.includes(column.id)
        ? `${column.name} expanded.`
        : `${column.name} collapsed.`,
    )
  }

  const columnProps = (column: BoardColumn): SharedColumnProps => ({
    column,
    isFirst: column.id === firstColumn?.id,
    collapsed: view.collapsedColumns.includes(column.id),
    collapsedOutcomes: view.collapsedOutcomes,
    forbidden: drag.forbiddenColumns.has(column.id),
    onToggleCollapse: () => toggleColumn(column),
    onToggleOutcome: view.toggleOutcome,
    onAddTask: mayWriteCards ? () => setDialog({ kind: 'newTask' }) : null,
    onEdit: () => setDialog({ kind: 'column', column }),
    onColdStorage: column.id === doneColumn?.id ? () => setDialog({ kind: 'coldStorage' }) : null,
    // Settled per column, out of the column's own answer and the board's: see
    // `hidesHold`. Passed in rather than read inside `Column` because the
    // search box and the status filter are the board's, and a column that
    // reached for them would be reaching past its own props for them.
    hidingHold: hidesHold(
      view.holdShown.includes(column.id),
      filters.status,
      parsed,
      filters.agent !== 'all',
    ),
    onToggleHold: () => view.toggleHold(column.id),
    more: moreOf(column),
  })

  /** What is left to read of a column, and the way to read it — null once it is all here. */
  function moreOf(column: BoardColumn): ColumnMore | null {
    const read = columnCards.find((cards) => cards.column_id === column.id)
    if (!read?.next) return null
    const loaded = tasks.filter((task) => task.column_id === column.id).length
    return {
      unread: Math.max(read.total - loaded, 0),
      loading: loadMore.isPending && loadMore.variables === column.id,
      onLoad: () => loadMore.mutate(column.id),
    }
  }

  const closeDialog = () => setDialog(null)
  /** What every task dialog the board opens is handed, whichever card it is for. */
  const taskDialogProps = {
    projectKey,
    columns: board.columns,
    templates,
    goals,
    announce,
    onDone: refresh,
    onClose: closeDialog,
  }

  return (
    <>
      {/* No standing paragraph of instructions. What it said, the board says
          better by being used: cards enter at the first column because that is
          the only one with a "+", and a card is dragged by dragging it. The
          keyboard's share of it is the part that is not self-evident, and that
          is spoken by SCREEN_READER_INSTRUCTIONS to the people it is for. */}
      <ErrorNotice error={moveTask.error} />
      <ErrorNotice error={bulkError ?? bulk.error} />

      <BoardToolbar
        board={board}
        members={members}
        goals={goals}
        meId={meId}
        tasks={boardTasks}
        boardName={boards.length > 1 ? current.name : null}
        filters={filters}
        onFiltersChange={setFilters}
        showCancelled={view.showCancelled}
        onShowCancelled={view.setShowCancelled}
        cancelledCount={cancelledCount}
        hidingCancelled={hidingCancelled}
        agentTally={agentTally}
        blockedCount={blockedCount}
        spotlight={spotlight}
        onSpotlight={setSpotlight}
        peopleTally={peopleTally}
        shaping={
          may('board')
            ? {
                templateCount: templates.length,
                onOpenTemplates: () => setDialog({ kind: 'templates' }),
                onAddColumn: () => setDialog({ kind: 'column', column: null }),
              }
            : null
        }
      />

      <NobodysCards
        people={filters.people}
        tasks={boardTasks}
        members={members}
        meId={meId}
        onEveryone={() => setFilters({ people: [] })}
      />

      <BoardAnnounce.Provider value={announce}>
        <CardActionsContext.Provider value={cardActions}>
          <DndContext
            sensors={drag.sensors}
            // Columns are the only drop targets and they never overlap, so
            // nearest centre is both the obvious answer and the one a keyboard
            // drag — which lands the card dead centre — can rely on.
            collisionDetection={closestCenter}
            accessibility={{
              announcements: drag.announcements,
              screenReaderInstructions: SCREEN_READER_INSTRUCTIONS,
            }}
            // The board scrolls sideways to reach a column that is off the
            // edge, and nothing else scrolls at all. Left to itself dnd-kit
            // picks the nearest scrollable ancestor, which is the card list you
            // are dragging out of: the column then scrolls its own cards away
            // under the pointer for as long as you hold one near its top or
            // bottom.
            autoScroll={{ canScroll: (element) => element === boardRef.current }}
            onDragStart={drag.onDragStart}
            onDragEnd={drag.onDragEnd}
            onDragCancel={drag.onDragCancel}
          >
            <BoardGrid
              boardRef={boardRef}
              columns={columns}
              byColumn={byColumn}
              columnProps={columnProps}
              dial={
                // Only once there is somewhere to switch to: a project with no
                // templates has General alone, and a dial of one is a control
                // about nothing.
                boards.length > 1 ? (
                  <BoardDial
                    boards={dialBoards}
                    selectedKey={current.key}
                    onSelect={pickTemplateBoard}
                  />
                ) : null
              }
            />

            {/* Outside the board, so the board's own overflow has nothing to
                say about where the card in the air is allowed to be drawn. */}
            <DragOverlay dropAnimation={null}>
              {drag.draggedTask ? <LiftedTaskCard task={drag.draggedTask} /> : null}
            </DragOverlay>
          </DndContext>
        </CardActionsContext.Provider>
      </BoardAnnounce.Provider>

      {mayWriteCards && selected.length ? (
        <BulkBar
          count={selected.length}
          columns={board.columns}
          busy={bulk.isPending}
          onRun={runBulk}
          onClear={() => setSelected([])}
        />
      ) : null}

      {drag.reopening ? (
        <ReopenDialog
          reopening={drag.reopening}
          onClose={drag.cancelReopening}
          onConfirm={drag.confirmReopening}
        />
      ) : null}

      {dialog?.kind === 'column' ? (
        <ColumnDialog
          projectKey={projectKey}
          column={dialog.column}
          canDelete={board.columns.length > board.min_columns}
          isLast={dialog.column !== null && dialog.column.id === doneColumn?.id}
          maxOutcomes={board.max_outcomes}
          announce={announce}
          onDone={refresh}
          onClose={closeDialog}
        />
      ) : null}

      {doneColumn && dialog?.kind === 'coldStorage' ? (
        <ColdStorageDialog
          projectKey={projectKey}
          column={doneColumn}
          // Every card in the column, not the ones the filters leave drawn:
          // storing takes the whole column, whatever the board is showing.
          cardCount={
            columnCards.find((cards) => cards.column_id === doneColumn.id)?.total ??
            tasks.filter((task) => task.column_id === doneColumn.id).length
          }
          mayStore={mayWriteCards && may('files')}
          mayRestore={mayWriteCards}
          announce={announce}
          onDone={refresh}
          onOpenTask={(taskId) => setDialog({ kind: 'task', taskId })}
          onClose={closeDialog}
        />
      ) : null}

      {dialog?.kind === 'templates' ? (
        <TemplateDialog
          projectKey={projectKey}
          columns={board.columns}
          announce={announce}
          onDone={refresh}
          onClose={closeDialog}
        />
      ) : null}

      {/* One dialog at a time, never stacked: a sub-task's card needs every
          field a card needs, and a form drawn on top of the form it came from
          is two Save buttons with no way to tell which one is which. */}
      {firstColumn && dialog?.kind === 'newTask' ? (
        <TaskDialog
          {...taskDialogProps}
          taskId={null}
          firstColumn={firstColumn}
          defaultTemplateId={current.template?.id ?? null}
        />
      ) : null}

      {firstColumn && dialog?.kind === 'newSubtask' ? (
        <TaskDialog
          {...taskDialogProps}
          taskId={null}
          parentRef={dialog.parentRef}
          firstColumn={firstColumn}
        />
      ) : null}

      {firstColumn && dialog?.kind === 'task' ? (
        <TaskDialog
          {...taskDialogProps}
          taskId={dialog.taskId}
          firstColumn={firstColumn}
          onOpenTask={(taskId) => setDialog({ kind: 'task', taskId })}
          onSplit={(parentRef) => setDialog({ kind: 'newSubtask', parentRef })}
        />
      ) : null}
    </>
  )
}
