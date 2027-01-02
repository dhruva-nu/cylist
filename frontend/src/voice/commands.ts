/**
 * What the brain may ask of the page, checked before anything acts on it.
 *
 * A command is written by a language model's tool call on the far side of
 * somebody else's network, so it is treated as input: every field is checked,
 * and a command this page does not know, or one with a field missing, is
 * dropped rather than half obeyed. None of them can write anything: the most
 * a forged one could do is show the wrong card.
 */

import type { TaskStatus } from '../api/client'
import { isStatus } from '../components/taskLabels'

/** A change waiting for a yes, and what each one is. */
export type ProposalKind =
  | 'move'
  | 'comment'
  | 'create_card'
  | 'unblock'
  | 'answer_agent'
  | 'run_agent'
  | 'run_workflow'
  | 'approve_step'

/** How a waiting change ended. `stale`: what was read back had stopped being true. */
export type ProposalOutcome = 'confirmed' | 'cancelled' | 'stale'

/** One field a change would write: "Column, Review, Done". */
export interface ProposedField {
  label: string
  /** What it says now, where it says anything. */
  from: string | null
  to: string
}

export type OpenTarget =
  | { kind: 'card'; ref: string }
  | { kind: 'goal'; ref: string }
  /**
   * With a status, only the cards that have it. `board` is which of the
   * project's boards, `general` or a template's id, with everybody's cards on
   * it; without one, whichever was looked at last.
   */
  | { kind: 'board'; projectKey: string; status: TaskStatus | null; board: string | null }
  | { kind: 'area'; projectKey: string; area: string }
  | { kind: 'today'; projectKey: string }
  /** Null is today. */
  | { kind: 'report'; projectKey: string; day: string | null }
  /** One of the project's docs, by id, at the section with that heading if it says one. */
  | { kind: 'doc'; projectKey: string; docId: string; section: string | null }

export interface Proposal {
  id: string
  kind: ProposalKind
  /** The card it is about. Null for a card that does not exist yet. */
  cardRef: string | null
  /** What follows "Voice asks:", as in "move CYLIST-195 to Done?". */
  summary: string
  confirmLabel: string
  fields: readonly ProposedField[]
}

export type VoiceCommand =
  | { type: 'open'; open: OpenTarget }
  | { type: 'look'; target: string; label: string }
  | { type: 'clear_look' }
  | { type: 'lookup'; label: string }
  | { type: 'propose'; proposal: Proposal }
  | { type: 'proposal_closed'; proposalId: string; outcome: ProposalOutcome }
  | { type: 'notice'; code: string }

type Fields = Record<string, unknown>

/** The longest a word from the brain may be. A comment is the longest thing it sends. */
const MAX_TEXT = 10_000

function isFields(value: unknown): value is Fields {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function textIn(fields: Fields, name: string): string | null {
  const value = fields[name]
  if (typeof value !== 'string') return null
  const text = value.trim()
  return text !== '' && text.length <= MAX_TEXT ? text : null
}

const PROPOSAL_KINDS: readonly ProposalKind[] = [
  'move',
  'comment',
  'create_card',
  'unblock',
  'answer_agent',
  'run_agent',
  'run_workflow',
  'approve_step',
]
const OUTCOMES: readonly ProposalOutcome[] = ['confirmed', 'cancelled', 'stale']

const DOC_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

function openIn(fields: Fields): OpenTarget | null {
  const ref = textIn(fields, 'ref')
  const projectKey = textIn(fields, 'project_key')
  const area = textIn(fields, 'area')
  switch (fields.kind) {
    case 'card':
    case 'goal':
      return ref ? { kind: fields.kind, ref } : null
    case 'board':
      return projectKey
        ? {
            kind: 'board',
            projectKey,
            status: isStatus(fields.status) ? fields.status : null,
            board: textIn(fields, 'board'),
          }
        : null
    case 'area':
      return projectKey && area ? { kind: 'area', projectKey, area } : null
    case 'today':
      return projectKey ? { kind: 'today', projectKey } : null
    case 'report': {
      const day = textIn(fields, 'day')
      if (!projectKey || (day !== null && !/^\d{4}-\d{2}-\d{2}$/.test(day))) return null
      return { kind: 'report', projectKey, day }
    }
    case 'doc':
      return projectKey && ref && DOC_ID.test(ref)
        ? { kind: 'doc', projectKey, docId: ref, section: textIn(fields, 'section') }
        : null
    default:
      return null
  }
}

/** Null when any of it cannot be read: showing part of a change is showing the wrong change. */
function proposedFieldsIn(value: unknown): readonly ProposedField[] | null {
  if (value === undefined || value === null) return []
  if (!Array.isArray(value)) return null
  const read: ProposedField[] = []
  for (const entry of value) {
    if (!isFields(entry)) return null
    const label = textIn(entry, 'label')
    const to = textIn(entry, 'to')
    if (!label || !to) return null
    read.push({ label, from: textIn(entry, 'from'), to })
  }
  return read
}

function proposalIn(fields: Fields): Proposal | null {
  const id = textIn(fields, 'proposal_id')
  const kind = PROPOSAL_KINDS.find((known) => known === fields.kind)
  const summary = textIn(fields, 'summary')
  const confirmLabel = textIn(fields, 'confirm_label')
  const cardRef = textIn(fields, 'card_ref')
  const proposed = proposedFieldsIn(fields.fields)
  if (!id || !kind || !summary || !confirmLabel || !proposed) return null
  // Everything but a new card is about a card, and has to say which.
  if (kind !== 'create_card' && !cardRef) return null
  return {
    id,
    kind,
    cardRef: kind === 'create_card' ? null : cardRef,
    summary,
    confirmLabel,
    fields: proposed,
  }
}

/** The command in `raw`, or null for anything that is not one this page knows. */
export function parseCommand(raw: unknown): VoiceCommand | null {
  if (!isFields(raw)) return null
  switch (raw.type) {
    case 'open': {
      const open = openIn(raw)
      return open && { type: 'open', open }
    }
    case 'look': {
      const target = textIn(raw, 'target')
      const label = textIn(raw, 'label')
      return target && label ? { type: 'look', target, label } : null
    }
    case 'clear_look':
      return { type: 'clear_look' }
    case 'lookup': {
      const label = textIn(raw, 'label')
      return label ? { type: 'lookup', label } : null
    }
    case 'propose': {
      const proposal = proposalIn(raw)
      return proposal && { type: 'propose', proposal }
    }
    case 'proposal_closed': {
      const proposalId = textIn(raw, 'proposal_id')
      const outcome = OUTCOMES.find((known) => known === raw.outcome)
      return proposalId && outcome ? { type: 'proposal_closed', proposalId, outcome } : null
    }
    case 'notice': {
      const code = textIn(raw, 'code')
      return code ? { type: 'notice', code } : null
    }
    default:
      return null
  }
}
