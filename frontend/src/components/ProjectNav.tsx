/**
 * A project's areas, and the two places they are listed.
 *
 * The bar carries six tabs — Goals, Board, Docs, People, Agents, Meetings —
 * which are what somebody working a project moves between all day. The sidebar
 * carries every area: those six, and Roles, Hooks, Files and Vault, which are
 * places you go to fetch or settle something rather than places you work.
 * Meetings is in both only where voice is on. So the bar stays a
 * short row across the top of the page, and nothing is reachable only by
 * typing its address.
 *
 * Overview is in neither. It was a page of cards linking to the other areas,
 * and a list of them down the edge of every screen is that page without the
 * detour; its address sends you to the board — see `router.tsx`.
 *
 * The sidebar list is drawn in two shapes, because the sidebar is. Open, it is
 * a column of rows with a mark and a name each. Collapsed to its rail it is
 * the marks alone down a 46px column, named by their tooltips and to a screen
 * reader. Under 900px, where the rail is a strip across the top instead, it
 * draws nothing: ten names do not fit across a phone, and the six you use
 * most are in the bar's own row directly beneath it — see `.tabs` in the
 * stylesheet. The other four are one press of the handle away.
 *
 * Off a project there is nothing to navigate between, and neither draws
 * anything.
 */

import { Link, useLocation, useMatchRoute } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { useVoiceOn } from '../api/queries'
import styles from './ProjectNav.module.css'

const ICONS = {
  goals: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <circle cx="12" cy="12" r="8" />
      <circle cx="12" cy="12" r="4" />
      <circle cx="12" cy="12" r="1" fill="currentColor" />
    </svg>
  ),
  board: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <rect x="3" y="4" width="5" height="16" rx="1.5" />
      <rect x="10" y="4" width="5" height="10" rx="1.5" />
      <rect x="17" y="4" width="4" height="13" rx="1.5" />
    </svg>
  ),
  people: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <circle cx="9" cy="8" r="3.2" />
      <path d="M3.5 19a5.5 5.5 0 0 1 11 0" />
      <circle cx="17" cy="9" r="2.5" />
      <path d="M15.5 14.5A4.5 4.5 0 0 1 21 19" />
    </svg>
  ),
  roles: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M12 3 5 6v5c0 4.4 3 8.3 7 10 4-1.7 7-5.6 7-10V6z" />
      <path d="m9 12 2 2 4-4" />
    </svg>
  ),
  hooks: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M13 3 6 13h5l-1 8 7-10h-5z" />
    </svg>
  ),
  agents: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <rect x="4" y="7" width="16" height="12" rx="3" />
      <path d="M12 7V4" />
      <circle cx="9.5" cy="13" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="14.5" cy="13" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  ),
  docs: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M7 3h7l5 5v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z" />
      <path d="M14 3v5h5" />
      <path d="M8.5 13h7M8.5 16.5h5" />
    </svg>
  ),
  files: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </svg>
  ),
  vault: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <rect x="4" y="10" width="16" height="10" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3" />
      <circle cx="12" cy="15" r="1.3" />
    </svg>
  ),
  meetings: (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-6l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" />
      <path d="M8 9.5v2M12 8v5M16 9.5v2" />
    </svg>
  ),
}

/**
 * Every area, in the order the sidebar lists them. `inBar` marks the six the
 * bar carries too, in the same order, so the two lists never disagree about
 * which comes first.
 */
const AREAS = [
  { to: '/p/$projectKey/goals', name: 'Goals', icon: ICONS.goals, inBar: true },
  { to: '/p/$projectKey/board', name: 'Board', icon: ICONS.board, inBar: true },
  { to: '/p/$projectKey/docs', name: 'Docs', icon: ICONS.docs, inBar: true },
  { to: '/p/$projectKey/people', name: 'People', icon: ICONS.people, inBar: true },
  { to: '/p/$projectKey/roles', name: 'Roles', icon: ICONS.roles, inBar: false },
  { to: '/p/$projectKey/hooks', name: 'Hooks', icon: ICONS.hooks, inBar: false },
  { to: '/p/$projectKey/agents', name: 'Agents', icon: ICONS.agents, inBar: true },
  { to: '/p/$projectKey/files', name: 'Files', icon: ICONS.files, inBar: false },
  { to: '/p/$projectKey/vault', name: 'Vault', icon: ICONS.vault, inBar: false },
  { to: '/p/$projectKey/meetings', name: 'Meetings', icon: ICONS.meetings, inBar: true },
] as const

/**
 * The areas this deployment has. A meeting can be held only where voice is on;
 * where it is off, one that was held before still answers at its address.
 */
function useAreas() {
  const voiceOn = useVoiceOn()
  return AREAS.filter((area) => voiceOn || area.name !== 'Meetings')
}

/** The project the address is in, or null off a project. */
function useProjectKey(): string | null {
  const matchRoute = useMatchRoute()
  const match = matchRoute({ to: '/p/$projectKey', fuzzy: true })
  return match ? match.projectKey : null
}

/** The bar's tabs. */
export function ProjectTabs() {
  const projectKey = useProjectKey()
  const areas = useAreas()
  const row = useRef<HTMLElement>(null)
  const { pathname } = useLocation()

  // Six do not fit across a phone, and the one that is lit is the one to see.
  // The row alone is moved: `scrollIntoView` would take the page with it.
  useEffect(() => {
    const lit = row.current?.querySelector<HTMLElement>('[aria-current]')
    if (!row.current || !lit) return
    const { left, right } = row.current.getBoundingClientRect()
    const tab = lit.getBoundingClientRect()
    if (tab.right > right) row.current.scrollLeft += tab.right - right
    else if (tab.left < left) row.current.scrollLeft -= left - tab.left
  }, [pathname, areas.length])

  if (projectKey === null) return null

  return (
    <nav ref={row} className={styles.tabs} aria-label="Project">
      {areas
        .filter((area) => area.inBar)
        .map((area) => (
          <Link
            key={area.to}
            to={area.to}
            params={{ projectKey }}
            activeProps={{ className: styles.tabOn }}
          >
            {area.name}
          </Link>
        ))}
    </nav>
  )
}

/** Every area, as the sidebar lists them: rows in the panel, marks on the rail. */
export function ProjectNav({ rail = false }: { rail?: boolean }) {
  const projectKey = useProjectKey()
  const areas = useAreas()
  if (projectKey === null) return null

  return (
    <nav className={rail ? styles.rail : styles.panel} aria-label="Project areas">
      <ul className={styles.areas}>
        {areas.map((area) => (
          <li key={area.to}>
            <Link
              to={area.to}
              params={{ projectKey }}
              className={styles.area}
              activeProps={{ className: styles.on }}
              title={rail ? area.name : undefined}
            >
              <span className={styles.icon}>{area.icon}</span>
              <span className={styles.name}>{area.name}</span>
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}
