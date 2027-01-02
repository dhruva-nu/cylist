import { useEffect, useRef } from 'react'
import type { VoicePhase } from './session'
import { useLevel } from './useLevel'
import styles from './VoiceBars.module.css'

/** How tall each bar stands beside the others, so nine of them look like a voice. */
const SHAPE = [0.5, 0.8, 0.6, 1, 0.7, 0.9, 0.55, 0.85, 0.45]

/** The height the bars are drawn at, which the stylesheet scales down from. */
const FULL_PX = 22

/** Nine bars: moved by whoever is speaking, and by themselves while nobody is. */
export function VoiceBars({ phase, level }: { phase: VoicePhase; level: () => number }) {
  const row = useRef<HTMLSpanElement>(null)
  const follows = phase === 'hearing' || phase === 'speaking'

  useLevel(follows, level, (now, seconds) => {
    const bars = row.current?.children ?? []
    SHAPE.forEach((share, index) => {
      const sway = 0.6 + 0.4 * Math.sin(seconds * 14 + index * 1.7)
      const height = Math.min(FULL_PX, 5 + 18 * now * share * sway)
      const bar = bars[index]
      if (bar instanceof HTMLElement) bar.style.transform = `scaleY(${height / FULL_PX})`
    })
  })
  useEffect(() => {
    if (follows) return
    for (const bar of row.current?.children ?? []) {
      if (bar instanceof HTMLElement) bar.style.transform = ''
    }
  }, [follows])

  return (
    <span ref={row} className={styles.bars} data-phase={phase} aria-hidden="true">
      {SHAPE.map((_, index) => (
        <span key={index} style={{ animationDelay: `${index * 0.15}s` }} />
      ))}
    </span>
  )
}
