/** Reading a lineup's tree, whether saved or on a card. */

import type { FlowStep, RowStep, WorkflowStep } from '../api/client'

interface Tree<Step> {
  kind: string
  branches: Step[][] | null
}

/** Every agent, check and lineup in it, in the order they are drawn. */
export function leaves<Step extends Tree<Step>>(steps: readonly Step[]): Step[] {
  return steps.flatMap((step) => (step.branches ? step.branches.flatMap(leaves) : [step]))
}

/** A plain row of agents with at most a check between two, as the card's own row
 * builds them, or null where there is more to it than that. */
export function asRow(steps: readonly WorkflowStep[]): RowStep[] | null {
  const row: RowStep[] = []
  for (const [index, step] of steps.entries()) {
    if (step.kind === 'agent' && step.agent_id && !step.note) {
      row.push({ agent_id: step.agent_id, approve: false })
      continue
    }
    const before = row.at(-1)
    if (step.kind !== 'human' || !before || before.approve || index === steps.length - 1)
      return null
    before.approve = true
  }
  return row
}

/** The agents just before a check, which it can be sent back to, and just after. */
export function around(
  steps: readonly FlowStep[],
  check: FlowStep,
): { before: FlowStep[]; after: FlowStep[] } {
  const at = steps.indexOf(check)
  if (at >= 0)
    return {
      before: ends([...steps.slice(0, at)].reverse(), true),
      after: ends(steps.slice(at + 1)),
    }
  for (const branch of steps.flatMap((step) => step.branches ?? [])) {
    if (leaves(branch).includes(check)) return around(branch, check)
  }
  return { before: [], after: [] }
}

/** The first agent met, or that of every branch. Steps before a check come reversed. */
function ends(steps: readonly FlowStep[], reversed = false): FlowStep[] {
  const met = steps.find((step) => step.kind !== 'human')
  if (!met) return []
  if (!met.branches) return [met]
  return met.branches.flatMap((branch) => ends(reversed ? [...branch].reverse() : branch, reversed))
}

/** "UX", "UX and Coding", "PM, UX and Coding". */
export function listed(steps: readonly { name: string | null }[]): string {
  const names = steps.map((step) => step.name ?? 'a deleted agent')
  return names.length < 2
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}
