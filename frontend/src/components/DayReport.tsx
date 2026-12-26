/**
 * What you did on a project today, and any other day.
 *
 * Every line here is written by the server — see
 * `app/services/activity.describe` — so this side only decides what a day
 * looks like: the cards you touched, in the order you touched them, what
 * happened to each, and what happened away from the board. The wording is
 * deliberately not reconstructed from verbs here, for the same reason a card's
 * history does not: two clients wording the same event differently is how a
 * record stops being one.
 *
 * The day is cut in this browser's own zone, which is sent with the request.
 * Left to itself the server cuts in UTC, and an evening's work in Kolkata
 * would show up in tomorrow's report.
 *
 * It is a button in the sidebar and a dialog over the page — the shape it had
 * before it became a section that folded open, and the right one. A report is
 * a thing you ask for: you want a whole day at the width a day of work is
 * written at, you read it, you copy it, and you put it away. A panel a third
 * of that width had it competing with the page for room it did not need most
 * of the time, and a fold is a poor way to ask for anything — there is no
 * moment at which you have *requested* a report, only a section that happens
 * to be open.
 *
 * What the sidebar keeps is where you ask from. The old button hung off the
 * project hub alone, so reading yesterday from the board meant leaving the
 * board to do it; here it is beside every screen, and the report opens over
 * whichever one you are on.
 *
 * Every card the report names opens. A report that only tells you what
 * happened leaves you to go and find the card it happened to, which means a
 * search box and the reference typed out by hand — for the sake of a card the
 * report is already holding the reference of. So the head of a card's day is
 * a button, and it opens the same dialog the board opens, over the report.
 * What does not open is a card that is gone: a day can hold the last things
 * that ever happened to something since deleted, and those lines stay as text.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useMatchRoute } from '@tanstack/react-router'
import { useState } from 'react'
import {
  api,
  type CardTodos,
  type DayReport,
  type DayTodo,
  type TaskDay,
  type TaskHistoryEntry,
} from '../api/client'
import { queryKeys, usePeople } from '../api/queries'
import { dayShort, localToday, localZone, shiftDay, weekdayShort } from './dates'
import { Modal, ModalBody } from './Modal'
import { OpenCard } from './OpenCard'
import { SidebarAction } from './SidebarSection'
import { useProjectFiles } from './projectFiles'
import { Button, EmptyState, ErrorNotice, Tagged } from './ui'
import { voiceTarget } from '../voice/targets'
import styles from './DayReport.module.css'

/**
 * The button in the sidebar, and everything it opens.
 *
 * Both dialogs are held here rather than one inside the other. Rendered as
 * siblings, a card comes out on top of the report simply by being second, and
 * closing it leaves the report exactly as it was — which is the point of
 * opening a card *from* a report rather than instead of one.
 */
export function DayReportPanel() {
  const matchRoute = useMatchRoute()
  const match = matchRoute({ to: '/p/$projectKey', fuzzy: true })
  const projectKey = match ? match.projectKey : null

  const [showingReport, setShowingReport] = useState(false)
  /** The card being read over the report, by reference — which is what the
   * report holds and what `/tasks/{ref}` takes, so there is nothing to look up
   * before opening one. */
  const [openCardRef, setOpenCardRef] = useState<string | null>(null)

  return (
    /* No count on this one. Today's is worth carrying because it changes on
       its own and you want to be told; a report is as long as the day was,
       and a number saying so is a number nobody acts on. */
    <SidebarAction
      name="Day report"
      disabled={projectKey === null}
      title={projectKey === null ? 'Open a project to read a day of it' : undefined}
      onOpen={() => setShowingReport(true)}
    >
      {showingReport && projectKey !== null ? (
        <ReportDialog
          projectKey={projectKey}
          onOpenCard={setOpenCardRef}
          onClose={() => setShowingReport(false)}
        />
      ) : null}

      {openCardRef !== null && projectKey !== null ? (
        <OpenCard
          projectKey={projectKey}
          reference={openCardRef}
          onOpen={setOpenCardRef}
          onClose={() => setOpenCardRef(null)}
        />
      ) : null}
    </SidebarAction>
  )
}

