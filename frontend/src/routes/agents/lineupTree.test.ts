import { describe, expect, it } from 'vitest'
import {
  NODE,
  addAfter,
  canSplit,
  emptyTree,
  nodesOf,
  place,
  splitAfter,
  without,
} from './lineupTree'

/** The same numbers every time, so that a failure can be had again. */
function dice(seed: number) {
  return (below: number) => {
    seed = (seed * 1103515245 + 12345) % 2147483648
    return Math.floor((seed / 2147483648) * below)
  }
}

describe('the lineup tree', () => {
  it('never draws one node over another, whatever is added and removed', () => {
    const roll = dice(7)
    let tree = emptyTree()
    for (let turn = 0; turn < 600; turn += 1) {
      const nodes = nodesOf(tree)
      const { id, kind } = nodes[roll(nodes.length)]!
      const what = nodes.length > 24 ? 2 : roll(3)
      if (what === 0) [tree] = addAfter(tree, id)
      if (what === 1 && canSplit(tree, id)) [tree] = splitAfter(tree, id)
      if (what === 2 && kind !== 'start') [tree] = without(tree, id)

      const drawn = place(tree)
      for (const [at, a] of drawn.nodes.entries()) {
        expect(a.left).toBeGreaterThanOrEqual(0)
        expect(a.left + NODE.width).toBeLessThanOrEqual(drawn.width)
        for (const b of drawn.nodes.slice(at + 1)) {
          const apart =
            Math.abs(a.left - b.left) >= NODE.width || Math.abs(a.top - b.top) >= NODE.height
          expect(apart).toBe(true)
        }
      }
    }
  })
})
