/**
 * What the voice brain may ask the page to do, read defensively.
 *
 * The brain decides; the page does it, as whoever is signed in. So everything
 * the brain sends is checked here before anything happens: an address must be
 * one of ours, a card must look like a card. Anything else is refused and
 * reported back, never guessed at.
 *
 * No voice vendor in here — `useVoice.ts` is the only file that knows one.
 */

/** One command from the brain, as it arrived on the wire. */
export interface WireCommand {
  command: string
  payload?: unknown
}

export type VoiceCommand =
  | { kind: 'navigate'; pathname: string; search: Record<string, string> }
  | { kind: 'open_card'; projectKey: string; reference: string }

const PROJECT_KEY = /^[A-Z][A-Z0-9]{1,5}$/
const CARD_REFERENCE = /^([A-Z][A-Z0-9]{1,5})-\d+(?:-\d+)?$/

function field(payload: unknown, name: string): string | null {
  if (typeof payload !== 'object' || payload === null) return null
  const value = (payload as Record<string, unknown>)[name]
  return typeof value === 'string' ? value : null
}

/**
 * An address inside Cylist, split into its path and its query; or null for
 * anything that would leave the app — another origin, a protocol-relative
 * `//host`, a `javascript:` URL — or reach the vault.
 */
export function internalAddress(
  path: string,
): { pathname: string; search: Record<string, string> } | null {
  if (!path.startsWith('/') || path.startsWith('//') || path.startsWith('/\\')) return null
  let url: URL
  try {
    url = new URL(path, 'https://cylist.invalid')
  } catch {
    return null
  }
  if (url.origin !== 'https://cylist.invalid') return null
  // Nothing about the vault, ever: voice does not open it even when asked.
  if (/^\/p\/[^/]+\/vault(?:\/|$)/i.test(url.pathname)) return null
  return { pathname: url.pathname, search: Object.fromEntries(url.searchParams) }
}

/** The brain's command as something the page can do, or null to refuse it. */
export function readCommand(data: WireCommand): VoiceCommand | null {
  switch (data.command) {
    case 'navigate': {
      const path = field(data.payload, 'path')
      const address = path === null ? null : internalAddress(path)
      return address ? { kind: 'navigate', ...address } : null
    }
    case 'open_card': {
      const projectKey = field(data.payload, 'project')
      const reference = field(data.payload, 'reference')
      if (projectKey === null || reference === null) return null
      const match = CARD_REFERENCE.exec(reference)
      if (!PROJECT_KEY.test(projectKey) || match?.[1] !== projectKey) return null
      return { kind: 'open_card', projectKey, reference }
    }
    default:
      return null
  }
}
