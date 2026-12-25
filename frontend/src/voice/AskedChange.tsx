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
import { VoiceContext, VoiceDialogKey } from './context'
import { NEW_CARD, type AskedChange as Change } from './controller'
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
        <TellsVoice about={NEW_CARD} />
        <KeepsFocus on={change.status} />
        <AskedFields change={change} />
      </ModalBody>
    </Modal>
  )
}

/** What can be typed in. A date or a tick is a choice, and is saved as it is made. */
const TEXT_BOXES = 'textarea, input[type="text"], input:not([type])'

/**
 * Tell the voice, from inside a dialog, which card it is about, whether it is
 * in front, and whether something typed in it would be lost with it.
 *
 * Only what is in front is any use to ask in: a dialog with another over it is
 * inert. A `form` cannot ask at all, and always has something to lose. For the
 * rest the boxes are looked at when it matters, so that the half dozen places
 * on a card that take text need not each report what is typed in them.
 */
export function TellsVoice({ about, form = false }: { about: string; form?: boolean }) {
  const controller = useContext(VoiceContext)
  const key = useContext(VoiceDialogKey)
  const place = useDialogPlace()
  const mark = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    if (place === null) return
    const holdsText = () => {
      const boxes = mark.current
        ?.closest('[role="dialog"]')
        ?.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(TEXT_BOXES)
      return form || [...(boxes ?? [])].some((box) => box.value.trim() !== '')
    }
    return controller?.dialogDrawn(key, {
      about,
      asks: !form,
      inFront: place === 'front',
      holdsText,
    })
  }, [controller, key, place, about, form])
  return <span ref={mark} hidden />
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
