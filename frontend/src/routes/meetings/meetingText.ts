/** How a meeting reads: its clock, its counts, and each change in words. No React. */

import type {
  BoardColumn,
  Meeting,
  MeetingChange,
  MeetingPart,
  MeetingQuestion,
  Task,
  TaskStatus,
} from '../../api/client'
import { dayShort, dueBucket } from '../../components/dates'
import { STATUS_LABELS } from '../../components/taskLabels'

/** `2:05`, or `1:03:02` past the hour. */
export function clock(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const two = (part: number) => String(part).padStart(2, '0')
  const end = two(seconds % 60)
  return hours > 0 ? `${hours}:${two(minutes)}:${end}` : `${minutes}:${end}`
}

/** `3 min`, `1 h 5 min`. */
export function lengthOf(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  if (minutes < 1) return 'under a minute'
  if (minutes < 60) return `${minutes} min`
  return minutes % 60 === 0
    ? `${minutes / 60} h`
    : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

const counted = (count: number, one: string) => `${count} ${one}${count === 1 ? '' : 's'}`

/** The recap's heading, from the server's counts and never from what is on screen. */
export function changesOnCards({
  change_count: changes,
  card_count: cards,
}: Pick<Meeting, 'change_count' | 'card_count'>): string {
  if (changes === 0) return 'Nothing was changed on the board'
  return `${counted(changes, 'change')} on ${counted(cards, 'card')}`
}

/** The same counts in a line of facts, where a sentence would be too much. */
export function countsLine(meeting: Pick<Meeting, 'change_count' | 'card_count'>): string {
  return meeting.change_count === 0 ? 'No changes' : changesOnCards(meeting)
}

export function questionsForYou(count: number): string {
  return `${counted(count, 'question')} for you`
}

/** `Friday 18 December, 11:30`, on the reader's own clock. */
export function whenLong(iso: string): string {
  return when(iso, 'long')
}

/** `Fri 18 Dec, 11:30`. */
export function whenShort(iso: string): string {
  return when(iso, 'short')
}

function when(iso: string, size: 'long' | 'short'): string {
  const at = new Date(iso)
  const day = at.toLocaleDateString('en-GB', { weekday: size, day: 'numeric', month: size })
  const time = at.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  // Some versions of the locale data put a comma after the weekday.
  return `${day.replace(',', '')}, ${time}`
}

/** "dnu, Aditi and Rahul". */
export function peopleNames(people: readonly { name: string }[]): string {
  return new Intl.ListFormat('en-GB', { type: 'conjunction' }).format(people.map((p) => p.name))
}

/** A stretch of a line, and whether it is what led to something. */
export interface Stretch {
  text: string
  marked: boolean
}

/**
 * Cut a line where the words behind its changes begin and end.
 *
 * Two changes can come of overlapping words, and those are one highlight. Words
 * that are not in the line — it was heard again, and differently — mark nothing.
 */
export function marked(text: string, quotes: readonly (string | null)[]): Stretch[] {
  const ranges = quotes
    .filter((quote): quote is string => Boolean(quote))
    .map((quote) => ({ from: text.indexOf(quote), length: quote.length }))
    .filter(({ from }) => from >= 0)
    .map(({ from, length }) => ({ from, to: from + length }))
    .sort((a, b) => a.from - b.from)

  const stretches: Stretch[] = []
  let at = 0
  for (const { from, to } of ranges) {
    if (to <= at) continue
    const last = stretches.at(-1)
    if (last?.marked && from <= at) {
      last.text += text.slice(at, to)
    } else {
      if (from > at) stretches.push({ text: text.slice(at, from), marked: false })
      stretches.push({ text: text.slice(Math.max(at, from), to), marked: true })
    }
    at = to
  }
  if (at < text.length) stretches.push({ text: text.slice(at), marked: false })
  return stretches
}

/** One line of a change: "Due", "Today", "Mon 21 Dec". */
export interface ChangeRow {
  label: string
  from: string | null
  to: string
}

const PART_LABELS: Record<MeetingPart['kind'], string> = {
  comment: 'Comment',
  checklist: 'Checklist',
  due_date: 'Due',
  assignee: 'Assignee',
  status: 'Status',
}

function statusName(status: string): string {
  return Object.hasOwn(STATUS_LABELS, status) ? STATUS_LABELS[status as TaskStatus] : status
}

export function rowOf(part: MeetingPart): ChangeRow {
  const label = PART_LABELS[part.kind]
  switch (part.kind) {
    case 'comment':
    case 'checklist':
      return { label, from: null, to: part.text ?? '' }
    case 'due_date':
      return {
        label,
        from: part.before === null ? null : dayShort(part.before),
        to: part.after === null ? 'No date' : dayShort(part.after),
      }
    case 'assignee':
      return { label, from: part.before, to: part.after ?? 'Nobody' }
    case 'status': {
      const why = part.text ? `: ${part.text}` : ''
      const who = part.waiting_on.length > 0 ? ` (waiting on ${part.waiting_on.join(', ')})` : ''
      return {
        label,
        from: part.before === null ? null : statusName(part.before),
        to: `${part.after === null ? '' : statusName(part.after)}${why}${who}`,
      }
    }
  }
}

/** What a change is, for the name of the button that undoes it: "due date on CYLIST-198". */
export function nameOf(change: MeetingChange): string {
  const card = change.task_reference ?? change.task_title
  if (change.is_new_card) return `new card ${card}`
  const names: Record<MeetingPart['kind'], string> = {
    comment: 'comment',
    checklist: 'checklist item',
    due_date: 'due date',
    assignee: 'assignee',
    status: 'status',
  }
  return `${change.parts.map((part) => names[part.kind]).join(' and ')} on ${card}`
}

/** "Add “Check the staging certificate”, due Tue 22 Dec?" */
export function addLine({ title, due_date: due }: MeetingQuestion): string {
  return `Add “${title ?? ''}”${due === null ? '' : `, due ${dayShort(due)}`}?`
}

/** What a question asks, in a sentence of its own. */
export function questionText(question: MeetingQuestion): string {
  return question.kind === 'owner' ? `Nobody took this one. ${addLine(question)}` : question.text
}

/** What a card in the rail says of itself, and in which colour. */
export interface CardState {
  text: string
  tone: 'plain' | 'hold' | 'blocked' | 'agent' | 'ok'
}

/** The one thing most worth knowing about a card, whoever is asking a room about it. */
export function cardState(
  task: Pick<Task, 'status' | 'agent_session' | 'next_due_date' | 'finished_at' | 'column_id'>,
  columns: readonly Pick<BoardColumn, 'id' | 'name'>[],
): CardState {
  if (task.status !== 'active') {
    const tone = task.status === 'cancelled' ? 'plain' : task.status
    return { text: STATUS_LABELS[task.status], tone }
  }
  const column = columns.find(({ id }) => id === task.column_id)?.name ?? ''
  if (task.finished_at !== null) return { text: column || 'Done', tone: 'ok' }
  if (task.agent_session?.state === 'waiting') return { text: 'Agent waiting', tone: 'hold' }
  if (task.agent_session?.state === 'working') return { text: 'Agent working', tone: 'agent' }
  switch (dueBucket(task.next_due_date).kind) {
    case 'none':
      return { text: column, tone: 'plain' }
    case 'late':
      return { text: 'Overdue', tone: 'blocked' }
    case 'today':
      return { text: 'Due today', tone: 'hold' }
    default:
      return { text: `Due ${dayShort(task.next_due_date ?? '')}`, tone: 'plain' }
  }
}

/** One card's changes, for the recap. */
export interface CardChanges {
  /** Stays the same through an undone new card coming back with a new reference. */
  key: string
  reference: string | null
  title: string
  /** Null when there is no such card now. */
  taskId: string | null
  changes: MeetingChange[]
}

/**
 * The changes by the card they were made to, in the order each card first came up.
 *
 * By reference and not by id: a card that was undone has no id any more, and is
 * still the one its later changes were to.
 */
export function byCard(changes: readonly MeetingChange[]): CardChanges[] {
  const cards = new Map<string, CardChanges>()
  for (const change of changes) {
    const name = change.task_reference ?? change.id
    const card = cards.get(name)
    if (card) {
      card.changes.push(change)
      card.taskId ??= change.task_id
    } else {
      cards.set(name, {
        key: change.id,
        reference: change.task_reference,
        title: change.task_title,
        taskId: change.task_id,
        changes: [change],
      })
    }
  }
  return [...cards.values()]
}

/** What is shown beside one line. */
export interface LineNotes {
  changes: MeetingChange[]
  questions: MeetingQuestion[]
}

/** The changes and questions by the line they were heard in. */
export function byLine(
  changes: readonly MeetingChange[],
  questions: readonly MeetingQuestion[],
): Map<string, LineNotes> {
  const lines = new Map<string, LineNotes>()
  const at = (lineId: string) => {
    const notes = lines.get(lineId) ?? { changes: [], questions: [] }
    lines.set(lineId, notes)
    return notes
  }
  for (const change of changes) if (change.line_id) at(change.line_id).changes.push(change)
  for (const question of questions) {
    if (question.line_id) at(question.line_id).questions.push(question)
  }
  return lines
}

/** A card a meeting has changed, by its last change. */
export interface ChangedCard {
  taskId: string
  reference: string
  title: string
  changeId: string
}

/** The cards with a change that stands, the latest first. */
export function changedCards(changes: readonly MeetingChange[]): ChangedCard[] {
  const cards = new Map<string, ChangedCard>()
  for (const { id, status, task_id: taskId, task_reference: reference, task_title } of [
    ...changes,
  ].reverse()) {
    if (status !== 'applied' || taskId === null || reference === null || cards.has(taskId)) continue
    cards.set(taskId, { taskId, reference, title: task_title, changeId: id })
  }
  return [...cards.values()]
}
