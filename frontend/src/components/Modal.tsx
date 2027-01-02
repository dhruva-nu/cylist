/**
 * A dialog that behaves like one: Escape closes it, a click on the backdrop
 * closes it, focus moves into it on open, cycles inside it while it is there,
 * and returns to whatever opened it on close; the page behind it does not
 * scroll.
 *
 * Dialogs nest. A card opened from the day report is one over the other, and
 * only the innermost of them answers the keyboard. Each one listens on the
 * document rather than on its own panel, because a focus trap has to see the
 * Tab that would take focus out of it — and a listener on the document is a
 * listener every other open dialog also has. Left alone, Escape closed the
 * whole stack at once, and the outer trap kept hauling Tab back out of the
 * inner dialog it knows nothing about. So a dialog acts on a key only while it
 * is the last one on the stack: see `modalStack`.
 *
 * The voice controls, where they are drawn, are one more stop on that cycle:
 * see `modalCompanion`.
 *
 * It is drawn in the overlay beside the app rather than inside it, so that the
 * app can be made `inert` while any dialog is open — see `modalInert`.
 */

import { useContext, useEffect, useId, useRef, type ReactNode } from 'react'
import { modalCompanion, useModalCompanion } from './modalCompanion'
import { SCRIM_ATTRIBUTE, syncInert } from './modalInert'
import { DialogContext, RaisedContext, enterStack, innermostDialog, raise } from './modalStack'
import { Overlay } from './Overlay'
import { voiceTarget } from '../voice/targets'
import { Button } from './ui'
import styles from './Modal.module.css'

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

/**
 * Where Tab goes when it would leave `active`'s part of the cycle, or null
 * while it is still inside it and the browser can move it along.
 *
 * `parts` are the dialog and whatever stays usable beside it. They are not
 * neighbours in the document, so each edge between them is crossed by hand.
 */
function nextAcross(
  parts: readonly HTMLElement[],
  active: Element | null,
  back: boolean,
): HTMLElement | null {
  const cycle = parts
    .map((part) => ({ part, stops: tabbableIn(part) }))
    .filter(({ stops }) => stops.length > 0)
  const at = cycle.findIndex(({ part }) => part.contains(active))
  const here = cycle[at]
  if (here === undefined) return (back ? cycle.at(-1)?.stops.at(-1) : cycle[0]?.stops[0]) ?? null

  const edge = back ? here.stops[0] : here.stops.at(-1)
  // A panel holding focus itself sits before its own first control.
  if (active !== edge && !(back && active === here.part)) return null
  return back
    ? (cycle.at(at - 1)?.stops.at(-1) ?? null)
    : (cycle[(at + 1) % cycle.length]?.stops[0] ?? null)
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
  target,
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
  /** What the voice calls what this is a dialog of, where it may point at it. */
  target?: string | undefined
}) {
  const panel = useRef<HTMLDivElement>(null)
  const opener = useRef<Element | null>(null)
  const stackToken = useRef(Symbol('dialog'))
  const titleId = useId()
  const raised = useContext(RaisedContext)
  const raisedBefore = useRef(raised)
  const accompanied = useModalCompanion() !== null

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
    // Held for as long as the dialog is up, so it keeps its place across its
    // parent's re-renders rather than being popped and pushed back on top of
    // whatever it had opened.
    const leaveStack = enterStack(stackToken.current)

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
      leaveStack()
      // An outer dialog set this to `hidden` before this one did, so what is
      // put back here is `hidden` too, and the page stays still until the last
      // dialog goes.
      document.body.style.overflow = overflow
      // Before focus goes back: the opener is on the page this just woke up.
      syncInert()
      // Unless somebody is on the controls beside it, which are still there.
      if (modalCompanion()?.contains(document.activeElement)) return
      if (opener.current instanceof HTMLElement) opener.current.focus()
    }
  }, [])

  /** Back in front: last in the overlay as well as on the stack. */
  useEffect(() => {
    const dialog = panel.current
    const scrim = dialog?.parentElement
    if (raised === raisedBefore.current || !dialog || !scrim) return
    raisedBefore.current = raised
    scrim.parentElement?.append(scrim)
    raise(stackToken.current)
    syncInert()
    ;(tabbableIn(dialog)[0] ?? dialog).focus()
  }, [raised])

  useEffect(() => {
    const token = stackToken.current
    const dialog = panel.current

    function onKeyDown(event: KeyboardEvent) {
      // Only the innermost dialog answers. Anything further out is behind this
      // one and behind its scrim, and a key it acted on would be a key the
      // reader aimed at something else.
      if (innermostDialog() !== token) return

      if (event.key === 'Escape') {
        onClose()
        return
      }
      if (event.key !== 'Tab' || dialog === null) return

      // Tab is trapped rather than merely discouraged. `aria-modal` hides the
      // rest of the page from assistive technology but does nothing for the
      // keyboard, so without this Tab walks out into a page the user cannot
      // see and cannot get back from.
      const companion = modalCompanion()
      if (tabbableIn(dialog).length === 0 && companion === null) {
        event.preventDefault()
        dialog.focus()
        return
      }

      const next = nextAcross(
        companion ? [dialog, companion] : [dialog],
        document.activeElement,
        event.shiftKey,
      )
      if (next === null) return
      event.preventDefault()
      next.focus()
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
          {...voiceTarget(target)}
          role="dialog"
          // Not said while something beside the dialog is still in use: it would
          // hide that from a screen reader. The page is `inert` either way.
          aria-modal={accompanied ? undefined : 'true'}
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
          <DialogContext.Provider value={stackToken.current}>
            {children}
            {footer === null ? null : <div className={styles.footer}>{footer}</div>}
          </DialogContext.Provider>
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
