/**
 * Reading something again because it has changed, without giving up on the read
 * that is already on its way.
 *
 * `invalidateQueries` cancels that one and starts over. Told of a change more
 * often than a slow line can answer, it would start over for ever and nothing
 * would arrive. So the running read is let finish, and whatever was told of
 * meanwhile is one more read after it, however often it was told.
 */

import {
  isCancelledError,
  type Query,
  type QueryClient,
  type QueryKey,
} from '@tanstack/react-query'

const waiting = new WeakMap<Query, Promise<void>>()

/** Resolves when everything on screen under `queryKey` has been read since this was called. */
export async function readAgain(queryClient: QueryClient, queryKey: QueryKey): Promise<void> {
  const under = queryClient.getQueryCache().findAll({ queryKey })
  await Promise.all(under.map((query) => readOnceMore(queryClient, query)))
}

function readOnceMore(queryClient: QueryClient, query: Query): Promise<void> {
  const read = () =>
    queryClient.invalidateQueries(
      { queryKey: query.queryKey, exact: true },
      { cancelRefetch: false },
    )
  if (query.state.fetchStatus === 'idle' || query.promise === undefined) return read()

  const already = waiting.get(query)
  if (already) return already
  const next = query.promise
    .then(
      () => true,
      // One that failed is asked again by whoever is showing it, at a pace of
      // its own. One that was called off did not fail.
      (error: unknown) => isCancelledError(error),
    )
    .then((onward) => {
      waiting.delete(query)
      return onward ? read() : undefined
    })
  waiting.set(query, next)
  return next
}
