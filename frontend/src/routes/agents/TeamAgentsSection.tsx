/** The agents anybody on the project can put on a card: listed, added and changed here. */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type TeamAgent } from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, queryKeys } from '../../api/queries'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import { AgentsLink } from '../../components/ServerRefusal'
import { usePermissions } from '../usePermissions'
import { abilitiesLine } from './abilities'
import agentStyles from './Agents.module.css'
import { Section } from './AgentsSection'
import { Row } from './Row'
import { TeamAgentDialog } from './TeamAgentDialog'

export function TeamAgents({
  projectKey,
  announce,
}: {
  projectKey: string
  announce: (message: string) => void
}) {
  const may = usePermissions(projectKey)
  /** The one open in the dialog: an agent, `new`, or none. */
  const [editing, setEditing] = useState<TeamAgent | 'new' | null>(null)
  const agents = useQuery({
    queryKey: queryKeys.teamAgents(projectKey),
    queryFn: ({ signal }) => api.listTeamAgents(projectKey, signal),
  })
  const remove = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: (agent: TeamAgent) => api.deleteTeamAgent(agent.id),
    onSuccess: (_gone, agent) => announce(`${agent.name} deleted.`),
  })

  return (
    <Section
      title="Team agents"
      blurb={
        <>
          Roles anybody here can put on a card. They run on the{' '}
          <AgentsLink projectKey={projectKey} part="server">
            server
          </AgentsLink>{' '}
          where it is turned on, or on your own machine: keep{' '}
          <code>cylist runner {projectKey}</code> open in the project&apos;s repository.
        </>
      }
      count={agents.data?.length}
      actions={
        may('agents') ? (
          <Button variant="go" onClick={() => setEditing('new')}>
            + Add an agent
          </Button>
        ) : null
      }
    >
      <ErrorNotice error={agents.error ?? remove.error} />
      {agents.isPending ? <EmptyState>Loading agents…</EmptyState> : null}
      {agents.data?.length === 0 ? (
        <EmptyState>No agents yet. Add one for each role your cards go through.</EmptyState>
      ) : null}
      {agents.data?.length ? (
        <div className={agentStyles.skills}>
          {agents.data.map((agent) => (
            <Row
              key={agent.id}
              name={agent.name}
              text={agent.instructions}
              meta={
                abilitiesLine(agent.abilities) +
                (agent.handover ? ` · hands over ${agent.handover}` : '')
              }
              editable={may('agents')}
              busy={remove.isPending}
              onEdit={() => setEditing(agent)}
              onDelete={() => remove.mutate(agent)}
            />
          ))}
        </div>
      ) : null}
      {editing ? (
        <TeamAgentDialog
          projectKey={projectKey}
          agent={editing === 'new' ? null : editing}
          announce={announce}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  )
}
