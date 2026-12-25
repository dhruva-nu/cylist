/**
 * What the server says about meetings, written by hand.
 *
 * Only until the backend's half is in: once `schema.d.ts` knows these, each one
 * becomes the schema's own (`components['schemas']['MeetingRead']`, and so on
 * by the names given below) and nothing that imports them has to change. That
 * is why they are here and not beside the calls in `meetings.ts`.
 *
 * There is no field for who spoke, and none may be added: one microphone
 * cannot tell voices apart.
 */

/** `MeetingPersonRead` */
export interface MeetingPerson {
  id: string
  name: string
  colour: string
}

export type MeetingPhase = 'live' | 'paused' | 'ended'
export type MeetingPauseReason = 'pressed' | 'connection_lost' | 'time_limit'

/** `MeetingRead` */
export interface Meeting {
  id: string
  project_id: string
  project_key: string
  title: string
  phase: MeetingPhase
  /** Set while paused, and only then. */
  pause_reason: MeetingPauseReason | null
  /** The only person who may pause or resume it. */
  started_by: MeetingPerson | null
  /** Who is here, as whoever started it said. Not something that was heard. */
  people: MeetingPerson[]
  timezone: string
  started_at: string
  ended_at: string | null
  /** Time spent listening when this was answered. Counts on from there while live. */
  listened_ms: number
  /** Changes that stand: undone and refused ones are out. */
  change_count: number
  card_count: number
  open_question_count: number
  /** When the lines were deleted for being old. Null while they are kept. */
  transcript_deleted_at: string | null
}

export type MeetingLineState = 'checking' | 'checked' | 'not_checked'

/** `MeetingLineRead`: one stretch of speech, which may hold more than one voice. */
export interface MeetingLine {
  id: string
  heard_ms: number
  /** May grow after it first appears, while somebody goes on speaking. */
  text: string
  state: MeetingLineState
}

export type MeetingPartKind = 'comment' | 'checklist' | 'due_date' | 'assignee' | 'status'

/** `MeetingPartRead`: one thing written, and what was there before. */
export interface MeetingPart {
  kind: MeetingPartKind
  /** A comment's words, a checklist item's title, or the reason for a status. */
  text: string | null
  before: string | null
  after: string | null
  waiting_on: string[]
}

export type MeetingChangeStatus = 'applied' | 'undone' | 'not_changed'

/** `MeetingChangeRead`: writes to one card that are undone and put back together. */
export interface MeetingChange {
  id: string
  meeting_id: string
  /** Null once the lines have been deleted. */
  line_id: string | null
  /** The question it is the answer to, if it was asked about first. */
  question_id: string | null
  heard_ms: number
  /** The words behind it, exactly as they are in the line. */
  quote: string | null
  status: MeetingChangeStatus
  /** Why, for one that is `not_changed`. */
  reason: string | null
  is_new_card: boolean
  /** Null when the card has gone, or was never made. */
  task_id: string | null
  task_reference: string | null
  task_title: string
  parts: MeetingPart[]
  /** The new card this was undone along with. It follows that one, both ways. */
  undone_with: string | null
  undone_by: MeetingPerson | null
  undone_at: string | null
}

export type MeetingQuestionKind = 'owner' | 'card' | 'agent'
export type MeetingQuestionStatus = 'open' | 'answered' | 'left_out'

/** `MeetingCardRead` */
export interface MeetingCard {
  id: string
  reference: string
  title: string
}

/** `MeetingQuestionRead`: something Cylist would not do without asking. */
export interface MeetingQuestion {
  id: string
  meeting_id: string
  line_id: string | null
  heard_ms: number
  quote: string | null
  kind: MeetingQuestionKind
  status: MeetingQuestionStatus
  text: string
  /** For `owner`: what the card would be called, and the date if one was heard. */
  title: string | null
  due_date: string | null
  /** For `owner`: who is here. Any other member may be picked too. */
  people: MeetingPerson[]
  /** For `card`, the choices. For `agent`, the one it is on. */
  cards: MeetingCard[]
  /** For `card`: what would be written to the one picked. */
  parts: MeetingPart[]
  /** What was picked, in words: "Rahul", "CYLIST-199", "Sent". */
  answer: string | null
  answered_by: MeetingPerson | null
  answered_at: string | null
  /** The change that came of the answer, if one did. */
  change_id: string | null
}

/** `MeetingStart` */
export interface MeetingInput {
  title: string
  people: string[]
  timezone: string
}

/** `MeetingAnswer` */
export type MeetingAnswer =
  | { choice: 'person'; person_id: string }
  | { choice: 'card'; task_id: string }
  | { choice: 'send' }
  | { choice: 'leave_out' }

/** `MeetingStarted`: a meeting that is being listened to, and how to be heard in it. */
export interface MeetingStarted {
  meeting: Meeting
  voice: {
    voice_session_id: string
    /** The voice client's, handed to it as it came. */
    connection: Record<string, unknown>
  }
}
