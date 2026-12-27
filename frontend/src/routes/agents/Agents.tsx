/**
 * Everything about agents on a project, a part at a time.
 *
 * Who is working now, the team's agents, the workflows and triggers that put
 * them on cards, the skills they work from, and connecting a machine. Each is
 * a list of its own that grows, so the page shows one and lists the rest down
 * its side; which one is in the address (`?show=`), so it can be linked to.
 *
 * Cylist is meant to be driven by an agent as readily as by a person — the
 * MCP server and the CLI already expose the whole surface — but an agent
 * pointed at a board still had to be told what it could do by whoever was
 * holding it. These are how it is told once:
 *
 * **Skills** are what you upload: the procedures somebody has written down
 * for this project. Uploads work as the file store's do, and share its blob
 * store, with one difference — a name that already exists is *replaced*
 * rather than refused, because the name is the skill and uploading it again
 * means you have a newer version of it.
 *
 * A skill is usually more than one file, so there are two buttons rather than
 * one. *Upload a skill* takes files and makes a skill of each, which is right
 * for a page of markdown. *Upload a folder* takes a directory and makes **one**
 * skill of the whole of it — the `SKILL.md` and every script, reference and
 * asset beside it — because splitting that into a skill per file would lose
 * the only thing that made it a folder.
 *
 * What an agent learns goes the other way, into the project's **Docs**: a line
 * on the `learned.md` of whichever topic it belongs to. That used to be a
 * scratchpad on this page; it moved so that what agents learn sits beside
 * everything else written about the project, and is handed to the next agent
 * with the rest of the docs its card needs.
 *
 * A project's screen rather than the platform's, because that is where an
 * agent's authority is decided: a token is scoped per project, so what an
 * agent may do on one board is not what it may do on the next.
 */

import { useParams, useSearch } from '@tanstack/react-router'
import { PageHead } from '../../components/Shell'
import { useAnnouncer } from '../../components/ui'
import { AgentsNav } from './AgentsNav'
import styles from './AgentsNav.module.css'
import { AgentTriggers } from './AgentTriggersSection'
import { AgentWorkflows } from './AgentWorkflowsSection'
import { Connect } from './ConnectSection'
import { isAgentPart, type AgentPart } from '../../components/agentParts'
import { Sessions } from './SessionsSection'
import { Skills } from './SkillsSection'
import { TeamAgents } from './TeamAgentsSection'

export function Agents() {
  const { projectKey } = useParams({ from: '/p/$projectKey/agents' })
  const search = useSearch({ from: '/p/$projectKey/agents' })
  // Checked here as well as in the route: the router hands on what the address
  // said even where the route's own check dropped it.
  const show = isAgentPart(search.show) ? search.show : 'sessions'

  return (
    <>
      <PageHead title="Agents" />
      <div className={styles.layout}>
        <AgentsNav projectKey={projectKey} showing={show} />
        <Part part={show} projectKey={projectKey} />
      </div>
    </>
  )
}

function Part({ part, projectKey }: { part: AgentPart; projectKey: string }) {
  const { announce } = useAnnouncer()
  switch (part) {
    case 'sessions':
      return <Sessions projectKey={projectKey} />
    case 'agents':
      return <TeamAgents projectKey={projectKey} announce={announce} />
    case 'workflows':
      return <AgentWorkflows projectKey={projectKey} announce={announce} />
    case 'triggers':
      return <AgentTriggers projectKey={projectKey} announce={announce} />
    case 'skills':
      return <Skills projectKey={projectKey} announce={announce} />
    case 'connect':
      return <Connect announce={announce} />
  }
}
