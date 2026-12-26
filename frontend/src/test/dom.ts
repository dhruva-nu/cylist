/**
 * What a component test needs of a browser that jsdom does not have.
 *
 * Imported by the tests that run under jsdom, and by nothing else.
 */

import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

/** Called with the element scrolled to as `this`: see `mock.contexts`. */
export const scrollIntoView = vi.fn<(options?: boolean | ScrollIntoViewOptions) => void>()

function memoryStorage(): Storage {
  const held = new Map<string, string>()
  return {
    get length() {
      return held.size
    },
    key: (index) => [...held.keys()][index] ?? null,
    getItem: (key) => held.get(key) ?? null,
    setItem: (key, value) => void held.set(key, value),
    removeItem: (key) => void held.delete(key),
    clear: () => held.clear(),
  }
}

beforeEach(() => {
  // jsdom lays nothing out, so every element answers "I take up no space" and
  // anything that asks (the dialog's focus trap skips what is not laid out)
  // finds nothing to focus. One box is enough to say "I am here".
  vi.spyOn(HTMLElement.prototype, 'getClientRects').mockImplementation(
    () => [{}] as unknown as DOMRectList,
  )
  scrollIntoView.mockClear()
  Element.prototype.scrollIntoView = scrollIntoView
  window.scrollTo = () => undefined
  // Node has a `localStorage` of its own now, which is undefined unless it is
  // given a file, and stands in front of jsdom's.
  Object.defineProperty(window, 'localStorage', { value: memoryStorage(), configurable: true })
  setReducedMotion(false)
  window.ResizeObserver = class implements ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

/** Answer every media query with `reduced`, which is the only one the app asks in script. */
export function setReducedMotion(reduced: boolean): void {
  window.matchMedia = (media) =>
    Object.assign(new EventTarget(), {
      media,
      matches: reduced,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
    })
}

/**
 * The page's own elements: the app's, and the overlay beside it that dialogs,
 * toasts and the live region are drawn in. Call before rendering anything that
 * uses `Overlay`.
 */
export function mountPage(): { app: HTMLElement; overlay: HTMLElement } {
  const app = document.createElement('div')
  app.id = 'root'
  const overlay = document.createElement('div')
  overlay.id = 'overlay'
  document.body.append(app, overlay)
  return { app, overlay }
}

/** A `WebSocket` that does what it is told by the test, and nothing else. */
export class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3

  readonly url: string
  readyState = 0
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  closed = false

  constructor(url: string) {
    this.url = url
    FakeWebSocket.instances.push(this)
  }

  /** The server says something. */
  receive(frame: unknown): void {
    this.readyState = FakeWebSocket.OPEN
    this.onmessage?.({ data: JSON.stringify(frame) })
  }

  /** The server hangs up, or the line drops. */
  drop(code = 1006): void {
    this.readyState = FakeWebSocket.CLOSED
    this.onclose?.({ code })
  }

  close(): void {
    this.closed = true
    this.readyState = FakeWebSocket.CLOSED
  }

  static install(): void {
    FakeWebSocket.instances = []
    vi.stubGlobal('WebSocket', FakeWebSocket)
  }

  static get latest(): FakeWebSocket {
    const socket = FakeWebSocket.instances.at(-1)
    if (!socket) throw new Error('No socket has been opened.')
    return socket
  }
}
