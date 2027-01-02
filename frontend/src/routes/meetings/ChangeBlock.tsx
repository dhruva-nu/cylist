/** One change a meeting made: what it wrote, to which card, and the way to take it back. */

import { useMutation } from '@tanstack/react-query'
import { api, errorMessage, type MeetingChange } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { refreshesItself } from '../../api/queries'
import { announce } from '../../components/announcements'
import { ErrorNotice } from '../../components/ui'
import { mayWrite, useMeetingPage, useRefreshMeeting } from './meetingPageContext'
import styles from './Meetings.module.css'
import { clock, nameOf, rowOf, type ChangeRow } from './meetingText'

export const changeId = (id: string) => `meeting-change-${id}`

/** Beside the line it was heard in, so it says which card it is about. */
export function ChangeBlock({ change }: { change: MeetingChange }) {
  const { openCard } = useMeetingPage()
  const undo = useUndo(change)
  const { task_id: taskId, task_reference: reference, task_title: title } = change
  const name = (
    <>
      {reference ? <span className={styles.ref}>{reference}</span> : null}
      <span className={styles.blockTitle}>{title}</span>
    </>
  )

  return (
    <div
      id={changeId(change.id)}
      className={styles.block}
      tabIndex={-1}
      data-status={change.status}
    >
      <div className={styles.blockHead}>
        {change.is_new_card ? <span className={styles.newCard}>New card</span> : null}
        {reference && taskId ? (
          <button
            type="button"
            className={styles.blockCard}
            title={title}
            onClick={() => openCard(reference)}
          >
            {name}
          </button>
        ) : (
          <span className={styles.blockCard} title={title}>
            {name}
          </span>
        )}
        <UndoButton change={change} undo={undo} />
      </div>
      <ChangeBody change={change} rows={change.parts.map(rowOf)} error={undo.error} />
    </div>
  )
}

/** Under its card's name in the recap, so it says when it was heard instead. */
export function RecapChange({
  change,
  onHeardAt,
}: {
  change: MeetingChange
  /** Go to the line. Null when the lines have been deleted. */
  onHeardAt: ((lineId: string) => void) | null
}) {
  const undo = useUndo(change)
  const { line_id: lineId } = change
  const heard = `Heard at ${clock(change.heard_ms)}`
  const rows = change.parts.map(rowOf)
  // The card's own heading has its name, so what is left to say is what it was given.
  const shown = change.is_new_card
    ? [{ label: 'New card', from: null, to: rows.map((row) => row.to).join(', ') }]
    : rows

  return (
    <div
      id={changeId(change.id)}
      className={styles.recapChange}
      tabIndex={-1}
      data-status={change.status}
    >
      <div className={styles.recapBody}>
        <ChangeBody change={change} rows={shown} error={undo.error} />
        <div className={styles.source}>
          {lineId && onHeardAt ? (
            <button type="button" onClick={() => onHeardAt(lineId)}>
              {heard}
            </button>
          ) : (
            heard
          )}
        </div>
      </div>
      <UndoButton change={change} undo={undo} />
    </div>
  )
}

function ChangeBody({
  change,
  rows,
  error,
}: {
  change: MeetingChange
  rows: ChangeRow[]
  /** Why it could not be undone or put back. Under what was refused, where there is room for it. */
  error: unknown
}) {
  const { status, reason, undone_with: undoneWith } = change
  return (
    <>
      {status === 'undone' ? (
        <p className={undoneWith ? styles.why : 'visually-hidden'}>
          {undoneWith ? 'Undone with the new card.' : 'Undone.'}
        </p>
      ) : null}
      <ChangeRows rows={rows} />
      {status === 'not_changed' ? (
        <p className={styles.refused}>
          <b>Not changed.</b> {reason}
        </p>
      ) : null}
      <ErrorNotice error={error} />
    </>
  )
}

/** What was written, or would be, a row to each field. */
export function ChangeRows({ rows }: { rows: ChangeRow[] }) {
  return (
    <dl className={styles.rows}>
      {rows.map((row, index) => (
        // Two comments on one card are two rows alike in every way but their place.
        <div key={index}>
          <dt>{row.label}</dt>
          <dd>
            {row.from === null ? null : (
              <>
                {row.from}
                <span aria-hidden="true"> → </span>
                <span className="visually-hidden"> to </span>
              </>
            )}
            {row.to}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** Take a change back, or make it again. Each is an ordinary write by whoever presses. */
function useUndo(change: MeetingChange) {
  const refresh = useRefreshMeeting()
  const undone = change.status === 'undone'
  return useMutation({
    meta: { ...handlesOwnErrors, ...refreshesItself },
    mutationFn: () =>
      undone ? api.putBackMeetingChange(change.id) : api.undoMeetingChange(change.id),
    onSuccess: () => announce(undone ? 'Put back.' : 'Undone.'),
    onError: (error) => announce(errorMessage(error)),
    // After a refusal too: it is refused because something here is out of date.
    onSettled: refresh,
  })
}

function UndoButton({ change, undo }: { change: MeetingChange; undo: ReturnType<typeof useUndo> }) {
  const { may } = useMeetingPage()
  // One undone along with its new card comes back along with it.
  if (change.status === 'not_changed' || change.undone_with !== null) return null
  if (change.is_new_card ? !may('tasks') : !mayWrite(may, change.parts)) return null

  const undone = change.status === 'undone'
  const label = undone ? 'Put back' : 'Undo'
  return (
    <button
      type="button"
      className={styles.quiet}
      aria-label={`${label}: ${nameOf(change)}`}
      // Held and not disabled: a disabled button drops the focus it has.
      aria-disabled={undo.isPending}
      onClick={() => {
        if (!undo.isPending) undo.mutate()
      }}
    >
      {undo.isPending ? (undone ? 'Putting back…' : 'Undoing…') : label}
    </button>
  )
}
