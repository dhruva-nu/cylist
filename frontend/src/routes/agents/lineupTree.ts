/**
 * The tree the lineup dialog edits: adding, splitting and removing nodes, where
 * each is drawn, and to and from what the API keeps. Nothing here is React's.
 *
 * It starts with one node that is not a step: how the lineup starts.
 */

import type { WorkflowStep, WorkflowStepInput } from '../../api/client'

interface Base {
  id: number
}
export type TreeNode = Base &
  (
    | { kind: 'start' | 'blank' | 'human' }
    | { kind: 'agent'; agentId: string; note: string }
    | { kind: 'workflow'; workflowId: string }
  )
export type Split = Base & { kind: 'parallel'; branches: Sequence[] }
export type Sequence = (TreeNode | Split)[]
export type Content =
  | { kind: 'human' }
  | { kind: 'agent'; agentId: string; note: string }
  | { kind: 'workflow'; workflowId: string }

export const MOST_BRANCHES = 6

// Only has to differ within a tree, and two trees are never mixed.
let last = 0
const nextId = () => ++last

const blank = (): TreeNode => ({ id: nextId(), kind: 'blank' })

export function emptyTree(): Sequence {
  return [{ id: nextId(), kind: 'start' }]
}

/** Every node but the splits themselves, in the order they are drawn. */
export function nodesOf(tree: Sequence): TreeNode[] {
  return tree.flatMap((node) =>
    node.kind === 'parallel' ? node.branches.flatMap(nodesOf) : [node],
  )
}

function spliced(all: Sequence, at: number, gone: number, ...added: Sequence): Sequence {
  return [...all.slice(0, at), ...added, ...all.slice(at + gone)]
}

/** The tree with `change` made to the one sequence that holds this node. */
function inSequence(
  tree: Sequence,
  id: number,
  change: (sequence: Sequence, at: number) => Sequence,
): Sequence {
  const at = tree.findIndex((node) => node.id === id)
  if (at >= 0) return change(tree, at)
  return tree.map((node) =>
    node.kind === 'parallel'
      ? { ...node, branches: node.branches.map((branch) => inSequence(branch, id, change)) }
      : node,
  )
}

/** An empty node after this one, and its id. After a split, for when all of it is done. */
export function addAfter(tree: Sequence, id: number): [Sequence, number] {
  const made = blank()
  return [inSequence(tree, id, (all, at) => spliced(all, at + 1, 0, made)), made.id]
}

/** Two branches after this node, or one more where there are some already. */
export function splitAfter(tree: Sequence, id: number): [Sequence, number] {
  const made = blank()
  const changed = inSequence(tree, id, (all, at) => {
    const next = all[at + 1]
    if (next?.kind === 'parallel')
      return spliced(all, at + 1, 1, { ...next, branches: [...next.branches, [made]] })
    const split: Split = { id: nextId(), kind: 'parallel', branches: [[made], [blank()]] }
    return spliced(all, at + 1, 0, split)
  })
  return [changed, made.id]
}

export function canSplit(tree: Sequence, id: number): boolean {
  let can = true
  inSequence(tree, id, (all, at) => {
    const next = all[at + 1]
    can = next?.kind !== 'parallel' || next.branches.length < MOST_BRANCHES
    return all
  })
  return can
}

export function fill(tree: Sequence, id: number, content: Content): Sequence {
  return inSequence(tree, id, (all, at) => spliced(all, at, 1, { id, ...content }))
}

/** Without this node, and the id of the one before it. A split left with one
 * branch is none. */
export function without(tree: Sequence, id: number): [Sequence, number] {
  const nodes = nodesOf(tree)
  const at = nodes.findIndex((node) => node.id === id)
  const left = tidy(inSequence(tree, id, (all, place) => spliced(all, place, 1)))
  return [left, nodes[Math.max(0, at - 1)]!.id]
}

function tidy(tree: Sequence): Sequence {
  return tree.flatMap((node) => {
    if (node.kind !== 'parallel') return [node]
    const branches = node.branches.map(tidy).filter((branch) => branch.length)
    return branches.length > 1 ? [{ ...node, branches }] : (branches[0] ?? [])
  })
}

