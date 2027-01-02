/**
 * A dialog that behaves like one: Escape closes it, a click on the backdrop
 * closes it, focus moves into it on open, cycles inside it while it is there,
 * and returns to whatever opened it on close; the page behind it does not
 * scroll.
 *
 * Dialogs nest. A card opened from the day report is one over the other, and
 * only the innermost of them answers the keyboard — see `stack` below.
 *
 * It is drawn in the overlay beside the app rather than inside it, so that the
 * app can be made `inert` while any dialog is open — see `modalInert`.
 */

import { useEffect, useId, useRef, type ReactNode } from 'react'
import { SCRIM_ATTRIBUTE, syncInert } from './modalInert'
import { Overlay } from './Overlay'
import { Button } from './ui'
import styles from './Modal.module.css'

/**
 * Every dialog currently open, innermost last.
 *
 * Each one listens on the document rather than on its own panel, because a
 * focus trap has to see the Tab that would take focus out of it — and a
 * listener on the document is a listener every other open dialog also has.
 * Left alone, Escape closed the whole stack at once, and the outer trap kept
 * hauling Tab back out of the inner dialog it knows nothing about. So a
 * dialog acts on a key only while it is the last one on this list.
 *
 * Membership is kept by an effect with no dependencies, so a dialog holds its
 * place across its parent's re-renders rather than being popped and pushed
 * back on top of whatever it had opened.
 */
const stack: symbol[] = []

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

/** The tabbable elements inside the panel, in the order Tab visits them. */
function tabbableIn(panel: HTMLElement): HTMLElement[] {
  return [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    // Anything laid out; a hidden control is one Tab would skip anyway.
    (element) => element.getClientRects().length > 0,
  )
}

export function Modal({
  title,
  heading,
  onClose,
  children,
  footer,
  headerActions,
  wide = false,
  widest = false,
}: {
  title: string
  /** Drawn in the title's place, for a dialog named in its own header. */
  heading?: ReactNode
  onClose: () => void
  children: ReactNode
  /** Null where the header has all there is to press. */
  footer: ReactNode
  /** Controls that belong beside the title rather than in the footer. */
  headerActions?: ReactNode
  /**
   * Give the panel the wider measure. For a dialog that is a screen rather
   * than a short form — one with a grid of fields, a list and a conversation
   * in it — where the default width leaves every row cramped. Opt-in, so the
   * dozen dialogs that ask two questions stay the size of two questions.
   */
  wide?: boolean
  /**
   * Wider again, for a dialog that is two panes side by side — Today's open
   * cards beside the plan made from them. Still stops short of the window's
   * edges, for the same reason `wide` does.
   */
  widest?: boolean
}) {
  const panel = useRef<HTMLDivElement>(null)
  const opener = useRef<Element | null>(null)
  const stackToken = useRef(Symbol('dialog'))
  const titleId = useId()

  /**
   * Opening and closing: the stack, the page's scroll, and where focus goes.
   *
   * Deliberately not keyed on `onClose`. Callers pass an arrow, so that key
   * changes on every render of whatever holds the dialog — and this effect
   * running again would take focus back to the first field mid-edit and
   * shuffle the dialog to the top of a stack it is not at the top of. The
   * listener below is the part that needs the current `onClose`, and it is
   * its own effect for exactly that reason.
   */
  useEffect(() => {
    const token = stackToken.current
    stack.push(token)

    opener.current = document.activeElement
    const { overflow } = document.body.style
    document.body.style.overflow = 'hidden'

    const dialog = panel.current
    // The panel itself as a last resort: a dialog with nothing to focus would
    // otherwise leave focus on the page behind it, where Tab has nothing to
    // come back to.
    if (dialog) (tabbableIn(dialog)[0] ?? dialog).focus()
    // After focus has moved in: an element that is inert cannot hold it, so
    // making the page inert first would drop focus on the body.
    syncInert()

    return () => {
      const position = stack.lastIndexOf(token)
      if (position !== -1) stack.splice(position, 1)
      // An outer dialog set this to `hidden` before this one did, so what is
      // put back here is `hidden` too, and the page stays still until the last
      // dialog goes.
      document.body.style.overflow = overflow
      // Before focus goes back: the opener is on the page this just woke up.
      syncInert()
      if (opener.current instanceof HTMLElement) opener.current.focus()
    }
  }, [])

  useEffect(() => {
    const token = stackToken.current
    const dialog = panel.current

    function onKeyDown(event: KeyboardEvent) {
      // Only the innermost dialog answers. Anything further out is behind this
      // one and behind its scrim, and a key it acted on would be a key the
      // reader aimed at something else.
      if (stack.at(-1) !== token) return

      if (event.key === 'Escape') {
        onClose()
        return
      }
      if (event.key !== 'Tab' || dialog === null) return

      // Tab is trapped rather than merely discouraged. `aria-modal` hides the
      // rest of the page from assistive technology but does nothing for the
      // keyboard, so without this Tab walks out into a page the user cannot
      // see and cannot get back from.
      const stops = tabbableIn(dialog)
      const first = stops.at(0)
      const last = stops.at(-1)
      if (first === undefined || last === undefined) {
        event.preventDefault()
        dialog.focus()
        return
      }

      const active = document.activeElement
      if (event.shiftKey && (active === first || !dialog.contains(active))) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && (active === last || !dialog.contains(active))) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return (
    <Overlay>
      <div
        className={styles.scrim}
        {...{ [SCRIM_ATTRIBUTE]: '' }}
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) onClose()
        }}
      >
        <div
          ref={panel}
          className={[styles.modal, wide && styles.wide, widest && styles.widest]
            .filter(Boolean)
            .join(' ')}
          role="dialog"
          aria-modal="true"
          {...(heading ? { 'aria-label': title } : { 'aria-labelledby': titleId })}
          tabIndex={-1}
        >
          <div className={styles.header}>
            {heading ?? <h2 id={titleId}>{title}</h2>}
            <div className={styles.headerActions}>
              {headerActions}
              <Button variant="ghost" small onClick={onClose} aria-label="Close">
                ✕
              </Button>
            </div>
          </div>
          {children}
          {footer === null ? null : <div className={styles.footer}>{footer}</div>}
        </div>
      </div>
    </Overlay>
  )
}

