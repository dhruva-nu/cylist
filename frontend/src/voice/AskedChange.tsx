/**
 * A change the voice is asking about: what it is, and the two buttons.
 *
 * Shown inside the card's own dialog, by `TaskDetailView`, so the question is
 * read next to what it would change. A new card has no dialog yet, and gets
 * one here.
 */

import { useContext, useEffect, useRef } from 'react'
import { Modal, ModalBody } from '../components/Modal'
import { useDialogPlace } from '../components/modalStack'
import { Button, ErrorNotice } from '../components/ui'
import { VoiceContext } from './context'
import { NEW_CARD, needsShowing, type AskedChange as Change } from './controller'
import { SAVING_LABELS, askingLine } from './copy'
import styles from './AskedChange.module.css'

/** The footer of a dialog while a change is waiting: the question, Cancel, and the yes. */
export function AskingFooter({
  change,
  onConfirm,
  onCancel,
}: {
  change: Change
  onConfirm: () => void
  onCancel: () => void
}) {
  const saving = change.status === 'saving'
  return (
    <div className={styles.footer}>
      <p className={styles.question}>{askingLine(change)}</p>
      <Button disabled={saving} onClick={onCancel}>
        Cancel
      </Button>
      <Button variant="go" disabled={saving} onClick={onConfirm}>
        {saving ? SAVING_LABELS[change.kind] : change.confirmLabel}
      </Button>
    </div>
  )
}

/** The top of the dialog's body: what would be written, field by field, and why it was not. */
export function AskedFields({ change }: { change: Change }) {
  // The question can arrive while the card is scrolled to its comments, and a
  // yes is worth nothing from somebody who has not been shown what it is to.
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    top.current?.scrollIntoView({ block: 'nearest' })
  }, [change.id, change.error])

  return (
    <div ref={top} className={styles.asked}>
      <ErrorNotice error={change.error} />
      {change.fields.length > 0 && change.status !== 'refused' ? (
        <dl className={styles.fields}>
          {change.fields.map((field) => (
            <div key={field.label}>
              <dt>{field.label}</dt>
              <dd>
                {field.from ? (
                  <>
                    {field.from}
                    <span aria-hidden="true"> → </span>
                    <span className="visually-hidden"> to </span>
                  </>
                ) : null}
                {field.to}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  )
}

/** A card that is not written yet, shown as it would be. */
export function NewCardDialog({
  change,
  onConfirm,
  onCancel,
}: {
  change: Change
  onConfirm: () => void
  onCancel: () => void
}) {
  return (
    <Modal
      title="New card"
      onClose={onCancel}
      footer={
        change.status === 'refused' ? (
          <Button onClick={onCancel}>Close</Button>
        ) : (
          <AskingFooter change={change} onConfirm={onConfirm} onCancel={onCancel} />
        )
      }
    >
      <ModalBody>
        <ShowsAsked about={NEW_CARD} change={change} />
        <KeepsFocus on={change.status} />
        <AskedFields change={change} />
      </ModalBody>
    </Modal>
  )
}

/**
 * Say, from inside a dialog, that it shows changes to `about`.
 *
 * True only while it is in front. A dialog with another over it is inert, and
 * a question asked there is asked of nobody.
 */
export function ShowsAsked({ about, change }: { about: string; change: Change | null }) {
  const controller = useContext(VoiceContext)
  const place = useDialogPlace()
  useEffect(() => {
    if (place === 'front') return controller?.host(about)
  }, [controller, about, place])

  const asking = needsShowing(change) === about ? change?.id : undefined
  useEffect(() => {
    if (place === 'behind' && asking !== undefined) controller?.covered(about)
  }, [controller, about, place, asking])
  return null
}

/**
 * Hand focus to the dialog when the button that had it is gone.
 *
 * The footer's buttons come and go with the question, and a press of either
 * takes itself away. Left on the page's body, focus is outside the dialog and
 * the next key does nothing. `on` is whatever the buttons change with.
 */
export function KeepsFocus({ on }: { on: string }) {
  const mark = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (document.activeElement !== null && document.activeElement !== document.body) return
    mark.current?.closest<HTMLElement>('[role="dialog"]')?.focus()
  }, [on])
  return <span ref={mark} hidden />
}