/** The nodes that go on at the same time as this one. */
export function beside(tree: Sequence, id: number): TreeNode[] {
  return tree.flatMap((node) => {
    if (node.kind !== 'parallel') return []
    const own = node.branches.findIndex((branch) => nodesOf(branch).some((each) => each.id === id))
    if (own < 0) return []
    return node.branches.flatMap((branch, at) =>
      at === own ? beside(branch, id) : nodesOf(branch),
    )
  })
}

// --- The API's ---------------------------------------------------------------

export function toTree(steps: readonly WorkflowStep[]): Sequence {
  return [...emptyTree(), ...toSequence(steps)]
}

function toSequence(steps: readonly WorkflowStep[]): Sequence {
  return steps.map((step) => {
    const id = nextId()
    switch (step.kind) {
      case 'agent':
        return { id, kind: 'agent', agentId: step.agent_id ?? '', note: step.note ?? '' }
      case 'workflow':
        return { id, kind: 'workflow', workflowId: step.workflow_id ?? '' }
      case 'parallel':
        return { id, kind: 'parallel', branches: (step.branches ?? []).map(toSequence) }
      case 'human':
        return { id, kind: 'human' }
    }
  })
}

/** What to save. Empty nodes are not steps: see that there are none first. */
export function toSteps(tree: Sequence): WorkflowStepInput[] {
  return tree.flatMap((node): WorkflowStepInput[] => {
    switch (node.kind) {
      case 'start':
      case 'blank':
        return []
      case 'agent':
        return [{ kind: 'agent', agent_id: node.agentId, note: node.note.trim() || null }]
      case 'workflow':
        return [{ kind: 'workflow', workflow_id: node.workflowId }]
      case 'parallel':
        return [{ kind: 'parallel', branches: node.branches.map(toSteps) }]
      case 'human':
        return [{ kind: 'human' }]
    }
  })
}

// --- Where it all goes ---------------------------------------------------------

export const NODE = { width: 176, height: 48 }
const BETWEEN = 28
const DOWN = 60
const DROP = 24

interface Size {
  width: number
  height: number
}
export interface Placed {
  nodes: { node: TreeNode; left: number; top: number }[]
  lines: { left: number; top: number; width: number; height: number }[]
  /** Where branches come together with nothing after them yet. */
  joins: { id: number; x: number; y: number }[]
  width: number
  height: number
}

export function place(tree: Sequence): Placed {
  const { width, height } = sizeOf(tree)
  const out: Placed = { nodes: [], lines: [], joins: [], width, height: height + DOWN }
  put(tree, width / 2, 0, out)
  return out
}

function sizeOf(sequence: Sequence): Size {
  const sizes = sequence.map(boxOf)
  return {
    width: Math.max(NODE.width, ...sizes.map((size) => size.width)),
    height:
      sizes.reduce((sum, size) => sum + size.height, 0) + DOWN * Math.max(0, sizes.length - 1),
  }
}

function boxOf(node: TreeNode | Split): Size {
  if (node.kind !== 'parallel') return NODE
  const sizes = node.branches.map(sizeOf)
  return {
    width: sizes.reduce((sum, size) => sum + size.width, 0) + BETWEEN * (sizes.length - 1),
    height: DROP + Math.max(...sizes.map((size) => size.height)) + DOWN,
  }
}

function put(sequence: Sequence, centre: number, top: number, out: Placed) {
  const down = (x: number, from: number, to: number) =>
    out.lines.push({ left: x - 1, top: from, width: 2, height: to - from })
  let y = top
  sequence.forEach((node, index) => {
    if (index) {
      down(centre, y, y + DOWN)
      y += DOWN
    }
    const box = boxOf(node)
    if (node.kind !== 'parallel') {
      out.nodes.push({ node, left: centre - NODE.width / 2, top: y })
      y += box.height
      return
    }
    const end = y + box.height
    let left = centre - box.width / 2
    const middles = node.branches.map((branch) => {
      const size = sizeOf(branch)
      const middle = left + size.width / 2
      down(middle, y, y + DROP)
      put(branch, middle, y + DROP, out)
      down(middle, y + DROP + size.height, end)
      left += size.width + BETWEEN
      return middle
    })
    const first = middles[0]!
    const across = { left: first - 1, width: middles.at(-1)! - first + 2, height: 2 }
    out.lines.push({ ...across, top: y - 1 }, { ...across, top: end - 1 })
    const next = sequence[index + 1]
    if (!next || next.kind === 'parallel') out.joins.push({ id: node.id, x: centre, y: end })
    y = end
  })
}
