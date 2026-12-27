/** What the Agents page is split into, in the order its side list shows them. */

export const AGENT_PARTS = {
  sessions: 'Sessions',
  agents: 'Team agents',
  workflows: 'Workflows',
  triggers: 'Triggers',
  skills: 'Skills',
  connect: 'Connect',
} as const

export type AgentPart = keyof typeof AGENT_PARTS

export function isAgentPart(value: unknown): value is AgentPart {
  return typeof value === 'string' && Object.hasOwn(AGENT_PARTS, value)
}

/**
 * The address of one part. Sessions is what the page opens on, so it is the
 * plain address: one page should not have two.
 */
export function partSearch(part: AgentPart): { show?: AgentPart } {
  return part === 'sessions' ? {} : { show: part }
}
