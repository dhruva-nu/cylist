/** Everything the voice shell says on screen, in one place to read it through. */

import { errorMessage } from '../api/http'
import type { MeetingPauseReason } from '../api/meetingTypes'
import type { Proposal, ProposalKind, ProposalOutcome } from './commands'
import type { VoiceFailure, VoicePhase } from './session'

/** The bubble's heading. Idle has none: there is no bubble. */
export const PHASE_LABELS: Record<Exclude<VoicePhase, 'idle'>, string> = {
  connecting: 'Connecting',
  listening: 'Listening',
  hearing: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
}

/** The line under it, while there is nothing more particular to say. */
export const PHASE_LINES: Record<Exclude<VoicePhase, 'idle'>, string> = {
  connecting: 'Getting the microphone ready',
  listening: 'Say something',
  hearing: 'Hearing you',
  thinking: 'Checking the board',
  speaking: 'Speak to interrupt',
}

const NOTHING_CHANGED = 'Nothing was changed.'

/** The heading over it: something went wrong, or it had simply finished. */
export function failureLabel(error: boolean): string {
  return error ? 'Voice is off' : 'Voice stopped'
}

/** What a session that ended by itself says. */
export function failureLine(failure: VoiceFailure): string {
  switch (failure.reason) {
    case 'microphone':
      return 'Cylist can’t use the microphone. Allow it in your browser’s site settings, then try again.'
    case 'unavailable':
      return 'Voice isn’t available right now. Try again in a minute.'
    case 'connection-lost':
      return 'Voice lost its connection.'
    case 'time-limit':
      return 'A session lasts an hour at most.'
    case 'silence':
      return 'Nobody spoke for 2 minutes.'
    case 'moved':
      return 'Voice is on in another tab now.'
    case 'meeting-live':
      return `The meeting ‘${failure.title}’ is still listening. Pause or end it first.`
  }
}

/** The one button under it, or null where pressing again would only fail again. */
export function failureAction(failure: VoiceFailure): string | null {
  switch (failure.reason) {
    case 'meeting-live':
      return null
    case 'microphone':
    case 'unavailable':
      return 'Try again'
    default:
      return 'Start again'
  }
}

/** Whether it went wrong, as opposed to having simply finished. */
export function isError(failure: VoiceFailure): boolean {
  return !['time-limit', 'silence', 'moved'].includes(failure.reason)
}

/**
 * What became of a change that was waiting when the session was cut off. Null
 * is not knowing: the answer could not be fetched either.
 */
export function settledLine(outcome: ProposalOutcome | null, proposal: Proposal | null): string {
  if (outcome === 'confirmed') return 'The change was made.'
  if (outcome !== null) return NOTHING_CHANGED
  return proposal?.cardRef
    ? `Open ${proposal.cardRef} to see whether the change was made.`
    : 'Check the board to see whether the card was created.'
}

/** The state of a meeting's microphone. The same words on its page and away from it. */
export const MEETING_LABELS: Record<Exclude<VoicePhase, 'idle' | 'speaking'>, string> = {
  connecting: 'Connecting',
  listening: 'Listening',
  hearing: 'Listening',
  thinking: 'Updating the board',
}

/** Why a meeting is paused, where nobody pressed Pause. */
export function meetingLostLine(reason: Exclude<MeetingPauseReason, 'pressed'>): string {
  return reason === 'connection_lost'
    ? 'Connection lost. Nothing is being heard.'
    : 'Listening stopped after an hour.'
}

/** Why a change was not made, when the server would not take the yes. */
export function refusedLine(error: unknown): string {
  return `${errorMessage(error)} ${NOTHING_CHANGED}`
}

/** Why the page stays where it is. */
export const FORM_OPEN = 'You have a form open. Save or close it, then ask again.'

/** Notices the brain may put in the bubble, by code. A code not here is ignored. */
export const NOTICES: Readonly<Record<string, string>> = {
  ending_soon: 'Voice stops in 5 minutes.',
  could_not_answer: 'Voice couldn’t do that. Try asking again.',
  form_open: FORM_OPEN,
}

/** What the confirming button says while its request is out. */
export const SAVING_LABELS: Record<ProposalKind, string> = {
  move: 'Moving…',
  comment: 'Commenting…',
  create_card: 'Creating…',
  unblock: 'Unblocking…',
  answer_agent: 'Sending…',
  run_agent: 'Starting…',
  run_workflow: 'Starting…',
  approve_step: 'Approving…',
}

export function askingLine(proposal: Proposal): string {
  return `Voice asks: ${proposal.summary}`
}

/** What a screen reader hears once a waiting change is settled. */
export function outcomeLine(proposal: Proposal, outcome: ProposalOutcome): string {
  if (outcome === 'cancelled') return NOTHING_CHANGED
  if (outcome === 'stale') return `That has changed since. ${NOTHING_CHANGED}`
  switch (proposal.kind) {
    case 'move':
      return `${proposal.cardRef} moved.`
    case 'comment':
      return `Comment added to ${proposal.cardRef}.`
    case 'create_card':
      return 'Card created.'
    case 'unblock':
      return `${proposal.cardRef} unblocked.`
    case 'answer_agent':
      return 'Answer sent.'
    case 'run_agent':
      return `Agent put on ${proposal.cardRef}.`
    case 'run_workflow':
      return `Workflow started on ${proposal.cardRef}.`
    case 'approve_step':
      return `Handover on ${proposal.cardRef} approved.`
  }
}
