/**
 * A server that knows about meetings and nothing else, held in memory.
 *
 * For the tests and the development page. It keeps to the contract where the
 * page can tell: what is refused and in which words, what an undo takes with
 * it, and which counts follow. Whatever the server decides from what was said
 * is put in by hand, with `say`, `change` and `ask`.
 */

import type {
  Meeting,
  MeetingAnswer,
  MeetingChange,
  MeetingInput,
  MeetingLine,
  MeetingPart,
  MeetingPerson,
  MeetingQuestion,
} from '../../../api/meetingTypes'

export const PEOPLE = {
  dnu: { id: 'dnu', name: 'dnu', colour: '#4a7b8c' },
  aditi: { id: 'aditi', name: 'Aditi', colour: '#a76900' },
  rahul: { id: 'rahul', name: 'Rahul', colour: '#7a6b9e' },
} satisfies Record<string, MeetingPerson>

export function part(
  kind: MeetingPart['kind'],
  { text = null, before = null, after = null, waiting_on = [] }: Partial<MeetingPart> = {},
): MeetingPart {
  return { kind, text, before, after, waiting_on }
}

export class Refused extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly reason: string | null = null,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message)
  }
}

export class FakeMeetings {
  readonly meetings: Meeting[] = []
  readonly lines: MeetingLine[] = []
  readonly changes: MeetingChange[] = []
  readonly questions: MeetingQuestion[] = []
  /** Every request, as `POST /meetings/m1/pause`, oldest first. */
  readonly asked: string[] = []
  /** What to refuse, by request. */
  readonly refusals = new Map<string, Refused>()
  /** Called when something is written, as the project's socket would ring. */
  onChange: (meetingId: string) => void = () => undefined

  #ids = 0
  #me: MeetingPerson
  #people: MeetingPerson[]

  constructor(me: MeetingPerson = PEOPLE.dnu, people: MeetingPerson[] = Object.values(PEOPLE)) {
    this.#me = me
    this.#people = people
  }

  // --- Putting things in -----------------------------------------------------

  meeting(given: Partial<Meeting> = {}): Meeting {
    const meeting: Meeting = {
      id: this.#id('m'),
      project_id: 'atl',
      project_key: 'ATL',
      title: 'Platform sync',
      phase: 'live',
      pause_reason: null,
      started_by: PEOPLE.dnu,
      people: Object.values(PEOPLE),
      timezone: 'Asia/Kolkata',
      started_at: '2026-12-18T06:00:00Z',
      ended_at: null,
      listened_ms: 125_000,
      change_count: 0,
      card_count: 0,
      open_question_count: 0,
      transcript_deleted_at: null,
      ...given,
    }
    this.meetings.unshift(meeting)
    return meeting
  }

  say(text: string, given: Partial<MeetingLine> = {}): MeetingLine {
    const heard = (this.lines.at(-1)?.heard_ms ?? 0) + 7_000
    const line: MeetingLine = {
      id: this.#id('l'),
      heard_ms: heard,
      text,
      state: 'checked',
      ...given,
    }
    this.lines.push(line)
    return line
  }

  change(line: MeetingLine, given: Partial<MeetingChange> = {}): MeetingChange {
    const change: MeetingChange = {
      id: this.#id('c'),
      meeting_id: this.#latest().id,
      line_id: line.id,
      question_id: null,
      heard_ms: line.heard_ms,
      quote: line.text,
      status: 'applied',
      reason: null,
      is_new_card: false,
      task_id: 'task-41',
      task_reference: 'ATL-41',
      task_title: 'Cut the ledger over',
      parts: [part('due_date', { before: '2026-12-18', after: '2026-12-21' })],
      undone_with: null,
      undone_by: null,
      undone_at: null,
      ...given,
    }
    this.changes.push(change)
    this.#count()
    return change
  }

  ask(line: MeetingLine, given: Partial<MeetingQuestion> = {}): MeetingQuestion {
    const question: MeetingQuestion = {
      id: this.#id('q'),
      meeting_id: this.#latest().id,
      line_id: line.id,
      heard_ms: line.heard_ms,
      quote: line.text,
      kind: 'owner',
      status: 'open',
      text: 'Nobody took this one. Add ‘Check the staging certificate’?',
      title: 'Check the staging certificate',
      due_date: null,
      people: this.#latest().people,
      cards: [],
      parts: [],
      answer: null,
      answered_by: null,
      answered_at: null,
      change_id: null,
      replaced_by: null,
      ...given,
    }
    this.questions.push(question)
    this.#count()
    return question
  }

