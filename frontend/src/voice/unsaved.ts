/** What can be typed in. A date or a tick is a choice, and is saved as it is made. */
const TEXT_BOXES = ['textarea', 'input:not([type])']
  .concat(['text', 'password', 'email', 'url'].map((type) => `input[type="${type}"]`))
  .join(', ')

/** Spread on a text box that starts with something in it that nobody typed. */
export function suggested(value: string) {
  return { 'data-suggested': value }
}

/** Whether a text box in `within` has something in it. */
export function holdsText(within: ParentNode): boolean {
  return [...within.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(TEXT_BOXES)].some(
    (box) => box.value.trim() !== '' && box.value !== box.dataset.suggested,
  )
}

/**
 * Whether going to another page would lose something somebody has typed.
 *
 * Read off the page when it matters, so that the dozen dialogs and editors that
 * take text need not each report it. A box that is in neither a dialog nor a
 * form only narrows what is on the page, as the board's search does.
 */
export function pageHoldsText(): boolean {
  return [...document.querySelectorAll('[role="dialog"], form')].some(holdsText)
}
