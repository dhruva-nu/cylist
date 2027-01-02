/**
 * One lineup, as a tree: what starts it at the top, and below it each agent,
 * check or other lineup, with branches that go on side by side.
 *
 * Click a node to say what is in it, in the panel beside the tree. The tree and
 * the panel each scroll by themselves, so neither takes the other away.
 */

import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import {
  api,
  type AgentTrigger,
  type AgentWorkflow,
  type BoardColumn,
  type TeamAgent,
  type Template,
  type WorkflowStep,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { affects, invalidates, useProjectServer } from '../../api/queries'
import { leaves } from '../../components/lineupSteps'
import { Modal } from '../../components/Modal'
import { ServerRefusal } from '../../components/ServerRefusal'
import { Button } from '../../components/ui'
import styles from './LineupDialog.module.css'
import { LineupTree } from './LineupTree'
import { StepPanel } from './StepPanel'
import { StartPanel, type Rule } from './StartPanel'
import { emptyTree, fill, nodesOf, toSteps, toTree, without, type TreeNode } from './lineupTree'

export interface Lineup {
  /** Its workflow's, or its trigger's where it is a lone agent's. */
  key: string
  name: string
  workflow: AgentWorkflow | null
  steps: WorkflowStep[]
  triggers: AgentTrigger[]
}

export interface Board {
  columns: BoardColumn[]
  templates: Template[]
}

export function LineupDialog({
  projectKey,
  lineup,
  agents,
  workflows,
  board,
  taken,
  announce,
  onClose,
}: {
  projectKey: string
  lineup: Lineup | null
  agents: TeamAgent[]
  workflows: AgentWorkflow[]
  board: Board
  /** Trigger names in use, which a new one has to avoid. */
  taken: string[]
  announce: (message: string) => void
  onClose: () => void
}) {
  const [name, setName] = useState(lineup?.name ?? '')
  const [tree, setTree] = useState(() => (lineup ? toTree(lineup.steps) : emptyTree()))
  const [picked, setPicked] = useState(tree[0]!.id)
  const [rules, setRules] = useState<Rule[]>(() => lineup?.triggers.map(ruleOf) ?? [])
  // Kept as it goes, so saving again after a refusal changes what was made rather than adding more.
  const [workflowId, setWorkflowId] = useState(lineup?.workflow?.id ?? null)

  const server = useProjectServer(projectKey)
  const hasServer = server.data?.enabled ?? false

  const nodes = nodesOf(tree)
  const here = nodes.find((node) => node.id === picked) ?? nodes[0]!
  const empty = nodes.filter((node) => node.kind === 'blank').length
  const missing = empty
    ? `${empty} empty`
    : nodes.length > 1 && !name.trim()
      ? 'Needs a name'
      : null

  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.teamAgents) },
    mutationFn: async () => {
      const input = { name: name.trim(), steps: toSteps(tree) }
      const workflow = workflowId
        ? await api.updateAgentWorkflow(workflowId, input)
        : await api.createAgentWorkflow(projectKey, input)
      setWorkflowId(workflow.id)

      const before = lineup?.triggers ?? []
      for (const trigger of before) {
        if (!rules.some((rule) => rule.id === trigger.id)) await api.deleteAgentTrigger(trigger.id)
      }
      const names = new Set(taken)
      for (const [index, rule] of rules.entries()) {
        const { id, ...fields } = rule
        const target = { workflow_id: workflow.id, agent_id: null }
        if (id) {
          const old = before.find((trigger) => trigger.id === id)
          // Saving a trigger makes its runs yours, so one left alone is left alone.
          if (old && old.workflow_id === workflow.id && same(ruleOf(old), rule)) continue
          await api.updateAgentTrigger(id, { ...fields, ...target })
        } else {
          const made = await api.createAgentTrigger(projectKey, {
            ...fields,
            ...target,
            name: unused(workflow.name, names),
          })
          names.add(made.name)
          setRules((now) => now.map((each, at) => (at === index ? { ...each, id: made.id } : each)))
        }
      }
      return workflow
    },
    onSuccess: (saved) => {
      announce(`${saved.name} saved.`)
      onClose()
    },
  })

  /** What a node says of itself in the tree. */
  function labelOf(node: TreeNode): string {
    switch (node.kind) {
      case 'start':
        return startLabel(rules, board.columns)
      case 'blank':
        return 'Empty'
      case 'human':
        return 'Human check'
      case 'agent':
        return agents.find((agent) => agent.id === node.agentId)?.name ?? 'Deleted agent'
      case 'workflow':
        return workflows.find((each) => each.id === node.workflowId)?.name ?? 'Deleted lineup'
    }
  }

  return (
    <Modal
      widest
      title={lineup ? `Edit ${lineup.name}` : 'New lineup'}
      heading={
        <input
          className={styles.name}
          aria-label="Name"
          value={name}
          maxLength={80}
          placeholder="Name this lineup"
          onChange={(event) => setName(event.target.value)}
        />
      }
      headerActions={
        <>
          <span className={styles.missing}>{missing}</span>
          <Button
            variant="go"
            disabled={save.isPending || missing !== null || nodes.length < 2}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
      footer={null}
      onClose={onClose}
    >
      <ServerRefusal projectKey={projectKey} error={save.error} />
      <div className={styles.panes}>
        <LineupTree
          tree={tree}
          picked={here.id}
          labelOf={labelOf}
          onPick={setPicked}
          onChange={([changed, id]) => {
            setTree(changed)
            setPicked(id)
          }}
        />
        <section className={styles.panel} aria-label="Inside this node" key={here.id}>
          {here.kind === 'start' ? (
            <StartPanel rules={rules} board={board} hasServer={hasServer} onChange={setRules} />
          ) : (
            <StepPanel
              node={here}
              tree={tree}
              agents={agents}
              workflows={workflows.filter((each) => !reaches(each, workflowId, workflows))}
              changesFiles={(node) => changesFiles(node, agents, workflows)}
              labelOf={labelOf}
              onFill={(content) => setTree(fill(tree, here.id, content))}
              onRemove={() => {
                const [left, before] = without(tree, here.id)
                setTree(left)
                setPicked(before)
              }}
            />
          )}
        </section>
      </div>
    </Modal>
  )
}

