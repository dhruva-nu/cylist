import { Link } from '@tanstack/react-router'
import { ErrorBanner } from '../../components/ui'
import type { MeetingTrouble } from '../../voice/meeting'

/** Why this tab is not listening, and the way to whatever is in the way of it. */
export function MeetingTroubleBanner({ trouble }: { trouble: MeetingTrouble }) {
  const { line, inTheWay } = trouble
  return (
    <ErrorBanner>
      {line}
      {inTheWay ? (
        <>
          {' '}
          <Link
            to="/p/$projectKey/meetings/$meetingId"
            params={{ projectKey: inTheWay.project_key, meetingId: inTheWay.id }}
          >
            Go to that meeting
          </Link>
        </>
      ) : null}
    </ErrorBanner>
  )
}
