/**
 * What the server says about meetings, by the names the screens use.
 *
 * There is no field for who spoke, and none may be added: one microphone
 * cannot tell voices apart.
 */

import type { components } from './schema'

type Schemas = components['schemas']

export type MeetingPerson = Schemas['MeetingPersonRead']
export type MeetingPauseReason = Schemas['PauseReason']
export type Meeting = Schemas['MeetingRead']
export type MeetingPhase = Meeting['phase']
export type MeetingLine = Schemas['MeetingLineRead']
export type MeetingPart = Schemas['MeetingPartRead']
export type MeetingChange = Schemas['MeetingChangeRead']
/** Every field is sent; the schema marks one optional for having a default. */
export type MeetingQuestion = Required<Schemas['MeetingQuestionRead']>
export type MeetingInput = Schemas['MeetingStart'] & { people: string[]; timezone: string }
export type MeetingStarted = Schemas['MeetingStarted']

/** The schema has one shape for all four; only these are ever taken. */
export type MeetingAnswer =
  | { choice: 'person'; person_id: string }
  | { choice: 'card'; task_id: string }
  | { choice: 'send' }
  | { choice: 'leave_out' }
