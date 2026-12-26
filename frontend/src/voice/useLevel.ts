import { useEffect, useRef } from 'react'
import { useReducedMotion } from './reducedMotion'

/**
 * How long a level takes to close 55% of the gap to the last one read. A voice
 * jumps from syllable to syllable, and a light that did the same would flicker.
 */
const SETTLE_MS = 70

/**
 * Call `paint` every frame with a smoothed loudness, 0 to 1, while `active`.
 *
 * Painting goes straight to the element rather than through state: rendering
 * the tree sixty times a second to move nine bars would cost more than all the
 * rest of the page. With reduced motion nothing is ever called, and what stands
 * still instead is the stylesheet's.
 */
export function useLevel(
  active: boolean,
  read: () => number,
  paint: (level: number, seconds: number) => void,
): void {
  const reduced = useReducedMotion()
  const latest = useRef({ read, paint })
  useEffect(() => {
    latest.current = { read, paint }
  })

  useEffect(() => {
    if (!active || reduced) return
    let level = 0
    let before = performance.now()
    let frame = requestAnimationFrame(function step(now) {
      const heard = Math.min(1, Math.max(0, latest.current.read()))
      level = heard + (level - heard) * 0.45 ** (Math.max(0, now - before) / SETTLE_MS)
      before = now
      latest.current.paint(level, now / 1000)
      frame = requestAnimationFrame(step)
    })
    return () => cancelAnimationFrame(frame)
  }, [active, reduced])
}
