/**
 * The one thing outside a dialog that stays usable while a dialog is open.
 *
 * A dialog shuts out everything else on purpose. The voice controls are the
 * exception: the voice itself opens cards, and somebody whose microphone is on
 * has to be able to turn it off without first closing what is in front of them.
 * So they are named here, and `Modal` lets Tab go on from its own last control
 * to them and back round. While nothing is named here, which is everywhere the
 * voice is not drawn, a dialog shuts out everything, as it always has.
 */

import { useSyncExternalStore } from 'react'

let companion: HTMLElement | null = null
const listeners = new Set<() => void>()

function publish(next: HTMLElement | null): void {
  companion = next
  listeners.forEach((listener) => listener())
}

/** Name `element` as the companion, until the answer is called. */
export function keepBesideDialogs(element: HTMLElement): () => void {
  publish(element)
  return () => {
    if (companion === element) publish(null)
  }
}

export function modalCompanion(): HTMLElement | null {
  return companion
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useModalCompanion(): HTMLElement | null {
  return useSyncExternalStore(subscribe, modalCompanion)
}