  // --- Answering ---------------------------------------------------------------

  /** The answer to a request, or undefined for one that is not about meetings. */
  respond(method: string, url: string, body?: unknown): Response | undefined {
    const { pathname: path, searchParams } = new URL(url, 'http://fake')
    if (
      !/^\/(meetings|meeting-changes|meeting-questions)\/|^\/projects\/[^/]+\/meetings$/.test(path)
    ) {
      return undefined
    }
    const request = `${method} ${path}`
    this.asked.push(request)
    try {
      const refusal = this.refusals.get(request)
      if (refusal) throw refusal
      const answer = this.#answer(method, path, body, searchParams.get('after'))
      return Response.json(answer, { status: request.endsWith('/meetings') && body ? 201 : 200 })
    } catch (error) {
      if (!(error instanceof Refused)) throw error
      const { code, reason, message, details } = error
      return Response.json({ error: { code, reason, message, details } }, { status: error.status })
    }
  }

  #answer(method: string, path: string, body: unknown, after: string | null): unknown {
    const [, area = '', id = '', act = ''] = path.split('/')
    if (area === 'projects') {
      if (method === 'POST') return this.#start(id, body as MeetingInput)
      return paged(
        this.meetings.filter(({ project_key: key }) => key === id),
        after,
      )
    }
    if (area === 'meeting-changes') return this.#onChange(this.#one(this.changes, id), act)
    if (area === 'meeting-questions') {
      const question = this.#one(this.questions, id)
      return act === 'answer'
        ? this.#onAnswer(question, body as MeetingAnswer)
        : this.#write(question, { status: 'open', answered_by: null, answered_at: null })
    }

    const meeting = this.#one(this.meetings, id)
    const under = <T extends { meeting_id: string }>(all: T[]) =>
      all.filter(({ meeting_id: of }) => of === id)
    switch (`${method} ${act}`) {
      case 'GET ':
        return meeting
      case 'GET lines':
        return paged(this.lines, after)
      case 'GET changes':
        return paged(under(this.changes), after)
      case 'GET questions':
        return paged(under(this.questions), after)
      case 'DELETE ':
        this.meetings.splice(this.meetings.indexOf(meeting), 1)
        return { ok: true }
      case 'POST pause':
        if (meeting.phase !== 'live') return meeting
        return this.#write(meeting, { phase: 'paused', pause_reason: 'pressed' })
      case 'POST end':
        return this.#write(meeting, { phase: 'ended', pause_reason: null, ended_at: NOW })
      case 'POST resume':
        this.#refuseWhileLive()
        if (meeting.phase === 'ended') {
          throw new Refused(409, 'conflict', 'This meeting has ended.', 'meeting_ended')
        }
        return joined(this.#write(meeting, { phase: 'live', pause_reason: null }))
      default:
        throw new Error(`No such request: ${method} ${path}`)
    }
  }

