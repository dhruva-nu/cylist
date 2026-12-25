import { useEffect, useRef, useState } from 'react'
import { isLive, type VoicePhase } from './session'
import { useLevel } from './useLevel'
import styles from './VoiceGlow.module.css'

/** How long nobody has to speak before the light stops turning. */
const SETTLES_AFTER_MS = 10_000

/**
 * The light round the edge of the window while a microphone is live.
 *
 * It is a promise as much as a decoration: lit means heard, so it is dark
 * while connecting and goes out the moment the phase says the microphone has
 * stopped. Colour, depth and speed tell the phases apart, and the words that
 * say the same are beside whichever controls started it. That is why this is
 * hidden from a screen reader.
 *
 * Draw it in an `Overlay`, so that it lies over an open dialog.
 */
export function VoiceGlow({ phase, level }: { phase: VoicePhase; level: () => number }) {
  const loud = useRef<HTMLDivElement>(null)
  const follows = phase === 'hearing' || phase === 'speaking'
  const settled = useSettled(phase)

  useLevel(follows, level, (now) => {
    if (loud.current) loud.current.style.opacity = String(now)
  })
  useEffect(() => {
    const element = loud.current
    if (!follows && element) element.style.opacity = ''
  }, [follows])

  return (
    <div
      className={styles.glow}
      data-phase={isLive(phase) ? phase : 'dark'}
      data-settled={settled || undefined}
      aria-hidden="true"
    >
      <div className={styles.wash} />
      <div ref={loud} className={`${styles.wash} ${styles.loud}`} />
      <div className={styles.wide}>
        <div className={styles.ring} />
      </div>
      <div className={styles.thin}>
        <div className={styles.ring} />
      </div>
    </div>
  )
}

/** True once a session has done nothing but listen for a while: a meeting is an hour long. */
function useSettled(phase: VoicePhase): boolean {
  const [settled, setSettled] = useState(false)
  useEffect(() => {
    if (phase !== 'listening') return
    const timer = setTimeout(() => setSettled(true), SETTLES_AFTER_MS)
    return () => {
      clearTimeout(timer)
      setSettled(false)
    }
  }, [phase])
  return settled
}
