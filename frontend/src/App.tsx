/**
 * The authentication gate.
 *
 * Everything behind a session lives in the router; `/me` decides whether the
 * router or the sign-in screen is mounted, so no route needs its own guard.
 *
 * `/invite/<token>` (under the base path, if there is one) is read here rather than in the router, and read before
 * `/me` is even asked. It is the one address that means something to somebody
 * who has no session and is not trying to sign in — sending them to a sign-in
 * screen for a password they have not chosen yet would be a dead end — and
 * putting it in the router would mean mounting the router for a visitor the
 * gate exists to keep out.
 *
 * `/featureflag` is read here too, ahead of the gate: its door is not the app's.
 */

import { RouterProvider } from '@tanstack/react-router'
import { lazy, Suspense } from 'react'
import { stripBase } from './api/basePath'
import { ApiError } from './api/client'
import { useIdentity } from './api/queries'
import { AcceptInvite } from './routes/AcceptInvite'
import { SignIn } from './routes/SignIn'
import { router } from './router'
import { EmptyState, ErrorBanner } from './components/ui'

const INVITE_PATH = /^\/invite\/([^/?#]+)/

/** The invitation token in the address bar, if that is where we are. */
export function inviteTokenIn(pathname: string): string | null {
  const matched = INVITE_PATH.exec(pathname)
  return matched ? decodeURIComponent(matched[1]!) : null
}

const FeatureFlagPage = lazy(async () => ({
  default: (await import('./routes/flags/FeatureFlagPage')).FeatureFlagPage,
}))

export function App() {
  // `/featureflag` has a password and a session of its own, so it is drawn
  // without asking who is signed in to Cylist (CYLIST-219).
  if (/^\/featureflag\/?$/.test(stripBase(window.location.pathname))) {
    return (
      <Suspense fallback={<EmptyState>Loading…</EmptyState>}>
        <FeatureFlagPage />
      </Suspense>
    )
  }
  return <Gate />
}

function Gate() {
  const invitation = inviteTokenIn(stripBase(window.location.pathname))

  const identity = useIdentity()

  if (invitation) return <AcceptInvite token={invitation} />

  if (identity.isPending) return <EmptyState>Loading…</EmptyState>

  if (identity.error instanceof ApiError && identity.error.isUnauthenticated) {
    return <SignIn />
  }

  if (identity.error) return <ErrorBanner>{identity.error.message}</ErrorBanner>

  return <RouterProvider router={router} />
}
