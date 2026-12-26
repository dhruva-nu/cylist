import { useEffect, useState } from 'react'
import { ApiError } from '../../api/client'

/** How long a read may go on failing before it is worth saying. A few tries, on a bad line. */
const A_WHILE_MS = 15_000

/** Whether the server answered, and would answer the same if it were asked again. */
export function isRefusal(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status >= 400 &&
    error.status < 500 &&
    error.status !== 408 &&
    error.status !== 429
  )
}

/**
 * What to say about a read that keeps failing, or null.
 *
 * A read that fails is asked again within seconds, so a failure by itself is
 * nothing to tell anybody. A refusal is, at once: it is not asked again.
 */
export function useLastingError({
  error,
  errorUpdatedAt,
  dataUpdatedAt,
}: {
  error: Error | null
  errorUpdatedAt: number
  dataUpdatedAt: number
}): Error | null {
  // By when it last went well and not by `error`, which is empty while a read
  // that has never succeeded is being tried again.
  const failing = errorUpdatedAt > dataUpdatedAt
  const [lasting, setLasting] = useState(false)
  useEffect(() => {
    if (!failing) return
    const timer = setTimeout(() => setLasting(true), A_WHILE_MS)
    return () => {
      clearTimeout(timer)
      setLasting(false)
    }
  }, [failing])

  const [last, setLast] = useState(error)
  if (error !== null && error !== last) setLast(error)

  if (isRefusal(error)) return error
  return failing && lasting ? (error ?? last) : null
}
