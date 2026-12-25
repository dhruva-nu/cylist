/**
 * Every dialog currently open, innermost last.
 *
 * Kept apart from `Modal` so that what is inside a dialog can ask whether that
 * dialog is the one being used, and hear when it stops being.
 */

import { createContext, useContext, useSyncExternalStore } from 'react'

const stack: symbol[] = []
const listeners = new Set<() => void>()

/** Which dialog a component is drawn in. Null outside every one of them. */
export const DialogContext = createContext<symbol | null>(null)

/** Put a dialog on top. The answer takes it out, from wherever it then is. */
export function enterStack(dialog: symbol): () => void {
  stack.push(dialog)
  listeners.forEach((listener) => listener())
  return () => {
    const position = stack.lastIndexOf(dialog)
    if (position !== -1) stack.splice(position, 1)
    listeners.forEach((listener) => listener())
  }
}

/** Put a dialog that is already there on top of the others. */
export function raise(dialog: symbol): void {
  const position = stack.lastIndexOf(dialog)
  if (position === -1) return
  stack.splice(position, 1)
  stack.push(dialog)
  listeners.forEach((listener) => listener())
}

/**
 * How many times whoever holds a dialog has asked for it back in front. Given
 * by what draws it, since only a change of it moves anything.
 */
export const RaisedContext = createContext(0)

export function innermostDialog(): symbol | null {
  return stack.at(-1) ?? null
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/**
 * Whether the dialog this is drawn in is in front, or behind another and so
 * inert. Null outside a dialog, and in one that has only just been drawn: a
 * dialog goes on the stack after what is inside it has mounted.
 */
export function useDialogPlace(): 'front' | 'behind' | null {
  const dialog = useContext(DialogContext)
  return useSyncExternalStore(subscribe, () => {
    if (dialog === null || !stack.includes(dialog)) return null
    return stack.at(-1) === dialog ? 'front' : 'behind'
  })
}