export function ReportDialog({
  projectKey,
  initialDay,
  onOpenCard,
  onClose,
}: {
  projectKey: string
  /** The day it opens on, as 2026-12-25. Today, unless told. */
  initialDay?: string | null
  onOpenCard: (reference: string) => void
  onClose: () => void
}) {
  const [day, setDay] = useState(() => initialDay ?? localToday())
  const [copied, setCopied] = useState(false)
  const zone = localZone()
  const today = localToday()

  const report = useQuery({
    queryKey: queryKeys.dayReport(projectKey, day, zone),
    queryFn: ({ signal }) => api.getDayReport(projectKey, day, zone, signal),
    // The day on screen stays while the next one loads. A report that empties
    // itself between clicks makes stepping through a week unreadable.
    placeholderData: keepPreviousData,
  })

  function showDay(to: string) {
    setDay(to)
    setCopied(false)
  }

  async function copy(markdown: string) {
    try {
      await navigator.clipboard.writeText(markdown)
      setCopied(true)
    } catch {
      // Denied clipboard permission, or an insecure origin. Saying so beats a
      // button that looks as though it worked.
      setCopied(false)
      window.prompt('Copy the report from here:', markdown)
    }
  }

  const loadedReport = report.data

  return (
    <Modal
      title="Day report"
      onClose={onClose}
      footer={
        <>
          <span className={styles.zone}>
            Midnight to midnight, {loadedReport?.timezone ?? zone}
          </span>
          <Button
            variant="go"
            disabled={
              !loadedReport || (loadedReport.entry_count === 0 && loadedReport.todos.length === 0)
            }
            onClick={() => loadedReport && void copy(loadedReport.markdown)}
          >
            {copied ? 'Copied' : 'Copy as Markdown'}
          </Button>
          <Button onClick={onClose}>Close</Button>
        </>
      }
    >
      <ModalBody>
        <div className={styles.picker}>
          <Button
            small
            variant="ghost"
            aria-label="The day before"
            onClick={() => showDay(shiftDay(day, -1))}
          >
            ‹
          </Button>
          <label className={styles.dayField}>
            <span className="visually-hidden">Which day to report on</span>
            <input
              type="date"
              value={day}
              max={today}
              onChange={(event) => showDay(event.currentTarget.value || today)}
            />
          </label>
          <Button
            small
            variant="ghost"
            aria-label="The day after"
            // Tomorrow cannot hold anything yet, so there is nothing to go to.
            disabled={day >= today}
            onClick={() => showDay(shiftDay(day, 1))}
          >
            ›
          </Button>
          <Button small variant="ghost" disabled={day === today} onClick={() => showDay(today)}>
            Today
          </Button>
        </div>

        <ErrorNotice error={report.error} />
        {loadedReport === undefined && report.isFetching ? (
          <EmptyState>Reading the day…</EmptyState>
        ) : null}
        {loadedReport ? <ReportContents report={loadedReport} onOpen={onOpenCard} /> : null}
      </ModalBody>
    </Modal>
  )
}

/**
 * Whether there is still a card behind a line of the report.
 *
 * A card names the column it is in and a sub-task names its parent; something
 * with neither has been deleted, and the report is holding the last things
 * that ever happened to it. That one is text — a button that opened a 404 is
 * worse than no button.
 */
function stillThere(card: TaskDay): boolean {
  return card.column !== null || card.parent !== null
}

