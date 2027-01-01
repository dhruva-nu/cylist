/** The tree itself: a button for each node, and under the picked one what adds more. */

import { useEffect, useRef, type ReactNode } from 'react'
import styles from './LineupDialog.module.css'
import {
  NODE,
  addAfter,
  canSplit,
  place,
  splitAfter,
  type Sequence,
  type TreeNode,
} from './lineupTree'

const TOOL = 36

export function LineupTree({
  tree,
  picked,
  labelOf,
  onPick,
  onChange,
}: {
  tree: Sequence
  picked: number
  labelOf: (node: TreeNode) => string
  onPick: (id: number) => void
  /** The changed tree, and the node to pick in it. */
  onChange: (change: [Sequence, number]) => void
}) {
  const { nodes, lines, joins, width, height } = place(tree)
  const current = useRef<HTMLButtonElement>(null)
  const shown = useRef(picked)

  // A node just added may be out of sight, and the button that added it is gone.
  useEffect(() => {
    if (shown.current === picked) return
    shown.current = picked
    current.current?.focus({ preventScroll: true })
    current.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [picked])

  return (
    <div className={styles.canvas} role="group" aria-label="Steps">
      <div className={styles.tree} style={{ width, height }}>
        {lines.map((line, index) => (
          <span key={index} aria-hidden="true" className={styles.line} style={line} />
        ))}
        {nodes.map(({ node, left, top }) => (
          <button
            key={node.id}
            ref={node.id === picked ? current : undefined}
            type="button"
            className={`${styles.node} ${styles[node.kind] ?? ''}`}
            aria-pressed={node.id === picked}
            title={labelOf(node)}
            style={{ left, top, ...NODE }}
            onClick={() => onPick(node.id)}
          >
            {node.kind === 'start' || node.kind === 'blank' ? null : (
              <span aria-hidden="true" className={styles.mark} />
            )}
            <span className={styles.label}>{labelOf(node)}</span>
          </button>
        ))}
        {nodes
          .filter(({ node }) => node.id === picked)
          .map(({ node, left, top }) => {
            const middle = left + NODE.width / 2
            const under = { top: top + NODE.height + (60 - TOOL) / 2 }
            const split = canSplit(tree, node.id)
            return (
              <div key={node.id}>
                <Tool
                  label="Add a node after this"
                  style={{ ...under, left: split ? middle - TOOL - 4 : middle - TOOL / 2 }}
                  onClick={() => onChange(addAfter(tree, node.id))}
                >
                  <path d="M8 3v10M3 8h10" />
                </Tool>
                {split ? (
                  <Tool
                    label="Split into parallel nodes"
                    style={{ ...under, left: middle + 4 }}
                    onClick={() => onChange(splitAfter(tree, node.id))}
                  >
                    <path d="M8 2v4M3 14v-4a4 4 0 0 1 4-4h2a4 4 0 0 1 4 4v4" />
                  </Tool>
                ) : null}
              </div>
            )
          })}
        {joins.map(({ id, x, y }) => (
          <Tool
            key={id}
            label="Add a node for when all of these are done"
            style={{ left: x - TOOL / 2, top: y - TOOL / 2 }}
            onClick={() => onChange(addAfter(tree, id))}
          >
            <path d="M8 3v10M3 8h10" />
          </Tool>
        ))}
      </div>
    </div>
  )
}

function Tool({
  label,
  style,
  onClick,
  children,
}: {
  label: string
  style: { left: number; top: number }
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      className={styles.tool}
      aria-label={label}
      title={label}
      style={style}
      onClick={onClick}
    >
      <svg
        width="16"
        height="16"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        {children}
      </svg>
    </button>
  )
}