  #start(projectKey: string, { title, people, timezone }: MeetingInput): unknown {
    this.#refuseWhileLive()
    const here = this.#people.filter(({ id }) => people.includes(id))
    const started_by = this.#me
    return joined(
      this.meeting({
        project_key: projectKey,
        title,
        timezone,
        started_by,
        people: here,
        listened_ms: 0,
        started_at: new Date().toISOString(),
      }),
    )
  }

  #refuseWhileLive(): void {
    const live = this.meetings.find(({ phase }) => phase === 'live')
    if (!live) return
    throw new Refused(
      409,
      'conflict',
      `‘${live.title}’ is still listening. Pause or end it first.`,
      'meeting_live',
      { meeting_id: live.id, project_key: live.project_key },
    )
  }

  #onChange(change: MeetingChange, act: string): MeetingChange {
    const undoing = act === 'undo'
    // What was done to a new card since goes with it, and comes back with it.
    const followers = this.changes.filter((other) =>
      undoing
        ? change.is_new_card &&
          other !== change &&
          other.task_id === change.task_id &&
          other.status === 'applied'
        : other.undone_with === change.id,
    )
    const status = undoing ? ('undone' as const) : ('applied' as const)
    const task_id = undoing ? null : `${change.id}-again`
    for (const row of [change, ...followers]) {
      this.#write(row, {
        status,
        undone_with: undoing && row !== change ? change.id : null,
        ...(change.is_new_card ? { task_id } : {}),
      })
    }
    return change
  }

  #onAnswer(question: MeetingQuestion, given: MeetingAnswer): MeetingQuestion {
    if (question.status !== 'open') {
      const { answered_by: by, answer, status } = question
      const how =
        status === 'settled' ? 'settled by what was said later' : `answered by ${by?.name}`
      throw new Refused(
        409,
        'conflict',
        `Already ${how}: ${answer ?? 'left out'}.`,
        'question_answered',
      )
    }
    const answered = { answered_by: this.#me, answered_at: NOW }
    if (given.choice === 'leave_out') {
      return this.#write(question, { ...answered, status: 'left_out' })
    }
    if (given.choice === 'send') {
      return this.#write(question, { ...answered, status: 'answered', answer: 'Sent' })
    }
    const line = this.#one(this.lines, question.line_id ?? '')
    const from = { question_id: question.id, quote: question.quote }
    if (given.choice === 'card') {
      const card = this.#one(question.cards, given.task_id)
      const change = this.change(line, {
        ...from,
        parts: question.parts,
        task_id: card.id,
        task_reference: card.reference,
        task_title: card.title,
      })
      const answer = card.reference
      return this.#write(question, {
        ...answered,
        status: 'answered',
        answer,
        change_id: change.id,
      })
    }
    const person = this.#one(this.#people, given.person_id)
    const change = this.change(line, {
      ...from,
      is_new_card: true,
      task_id: `${question.id}-card`,
      task_reference: 'ATL-99',
      task_title: question.title ?? '',
      parts: [
        part('assignee', { after: person.name }),
        ...(question.due_date ? [part('due_date', { after: question.due_date })] : []),
      ],
    })
    return this.#write(question, {
      ...answered,
      status: 'answered',
      answer: person.name,
      change_id: change.id,
    })
  }

  // --- The rest ------------------------------------------------------------------

  /** Write to a row as the server would, and have the readers told. */
  #write<T extends object>(row: T, change: Partial<T>): T {
    Object.assign(row, change)
    this.#count()
    return row
  }

  #count(): void {
    for (const meeting of this.meetings) {
      const mine = <T extends { meeting_id: string }>(row: T) => row.meeting_id === meeting.id
      const standing = this.changes.filter((row) => mine(row) && row.status === 'applied')
      if (this.changes.some(mine)) {
        meeting.change_count = standing.reduce(
          (total, row) => total + (row.is_new_card ? 1 : row.parts.length),
          0,
        )
        meeting.card_count = new Set(standing.map((row) => row.task_reference)).size
      }
      if (this.questions.some(mine)) {
        meeting.open_question_count = this.questions.filter(
          (row) => mine(row) && row.status === 'open',
        ).length
      }
      this.onChange(meeting.id)
    }
  }

  #latest(): Meeting {
    return this.meetings[0] ?? this.meeting()
  }

  #one<T extends { id: string }>(rows: readonly T[], id: string): T {
    const row = rows.find((candidate) => candidate.id === id)
    if (!row) throw new Refused(404, 'not_found', 'There is no such thing here.')
    return row
  }

  #id(kind: string): string {
    this.#ids += 1
    return `${kind}${this.#ids}`
  }
}

const NOW = '2026-12-18T06:30:00Z'

function joined(meeting: Meeting) {
  return { meeting, voice: { voice_session_id: 'v1', connection: { url: 'wss://fake' } } }
}

/** A page of `rows` after the one named, as every list of the API is cut. */
function paged<T extends { id: string }>(rows: readonly T[], after: string | null) {
  const from = after === null ? 0 : rows.findIndex(({ id }) => id === after) + 1
  if (after !== null && from === 0)
    throw new Refused(422, 'unprocessable', 'No such row to follow.')
  const items = rows.slice(from, from + 100)
  return { items, next: from + 100 < rows.length ? (items.at(-1)?.id ?? null) : null }
}