/**
 * The footer most dialogs end in: Cancel, then the one button that does what
 * the dialog is for.
 *
 * The button is held down while its request is under way and says so, which is
 * what stops a second click sending the same thing twice. `note` is anything
 * worth saying beside the buttons — why the button is not ready yet, say.
 */
export function DialogActions({
  submitLabel,
  pendingLabel,
  pending,
  disabled = false,
  danger = false,
  note,
  onSubmit,
  onCancel,
}: {
  submitLabel: string
  /** What the button says while its request is out — "Saving…". */
  pendingLabel: string
  pending: boolean
  /** Not ready to submit, for a reason other than being under way. */
  disabled?: boolean
  /** A destructive action, drawn in the danger colour rather than as the go button. */
  danger?: boolean
  note?: ReactNode
  onSubmit: () => void
  onCancel: () => void
}) {
  return (
    <>
      {note}
      <Button onClick={onCancel}>Cancel</Button>
      <Button
        variant={danger ? 'plain' : 'go'}
        danger={danger}
        disabled={pending || disabled}
        onClick={onSubmit}
      >
        {pending ? pendingLabel : submitLabel}
      </Button>
    </>
  )
}

export function ModalBody({ children }: { children: ReactNode }) {
  return <div className={styles.body}>{children}</div>
}

export function Field({
  label,
  required = false,
  hint,
  children,
}: {
  label: string
  required?: boolean
  hint?: string
  children: ReactNode
}) {
  return (
    <div className={styles.field}>
      <label>
        {label}
        {required ? <span className={styles.required}> *</span> : null}
      </label>
      {children}
      {hint ? <span className={styles.hint}>{hint}</span> : null}
    </div>
  )
}

export function FieldPair({ children }: { children: ReactNode }) {
  return <div className={styles.pair}>{children}</div>
}