function ReportContents({
  report,
  onOpen,
}: {
  report: DayReport
  onOpen: (reference: string) => void
}) {
  return (
    <div className={styles.report}>
      <p className={styles.headline}>{report.headline}</p>

      {report.todos.some((card) => card.todos.length) ? (
        <ReportTodos report={report} onOpen={onOpen} />
      ) : null}

      {report.finished.length ? (
        <section>
          <h3 className={styles.section}>Finished</h3>
          <ul className={styles.finished}>
            {report.tasks
              .filter((card) => card.finished)
              .map((card) => (
                <li key={card.reference} {...voiceTarget(`card:${card.reference}`)}>
                  {stillThere(card) ? (
                    <button
                      type="button"
                      className={styles.open}
                      title={`Open ${card.reference}`}
                      onClick={() => onOpen(card.reference)}
                    >
                      <b>{card.reference}</b> {card.title}
                    </button>
                  ) : (
                    <>
                      <b>{card.reference}</b> {card.title}
                    </>
                  )}
                </li>
              ))}
          </ul>
        </section>
      ) : null}

      {report.tasks.length ? (
        <section>
          <h3 className={styles.section}>Cards</h3>
          {report.tasks.map((card) => (
            <ReportCard key={card.reference} card={card} onOpen={onOpen} />
          ))}
        </section>
      ) : null}

      {report.elsewhere.length ? (
        <section>
          <h3 className={styles.section}>Elsewhere on the project</h3>
          <div className={styles.entries}>
            {report.elsewhere.map((entry) => (
              <ReportEntry key={entry.id} entry={entry} />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  )
}

/**
 * Your plan for the day, from Today: each card you picked up and what became
 * of every to-do under it.
 *
 * Before the cards on purpose — it is what the day was meant to hold, and the
 * section after it is what the day did hold. Only yours: the server sends
 * nobody else's.
 */
function ReportTodos({
  report,
  onOpen,
}: {
  report: DayReport
  onOpen: (reference: string) => void
}) {
  const people = usePeople().data ?? []
  const files = useProjectFiles(report.project_key)

  return (
    <section>
      <h3 className={styles.section}>To-dos</h3>
      {report.todos
        .filter((card) => card.todos.length)
        .map((card: CardTodos) => {
          const reference = card.reference
          return (
            <div key={reference ?? 'no-card'} className={styles.card}>
              {reference === null ? (
                <div className={styles.cardHead}>
                  <span className={styles.title}>{card.title}</span>
                </div>
              ) : card.column !== null ? (
                <button
                  type="button"
                  className={`${styles.cardHead} ${styles.cardOpen}`}
                  title={`Open ${card.reference}`}
                  onClick={() => onOpen(reference)}
                >
                  <span className={styles.reference}>{card.reference}</span>
                  <span className={styles.title}>{card.title}</span>
                  <span className={styles.where}>{card.column}</span>
                </button>
              ) : (
                <div className={styles.cardHead}>
                  <span className={styles.reference}>{card.reference}</span>
                  <span className={styles.title}>{card.title}</span>
                  <span className={styles.where}>Cold storage</span>
                </div>
              )}
              <ul className={styles.todos}>
                {card.todos.map((todo, index) => (
                  <li key={index} className={styles.todo}>
                    <TodoMark todo={todo} />
                    <span className={todo.state === 'done' ? styles.todoDone : styles.todoText}>
                      <Tagged text={todo.text} members={people} files={files} />
                    </span>
                    <span className={styles.todoFate}>{todoFate(todo)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )
        })}
    </section>
  )
}

/** A tick, an arrow, or an empty ring: done, moved on, or not. */
function TodoMark({ todo }: { todo: DayTodo }) {
  const label = {
    done: 'Done',
    moved: 'Moved',
    not_done: 'Not done',
    open: 'Still open',
  }[todo.state]
  const glyph = { done: '✓', moved: '→', not_done: '○', open: '○' }[todo.state]
  return (
    <span className={`${styles.todoMark} ${styles[`mark_${todo.state}`] ?? ''}`} title={label}>
      <span aria-hidden="true">{glyph}</span>
      <span className="visually-hidden">{label}: </span>
    </span>
  )
}

/** What became of it, beside the words — and where it came from, if moved in. */
function todoFate(todo: DayTodo): string {
  const parts: string[] = []
  if (todo.state === 'moved' && todo.moved_to) parts.push(`moved to ${dayShort(todo.moved_to)}`)
  if (todo.state === 'not_done') parts.push('not done')
  if (todo.carried_from) parts.push(`from ${weekdayShort(todo.carried_from)}`)
  if (todo.moved_reason) parts.push(`“${todo.moved_reason}”`)
  return parts.join(' · ')
}

/** One card's part of the day: its head, and what happened to it. */
function ReportCard({ card, onOpen }: { card: TaskDay; onOpen: (reference: string) => void }) {
  const head = (
    <>
      <span className={styles.reference}>{card.reference}</span>
      <span className={styles.title}>{card.title}</span>
      <span className={card.finished ? styles.done : styles.where}>{whereItStands(card)}</span>
    </>
  )

  return (
    <div
      className={styles.card}
      {...voiceTarget(`report:${card.reference}`, `card:${card.reference}`)}
    >
      {/* The head opens the card and the lines beneath it stay text. The head
          is what names the card — reference, title and where it is — so it is
          the part of the block that is *about* the card rather than about a
          thing that happened to it, and it is one target rather than a row of
          them. */}
      {stillThere(card) ? (
        <button
          type="button"
          className={`${styles.cardHead} ${styles.cardOpen}`}
          title={`Open ${card.reference}`}
          onClick={() => onOpen(card.reference)}
        >
          {head}
        </button>
      ) : (
        <div className={styles.cardHead}>{head}</div>
      )}
      <div className={styles.entries}>
        {card.entries.map((entry) => (
          <ReportEntry key={entry.id} entry={entry} />
        ))}
      </div>
    </div>
  )
}

/**
 * Where a piece of work stands: a card names its column, a sub-task names the
 * card it belongs to, and something with neither has been deleted. Read
 * straight off the column, an absent one would make every sub-task in the
 * report look deleted.
 */
function whereItStands(card: TaskDay): string {
  const withoutColumn = card.parent ? `of ${card.parent}` : 'deleted'
  return card.column ?? withoutColumn
}

/** One thing that happened: when, what, and who if it was not a person. */
function ReportEntry({ entry }: { entry: TaskHistoryEntry }) {
  const time = new Date(entry.occurred_at).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  })

  return (
    <p className={styles.entry} {...voiceTarget(`report-entry:${entry.id}`)}>
      <time className={styles.at} dateTime={entry.occurred_at}>
        {time}
      </time>
      <span className={styles.what}>{entry.summary}</span>
      {/* Agents act through the same API as the browser, so this is the only
          thing on the line that says the day's work was not all yours. */}
      {entry.channel === 'api' ? <span className={styles.agent}>{entry.actor_label}</span> : null}
    </p>
  )
}
