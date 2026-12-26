import type { AgentAction, Task } from '../../api/client'

/** Every action an agent can be given, in the server's order, as the form words it. */
export const AGENT_ACTIONS: readonly { value: AgentAction; label: string; means: string }[] = [
  { value: 'read_files', label: 'Read files', means: 'Open and search the code it is run in.' },
  { value: 'edit_files', label: 'Edit files', means: 'Create and change files.' },
  {
    value: 'run_commands',
    label: 'Run commands',
    means: 'Use the shell and subagents. A shell can change files too.',
  },
  { value: 'browse_web', label: 'Browse the web', means: 'Search and read web pages.' },
  { value: 'comment', label: 'Comment', means: 'Write on a card’s timeline.' },
  {
    value: 'update_cards',
    label: 'Update cards',
    means: 'Edit, move and finish cards, and set their status.',
  },
  { value: 'create_cards', label: 'Create cards', means: 'Add cards, sub-tasks and goals.' },
  { value: 'write_docs', label: 'Write docs', means: 'Write docs and file links.' },
  {
    value: 'use_other_tools',
    label: 'Use other tools',
    means: 'Anything else connected on the machine that runs it.',
  },
]

/** The words for an agent's actions, in the form's order. */
export function actionLabels(actions: readonly AgentAction[]): string[] {
  return AGENT_ACTIONS.filter((action) => actions.includes(action.value)).map(
    (action) => action.label,
  )
}

/** The actions with one switched the other way, kept in the form's order. */
export function toggled(actions: readonly AgentAction[], action: AgentAction): AgentAction[] {
  return AGENT_ACTIONS.map((entry) => entry.value).filter((value) =>
    value === action ? !actions.includes(value) : actions.includes(value),
  )
}

type Assignable = Pick<Task, 'agent_id' | 'finished_at' | 'status'>

/** Whether a card is worth offering to this agent: still open, and not already its own. */
export function canTake(task: Assignable, agentId: string): boolean {
  return task.agent_id !== agentId && task.finished_at === null && task.status !== 'cancelled'
}

/**
 * What to type to have an agent work the card, or null for a sub-task: `cylist
 * run` puts a session on a card, and a sub-task is not one.
 */
export function runCommand(task: Pick<Task, 'reference' | 'parent_id'>): string | null {
  return task.parent_id === null ? `cylist run ${task.reference}` : null
}
