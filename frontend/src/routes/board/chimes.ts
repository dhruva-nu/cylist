/**
 * Cards that have just been put to done, so the board can ring them.
 *
 * A store of its own rather than card state: the card that lands in the last
 * column is a different element from the one that was dragged, so the flag has
 * to live outside any one of them.
 */

import { useSyncExternalStore } from 'react'

/** Matches the length of `.chime` in TaskCard.module.css. */
export const CHIME_MS = 1400

let chiming: ReadonlySet<string> = new Set()
const listeners = new Set<() => void>()
const timers = new Map<string, ReturnType<typeof setTimeout>>()

function publish(next: ReadonlySet<string>): void {
  chiming = next
  listeners.forEach((listener) => listener())
}

/** Ring `taskId`'s card; ringing it again restarts the clock. */
export function chimeTask(taskId: string): void {
  clearTimeout(timers.get(taskId))
  timers.set(
    taskId,
    setTimeout(() => {
      timers.delete(taskId)
      publish(new Set([...chiming].filter((id) => id !== taskId)))
    }, CHIME_MS),
  )
  publish(new Set(chiming).add(taskId))
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Whether `taskId`'s card is ringing right now. */
export function useIsChiming(taskId: string): boolean {
  return useSyncExternalStore(subscribe, () => chiming.has(taskId))
}
