/**
 * Whether the planner is open, and who opened it.
 *
 * Outside the sidebar because the voice opens it as well, and is not in the
 * tree: like the toasts, a store of its own.
 */

import { useSyncExternalStore } from 'react'

type Opener = 'page' | 'voice'

let opener: Opener | null = null
const listeners = new Set<() => void>()

function become(next: Opener | null): void {
  opener = next
  listeners.forEach((listener) => listener())
}

/** Open it, or leave it as whoever opened it first had it. */
export function openPlanner(by: Opener = 'page'): void {
  if (opener === null) become(by)
}

/** Close it. With `by`, only if that is who opened it. */
export function closePlanner(by?: Opener): void {
  if (opener !== null && (by === undefined || by === opener)) become(null)
}

export function usePlannerOpen(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => opener !== null,
  )
}
