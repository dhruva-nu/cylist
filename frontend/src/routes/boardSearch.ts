/**
 * Parsing and filtering for the board's search box.
 *
 * Free text matches every word against a card's title; `col:`, `who:`,
 * `goal:`, `blk:`, `hld:` and `cnl:` narrow by column, assignee, goal, or
 * status. What the board hides of its own accord, and what makes it stop, is
 * next door in `boardHiding.ts` — it reads the tags parsed here, because
 * asking for the cards on hold is how you tell a hide to stand down.
 *
 * Kept out of `ProjectBoard.tsx` because none of it touches React — it is
 * plain string and array manipulation, easiest to get right (and to change)
 * on its own.
 */

import type { BoardColumn, Goal, Person, Task } from '../api/client'

const TAG_PATTERN = /^(col|who|goal|blk|hld|cnl):"?([^"]*)$/i

/** What `goal:` matches to mean "on no goal at all". */
export const NO_GOAL = 'none'

export interface ParsedSearch {
  freeText: string[]
  /** The partial or full column name after `col:`, if any. */
  column: string | null
  /** The partial or full assignee name after `who:`, if any. */
  assignee: string | null
  /** The partial or full goal name after `goal:`, if any. `none` finds the
   * cards on no goal — as well as any goal actually called that, so naming
   * one "None" costs you nothing but a wider answer. */
  goal: string | null
  blocked: boolean
  hold: boolean
  /** Set by `cnl:`. As well as narrowing to the cancelled cards it is what
   * stands the board's cancelled hide down — see `hidesCancelled`; without it
   * the tag would narrow the board to cards the board is putting away, and
   * answer with nothing. */
  cancelled: boolean
}

/**
 * Splits on whitespace, except inside `"double quotes"` — so `col:"In
 * progress"` survives as one token instead of breaking at the space. Quotes
 * themselves are stripped; they exist only to mark the boundary.
 */
export function tokenize(query: string): string[] {
  const tokens: string[] = []
  let current = ''
  let inQuotes = false

  for (const char of query) {
    if (char === '"') {
      inQuotes = !inQuotes
      continue
    }
    if (!inQuotes && /\s/.test(char)) {
      if (current) tokens.push(current)
      current = ''
      continue
    }
    current += char
  }
  if (current) tokens.push(current)

  return tokens
}

/** Classifies each token from {@link tokenize} into a tag or a free-text word. */
export function parseQuery(tokens: string[]): ParsedSearch {
  const parsed: ParsedSearch = {
    freeText: [],
    column: null,
    assignee: null,
    goal: null,
    blocked: false,
    hold: false,
    cancelled: false,
  }

  for (const token of tokens) {
    const lower = token.toLowerCase()
    if (lower.startsWith('col:')) {
      const value = token.slice('col:'.length).trim()
      if (value) parsed.column = value
    } else if (lower.startsWith('who:')) {
      const value = token.slice('who:'.length).trim()
      if (value) parsed.assignee = value
    } else if (lower.startsWith('goal:')) {
      const value = token.slice('goal:'.length).trim()
      if (value) parsed.goal = value
    } else if (lower.startsWith('blk:')) {
      parsed.blocked = true
    } else if (lower.startsWith('hld:')) {
      parsed.hold = true
    } else if (lower.startsWith('cnl:')) {
      parsed.cancelled = true
    } else {
      parsed.freeText.push(token)
    }
  }

  return parsed
}

/** Every filter is ANDed together: each active one narrows the set further. */
export function filterTasks(
  tasks: Task[],
  parsed: ParsedSearch,
  columns: BoardColumn[],
  members: Person[],
): Task[] {
  const columnTerm = parsed.column ? parsed.column.toLowerCase() : null
  const assigneeTerm = parsed.assignee ? parsed.assignee.toLowerCase() : null
  const matchedColumnIds =
    columnTerm === null
      ? null
      : new Set(
          columns
            .filter((column) => column.name.toLowerCase().includes(columnTerm))
            .map((column) => column.id),
        )
  const matchedAssignees =
    assigneeTerm === null
      ? null
      : new Set(
          members
            .filter((person) => person.name.toLowerCase().includes(assigneeTerm))
            .map((person) => person.id),
        )
  const goal = parsed.goal?.toLowerCase() ?? null
  const freeText = parsed.freeText.map((term) => term.toLowerCase())

  return tasks.filter((task) => {
    // A card with no column is a sub-task, which is not on the board and so
    // cannot be in the column being searched for.
    if (matchedColumnIds && (task.column_id === null || !matchedColumnIds.has(task.column_id))) {
      return false
    }
    if (matchedAssignees && !matchedAssignees.has(task.assignee.id)) return false
    if (goal !== null && !matchesGoal(task, goal)) return false
    if (parsed.blocked && task.status !== 'blocked') return false
    if (parsed.hold && task.status !== 'hold') return false
    if (parsed.cancelled && task.status !== 'cancelled') return false
    if (freeText.length) {
      const title = task.title.toLowerCase()
      if (!freeText.every((term) => title.includes(term) || namesCard(task, term))) return false
    }
    return true
  })
}

