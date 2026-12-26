// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SCRIM_ATTRIBUTE } from '../components/modalInert'
import { mountPage, scrollIntoView, setReducedMotion } from '../test/dom'
import { GRACE_MS, LOOKING_ATTRIBUTE, highlight } from './highlight'
import { voiceTarget } from './targets'

let app: HTMLElement
let overlay: HTMLElement
let stop: () => void = () => undefined
const onDrawn = vi.fn()

function draw(host: HTMLElement, ...names: string[]): HTMLElement {
  const element = document.createElement('div')
  for (const [name, value] of Object.entries(voiceTarget(...names))) {
    element.setAttribute(name, value ?? '')
  }
  host.append(element)
  return element
}

function dialog(): HTMLElement {
  const scrim = document.createElement('div')
  scrim.setAttribute(SCRIM_ATTRIBUTE, '')
  overlay.append(scrim)
  return scrim
}

const lookAt = (target: string, mayScroll = true) => {
  stop = highlight(target, { mayScroll: () => mayScroll, onDrawn })
}
const lit = () => [...document.querySelectorAll(`[${LOOKING_ATTRIBUTE}]`)]
const scrolled = () => scrollIntoView.mock.contexts
/** A MutationObserver answers in a microtask. */
const noticed = () => Promise.resolve()

beforeEach(() => {
  ;({ app, overlay } = mountPage())
  onDrawn.mockReset()
})

afterEach(() => {
  stop()
  vi.useRealTimers()
})

describe('highlight', () => {
  it('outlines what is looked at, scrolls to it, and takes it all off again', () => {
    const card = draw(app, 'card:ATL-41')
    draw(app, 'card:ATL-4')

    lookAt('card:ATL-41')
    expect(lit()).toEqual([card])
    expect(scrolled()).toEqual([card])

    stop()
    expect(lit()).toEqual([])
  })

  it('finds an element by any of its names', () => {
    const row = draw(app, 'report:ATL-41', 'card:ATL-41')

    lookAt('report:ATL-41')

    expect(lit()).toEqual([row])
  })

  it('outlines what is drawn later, as in a dialog that was still loading', async () => {
    lookAt('check:7')
    expect(lit()).toEqual([])

    const item = draw(dialog(), 'check:7')
    await noticed()

    expect(lit()).toEqual([item])
    expect(scrolled()).toEqual([item])
  })

  it('follows a name to another element, as when a row is reused', async () => {
    const row = draw(app, 'check:7')
    lookAt('check:7')

    row.setAttribute('data-voice-target', 'check:8')
    await noticed()

    expect(lit()).toEqual([])
  })

  it('outlines every drawing and scrolls only the one in the innermost dialog', () => {
    const behind = draw(app, 'card:ATL-41')
    const outer = draw(dialog(), 'card:ATL-41')
    const inner = draw(dialog(), 'card:ATL-41')

    lookAt('card:ATL-41')

    expect(lit()).toEqual([behind, outer, inner])
    expect(scrolled()).toEqual([inner])
  })

  it('scrolls nothing behind a dialog that does not hold it', () => {
    draw(app, 'card:ATL-41')
    dialog()

    lookAt('card:ATL-41')

    expect(scrolled()).toEqual([])
  })

  it('leaves the page where it is once the person has taken it over', () => {
    const card = draw(app, 'card:ATL-41')

    lookAt('card:ATL-41', false)

    expect(lit()).toEqual([card])
    expect(scrolled()).toEqual([])
  })

  it('never moves the keyboard', () => {
    const card = draw(app, 'card:ATL-41')
    card.tabIndex = 0

    lookAt('card:ATL-41')

    expect(document.activeElement).toBe(document.body)
  })

  it('jumps rather than glides with reduced motion', () => {
    draw(app, 'card:ATL-41')
    setReducedMotion(true)

    lookAt('card:ATL-41')

    expect(scrollIntoView).toHaveBeenCalledWith(expect.objectContaining({ behavior: 'auto' }))
  })

  it('says that it is not on this page only after giving it time to appear', () => {
    vi.useFakeTimers()
    lookAt('card:ATL-99')
    expect(onDrawn).not.toHaveBeenCalled()

    vi.advanceTimersByTime(GRACE_MS)

    expect(onDrawn).toHaveBeenLastCalledWith(false)
  })
})