function startLabel(rules: readonly Rule[], columns: readonly BoardColumn[]): string {
  const reached = new Set(rules.map((rule) => rule.to_column_id))
  if (!reached.size) return 'Starts by hand'
  const first = columns.find((column) => reached.has(column.id))?.name ?? 'a column that is gone'
  return `Card reaches ${first}${reached.size > 1 ? ` +${reached.size - 1}` : ''}`
}

/** Whether a lineup is this one or has it somewhere inside, and so cannot go in it. */
function reaches(
  from: AgentWorkflow,
  target: string | null,
  workflows: readonly AgentWorkflow[],
): boolean {
  if (from.id === target) return true
  return leaves(from.steps).some((step) => {
    const inner = workflows.find((each) => each.id === step.workflow_id)
    return inner !== undefined && reaches(inner, target, workflows)
  })
}

/** Whether an agent here may change files. Only one such is on a card at a time. */
function changesFiles(
  node: { kind: string; agentId?: string; workflowId?: string },
  agents: readonly TeamAgent[],
  workflows: readonly AgentWorkflow[],
): boolean {
  if (node.kind === 'agent') {
    const abilities = agents.find((agent) => agent.id === node.agentId)?.abilities ?? []
    return abilities.includes('edit_files') || abilities.includes('run_commands')
  }
  const inner = workflows.find((each) => each.id === node.workflowId)
  return leaves(inner?.steps ?? []).some((step) =>
    changesFiles(
      { kind: step.kind, agentId: step.agent_id ?? '', workflowId: step.workflow_id ?? '' },
      agents,
      workflows,
    ),
  )
}

function ruleOf(trigger: AgentTrigger): Rule {
  const { id, enabled, to_column_id, needs_pr, template_id, place } = trigger
  return { id, enabled, to_column_id, needs_pr, template_id, place }
}

function same(a: Rule, b: Rule): boolean {
  return (
    a.enabled === b.enabled &&
    a.to_column_id === b.to_column_id &&
    a.needs_pr === b.needs_pr &&
    a.template_id === b.template_id &&
    a.place === b.place
  )
}

/** A trigger has to have a name of its own, though nobody here is shown it. */
function unused(name: string, taken: ReadonlySet<string>): string {
  let candidate = name
  for (let count = 2; taken.has(candidate); count += 1)
    candidate = `${name.slice(0, 70)} (${count})`
  return candidate
}
