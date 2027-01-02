/** Where in the app each page the voice can go to is. */

import type { useNavigate } from '@tanstack/react-router'
import { EVERYONE } from '../routes/board/boardPeople'
import type { Destination } from './controller'

/**
 * A project's pages, by what the brain calls them. A name that is not here is
 * not followed, whatever it is.
 */
const AREAS = {
  meetings: '/p/$projectKey/meetings',
  goals: '/p/$projectKey/goals',
  docs: '/p/$projectKey/docs',
  files: '/p/$projectKey/files',
  vault: '/p/$projectKey/vault',
  people: '/p/$projectKey/people',
  roles: '/p/$projectKey/roles',
  hooks: '/p/$projectKey/hooks',
  agents: '/p/$projectKey/agents',
} as const

function isArea(name: string): name is keyof typeof AREAS {
  return Object.hasOwn(AREAS, name)
}

declare module '@tanstack/react-router' {
  interface HistoryState {
    /**
     * When the voice opened this board, if it did. The board then lets go of
     * the search and filters that are not in its address.
     */
    openedByVoice?: number
  }
}

/** Go there. Pushed, never replaced: Back is the way back to what was being looked at. */
export function go(navigate: ReturnType<typeof useNavigate>, target: Destination): void {
  switch (target.kind) {
    case 'board':
      void navigate({
        to: '/p/$projectKey/board',
        params: { projectKey: target.projectKey },
        // An answer about the board is about everybody's cards, and the board
        // opens on your own.
        search: {
          ...(target.status || target.board ? { who: EVERYONE } : {}),
          ...(target.status ? { status: target.status } : {}),
          ...(target.board ? { board: target.board } : {}),
        },
        state: { openedByVoice: Date.now() },
      })
      return
    case 'whole-board':
      void navigate({
        to: '/p/$projectKey/board',
        params: { projectKey: target.projectKey },
        // Still the board of the same template.
        search: ({ board }) => ({ who: EVERYONE, ...(board ? { board } : {}) }),
        state: { openedByVoice: Date.now() },
      })
      return
    case 'goal':
      void navigate({
        to: '/p/$projectKey/goals/$goalRef',
        params: { projectKey: target.ref.replace(/-G\d+$/, ''), goalRef: target.ref },
      })
      return
    case 'doc':
      void navigate({
        to: '/p/$projectKey/docs',
        params: { projectKey: target.projectKey },
        search: { doc: target.docId, ...(target.section ? { section: target.section } : {}) },
      })
      return
    case 'area':
      if (!isArea(target.area)) return
      void navigate({ to: AREAS[target.area], params: { projectKey: target.projectKey } })
  }
}
