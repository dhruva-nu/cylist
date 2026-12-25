/**
 * Outline whatever on the page the voice is talking about.
 *
 * Done to the document rather than through the components, because what is
 * looked at is often not there yet: the voice opens a card and talks about its
 * checklist in one breath, and the dialog is still loading. Watching the page
 * covers that, and a row that is redrawn meanwhile, without the board, the
 * dialogs and the reports each subscribing to a voice they otherwise know
 * nothing of. All they carry is a name: see `targets.ts`.
 */

import { SCRIM_ATTRIBUTE } from '../components/modalInert'
import { prefersReducedMotion } from './reducedMotion'
import { TARGET_ATTRIBUTE } from './targets'

/** Carried by an element while it is looked at. Styled in `highlight.css`. */
export const LOOKING_ATTRIBUTE = 'data-voice-looking'

/** How long to give the page before saying that what it wants is not on it. */
export const GRACE_MS = 1200

function drawnElementsOf(target: string): HTMLElement[] {
  // Compared in script rather than put in a selector: the name came from the
  // brain, and a selector is a language somebody could write in.
  return [...document.querySelectorAll<HTMLElement>(`[${TARGET_ATTRIBUTE}]`)].filter(
    (element) =>
      (element.getAttribute(TARGET_ATTRIBUTE) ?? '').split(' ').includes(target) &&
      element.getClientRects().length > 0,
  )
}

/**
 * The one to scroll to. A card can be drawn twice, on the board and in a
 * dialog over it, and only the innermost dialog can be seen to scroll.
 */
function foremost(elements: readonly HTMLElement[]): HTMLElement | undefined {
  const dialog = [...document.querySelectorAll(`[${SCRIM_ATTRIBUTE}]`)].at(-1)
  return dialog ? elements.find((element) => dialog.contains(element)) : elements[0]
}

/**
 * Outline every drawing of `target`, now and as they come and go, and scroll
 * to the foremost. The answer takes it all off again.
 */
export function highlight(
  target: string,
  {
    mayScroll,
    onDrawn,
  }: {
    /** Asked each time: false once the person has taken over the scrolling. */
    mayScroll: () => boolean
    /** Whether there is anything to see, once that is known, and as it changes. */
    onDrawn: (drawn: boolean) => void
  },
): () => void {
  let lit: HTMLElement[] = []
  let scrolledTo: HTMLElement | undefined
  let settled = false

  function sync() {
    const found = drawnElementsOf(target)
    for (const element of lit) {
      if (!found.includes(element)) element.removeAttribute(LOOKING_ATTRIBUTE)
    }
    for (const element of found) element.setAttribute(LOOKING_ATTRIBUTE, '')
    lit = found
    if (found.length > 0 || settled) onDrawn(found.length > 0)

    const next = foremost(found)
    if (!next || next === scrolledTo) return
    scrolledTo = next
    if (!mayScroll()) return
    next.scrollIntoView({
      block: 'nearest',
      inline: 'nearest',
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    })
  }

  const observer = new MutationObserver(sync)
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: [TARGET_ATTRIBUTE],
  })
  const timer = setTimeout(() => {
    settled = true
    sync()
  }, GRACE_MS)
  sync()

  return () => {
    observer.disconnect()
    clearTimeout(timer)
    for (const element of lit) element.removeAttribute(LOOKING_ATTRIBUTE)
  }
}
