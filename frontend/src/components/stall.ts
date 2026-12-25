/**
 * A card that has stopped, and how it is said.
 *
 * Shared by the board card and the task dialog, so the two cannot disagree
 * about which cards are stopped or how long they have been.
 */

import type { Task } from '../api/client'
import { daysUntilDue } from './dates'

type Stallable = Pick<Task, 'status' | 'finished_at'>

/**
 * Whether a card is on hold or blocked in a way anybody has to act on.
 *
 * A card in the last column keeps whatever status it arrived with, but it is
 * done: nothing is holding it up any more, so it is not drawn as though
 * something were.
 */
export function isStalled(task: Stallable): boolean {
  return (task.status === 'hold' || task.status === 'blocked') && task.finished_at === null
}

export function isBlocked(task: Stallable): boolean {
  return task.status === 'blocked' && isStalled(task)
}

/**
 * Whole days since a card stopped, by the reader's own calendar: stopped last
 * night is one day, not none. Never negative, so a clock a little behind the
 * server's does not say so.
 */
export function daysStalled(since: string): number {
  const at = new Date(since)
  const day = `${at.getFullYear()}-${at.getMonth() + 1}-${at.getDate()}`
  return Math.max(0, -daysUntilDue(day))
}

/** "Priya", or "Priya +2" when more than one person is being waited on. */
export function waitingOnShort(people: Task['waiting_on']): string {
  const first = people[0]?.name.split(' ')[0] ?? ''
  return people.length > 1 ? `${first} +${people.length - 1}` : first
}
