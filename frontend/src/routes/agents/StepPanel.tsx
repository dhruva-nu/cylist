/** What is inside one node: an agent, another lineup, or a person. */

import type { AgentWorkflow, TeamAgent } from '../../api/client'
import { leaves } from '../../components/lineupSteps'
import styles from './LineupDialog.module.css'
import { Pick, PickGroup } from './Pick'
import { beside, type Content, type Sequence, type TreeNode } from './lineupTree'

export function StepPanel({
  node,
  tree,
  agents,
  workflows,
  changesFiles,
  labelOf,
  onFill,
  onRemove,
}: {
  node: TreeNode
  tree: Sequence
  agents: readonly TeamAgent[]
  /** The ones that can go in this lineup. */
  workflows: readonly AgentWorkflow[]
  changesFiles: (node: TreeNode) => boolean
  labelOf: (node: TreeNode) => string
  onFill: (content: Content) => void
  onRemove: () => void
}) {
  const rivals = changesFiles(node)
    ? [...new Set(beside(tree, node.id).filter(changesFiles).map(labelOf))]
    : []
  return (
    <>
      <h3>What happens here?</h3>
      {node.kind === 'agent' ? (
        <textarea
          className={styles.note}
          aria-label="Note for this step"
          placeholder="Anything extra it should know for this step"
          maxLength={2000}
          value={node.note}
          onChange={(event) =>
            onFill({ kind: 'agent', agentId: node.agentId, note: event.target.value })
          }
        />
      ) : null}
      {rivals.length ? (
        <p className={styles.hint}>
          Takes turns with {rivals.join(', ')}: only one agent at a time may change files.
        </p>
      ) : null}
      <PickGroup title="Agent">
        {agents.map((agent) => (
          <Pick
            key={agent.id}
            on={node.kind === 'agent' && node.agentId === agent.id}
            onClick={() =>
              onFill({
                kind: 'agent',
                agentId: agent.id,
                note: node.kind === 'agent' ? node.note : '',
              })
            }
          >
            {agent.name}
          </Pick>
        ))}
      </PickGroup>
      {workflows.length ? (
        <PickGroup title="Another lineup">
          {workflows.map((workflow) => (
            <Pick
              key={workflow.id}
              on={node.kind === 'workflow' && node.workflowId === workflow.id}
              sub={leaves(workflow.steps)
                .map((step) => (step.kind === 'human' ? 'human check' : (step.name ?? '…')))
                .join(', ')}
              onClick={() => onFill({ kind: 'workflow', workflowId: workflow.id })}
            >
              {workflow.name}
            </Pick>
          ))}
        </PickGroup>
      ) : null}
      <PickGroup title="Person">
        <Pick on={node.kind === 'human'} onClick={() => onFill({ kind: 'human' })}>
          Human check
        </Pick>
      </PickGroup>
      <button type="button" className={styles.remove} onClick={onRemove}>
        Remove this node
      </button>
    </>
  )
}
