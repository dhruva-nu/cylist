import type { AgentAbility } from '../../api/client'

/** What an agent may be allowed, in the words the dialog and the list use. */
export const ABILITIES: { value: AgentAbility; label: string; note: string }[] = [
  { value: 'edit_files', label: 'Edit files', note: "in the card's own worktree" },
  {
    value: 'run_commands',
    label: 'Run commands',
    note: 'approved on the card, unless they only read',
  },
  { value: 'move_cards', label: 'Move cards', note: 'and change their status' },
]

/** "Edit files, run commands", or "Read only". */
export function abilitiesLine(abilities: readonly AgentAbility[]): string {
  const words = ABILITIES.filter((each) => abilities.includes(each.value)).map((each) => each.label)
  if (!words.length) return 'Read only'
  return words.map((word, index) => (index ? word.toLowerCase() : word)).join(', ')
}