/**
 * Whether a free-text word names this card: its reference (`ATL-41`) or bare
 * number (`41`), matched whole — `4` is not `ATL-41`. `term` is lower-cased.
 */
function namesCard(task: Task, term: string): boolean {
  if (task.number === null) return false
  if (/^\d+$/.test(term)) return Number(term) === task.number
  return term === task.reference.toLowerCase()
}

/**
 * The card number a free-text word asks for, if it is a bare number or a
 * reference in `projectKey` — what the board fetches when that card's column
 * has not loaded far enough to hold it.
 */
export function cardNumberIn(freeText: string[], projectKey: string): number | null {
  const prefix = `${projectKey.toLowerCase()}-`
  for (const word of freeText) {
    const lower = word.toLowerCase()
    const digits = lower.startsWith(prefix) ? lower.slice(prefix.length) : lower
    if (/^\d+$/.test(digits) && Number(digits) > 0) return Number(digits)
  }
  return null
}

/**
 * Whether a card answers to a `goal:` term.
 *
 * A card with no goal answers to `none` — the one question the goal list
 * cannot be asked, because what it is asking for is the absence of an entry
 * in it. Everything else is a substring of the goal's name, matched the way
 * `col:` and `who:` are.
 */
function matchesGoal(task: Task, term: string): boolean {
  if (task.goal_name === null) return term === NO_GOAL
  return task.goal_name.toLowerCase().includes(term)
}

/** The token the caret is inside, assuming it sits at the end of the input. */
export function activeToken(query: string): string {
  if (query === '' || query.endsWith(' ')) return ''
  const lastSpace = query.lastIndexOf(' ')
  return lastSpace === -1 ? query : query.slice(lastSpace + 1)
}

export interface Suggestion {
  kind: 'column' | 'assignee' | 'goal'
  value: string
  /** A goal's own colour, so the list shows the rail it stands for. */
  colour?: string
}

/** Candidates for the token being typed, when it is a `col:`, `who:` or
 * `goal:` tag. */
export function suggestionsFor(
  token: string,
  columns: BoardColumn[],
  members: Person[],
  goals: Goal[] = [],
): Suggestion[] {
  const match = TAG_PATTERN.exec(token)
  if (!match) return []

  const [, tag, partial] = match
  const typedName = (partial ?? '').toLowerCase()

  if (tag?.toLowerCase() === 'col') {
    return columns
      .filter((column) => column.name.toLowerCase().includes(typedName))
      .map((column) => ({ kind: 'column', value: column.name }))
  }
  if (tag?.toLowerCase() === 'who') {
    return members
      .filter((person) => person.name.toLowerCase().includes(typedName))
      .map((person) => ({ kind: 'assignee', value: person.name }))
  }
  if (tag?.toLowerCase() === 'goal') {
    const named: Suggestion[] = goals
      .filter((candidate) => candidate.name.toLowerCase().includes(typedName))
      .map((candidate) => ({ kind: 'goal', value: candidate.name, colour: candidate.colour }))
    // Offered last rather than first: it is the rarer question, and a list
    // that opens on it would put a word nobody typed above the goals they did.
    return NO_GOAL.includes(typedName) ? [...named, { kind: 'goal', value: NO_GOAL }] : named
  }
  return []
}

const TAGS: Record<Suggestion['kind'], string> = {
  column: 'col:',
  assignee: 'who:',
  goal: 'goal:',
}

/** Replaces the token being typed with the chosen suggestion, quoting a name
 * that contains a space, and leaves a trailing space to start the next token. */
export function applySuggestion(query: string, suggestion: Suggestion): string {
  const lastSpace = query.lastIndexOf(' ')
  const prefix = lastSpace === -1 ? '' : query.slice(0, lastSpace + 1)
  const tag = TAGS[suggestion.kind]
  const value = suggestion.value.includes(' ') ? `"${suggestion.value}"` : suggestion.value
  return `${prefix}${tag}${value} `
}
