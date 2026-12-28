import { useState } from 'react'
import { useTasks } from '../../api/queries'
import type { AgentPresence, Task } from '../../api/client'
import { OpenCard } from '../../components/OpenCard'
import { EmptyState, ErrorNotice } from '../../components/ui'
import { voiceTarget } from '../../voice/targets'
import { agentBusy, isAnswerable, needsYou, openState, promptLine } from '../agentState'
import { useViewerId } from '../useViewerId'
import { Section } from './AgentsSection'
import styles from './SessionsSection.module.css'

type CardWithAgent = Task & { agent_session: AgentPresence }

/** Not one that has finished: a card goes on showing that, but nobody is on it. */
export function hasAgentOn(task: Task): task is CardWithAgent {
  return needsYou(task) || agentBusy(task)
}

/**
 * Who is working on what, right now.
 *
 * Read off the board's own cards, which its socket keeps current, so this and
 * the marks on the board cannot disagree. It also reaches as far as the board
 * does: a card that has to be asked for at the foot of a long column is not
 * here either.
 */
export function Sessions({ projectKey }: { projectKey: string }) {
  const board = useTasks(projectKey)
  const viewerId = useViewerId()
  const [openRef, setOpenRef] = useState<string | null>(null)
  const working = board.data?.tasks.filter(hasAgentOn)

  return (
    <Section
      title="Sessions"
      blurb="Agents working on cards in this project, right now."
      {...(working ? { count: working.length } : {})}
    >
      <ErrorNotice error={board.error} />
      {board.isPending ? <EmptyState>Loading sessions…</EmptyState> : null}
      {working?.length === 0 ? <EmptyState>No agents are working right now.</EmptyState> : null}
      {working?.length ? (
        <ul className={styles.sessions}>
          {working.map((task) => (
            <li key={task.id}>
              <SessionRow task={task} viewerId={viewerId} onOpen={setOpenRef} />
            </li>
          ))}
        </ul>
      ) : null}

      {openRef ? (
        <OpenCard
          projectKey={projectKey}
          reference={openRef}
          onOpen={setOpenRef}
          onClose={() => setOpenRef(null)}
        />
      ) : null}
    </Section>
  )
}

function SessionRow({
  task,
  viewerId,
  onOpen,
}: {
  task: CardWithAgent
  viewerId: string | null
  onOpen: (reference: string) => void
}) {
  const { agent_session: agent, reference, title } = task
  const { tone, label } = openState(agent)
  const doing = isAnswerable(agent.prompt) ? promptLine(agent.prompt, viewerId) : agent.note
  const detail = [agent.count > 1 ? `${agent.count} agents` : null, doing]
    .filter(Boolean)
    .join(' · ')

  return (
    <button
      type="button"
      className={`${styles.session} ${tone === 'working' ? styles.working : styles.waiting}`}
      onClick={() => onOpen(reference)}
      {...voiceTarget(`session:${reference}`, `card:${reference}`)}
    >
      <span className={styles.dot} aria-hidden="true" />
      <span className={styles.reference}>{reference}</span>
      <span className={styles.what}>
        <span className={styles.title}>{title}</span>
        {detail ? <span className={styles.detail}>{detail}</span> : null}
      </span>
      <span className={styles.state}>{label}</span>
    </button>
  )
}
