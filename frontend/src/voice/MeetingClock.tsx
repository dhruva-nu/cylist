import { useEffect, useState } from 'react'
import { clock } from '../routes/meetings/meetingText'
import styles from './MeetingClock.module.css'

/**
 * The time spent listening.
 *
 * Counted on from what the server last said, so that every reader's clock is
 * the server's; and by itself, so that nothing else is drawn again each second.
 */
export function MeetingClock({
  listenedMs,
  asOf,
  counting,
  running,
}: {
  listenedMs: number
  /** When the server said so, on this machine's clock. */
  asOf: number
  /** Whether the server's own clock was going when it said so. */
  counting: boolean
  /** Whether anybody is being heard. Cut off, it stands where it had got to. */
  running: boolean
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return
    const tick = () => setNow(Date.now())
    tick()
    const timer = setInterval(tick, 1000)
    return () => clearInterval(timer)
  }, [running, asOf])

  const since = counting ? Math.max(0, now - asOf) : 0
  return (
    <span className={styles.clock} role="timer" aria-label="Time spent listening">
      {clock(listenedMs + since)}
    </span>
  )
}
