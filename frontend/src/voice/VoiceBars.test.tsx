// @vitest-environment jsdom
import { act, render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mountPage, setReducedMotion } from '../test/dom'
import type { VoicePhase } from './session'
import { VoiceBars } from './VoiceBars'

function show(phase: VoicePhase) {
  const view = render(<VoiceBars phase={phase} level={() => 1} />, { container: mountPage().app })
  const heights = () =>
    [...(view.container.firstElementChild?.children ?? [])].map(
      (bar) => (bar as HTMLElement).style.transform,
    )
  return { ...view, heights }
}

const pass = (ms: number) =>
  act(() => {
    vi.advanceTimersByTime(ms)
  })

beforeEach(() => void vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('VoiceBars', () => {
  it.each<VoicePhase>(['hearing', 'speaking'])('move with the voice while %s', (phase) => {
    const { heights } = show(phase)
    pass(500)
    const before = heights()
    pass(100)

    expect(before.every((height) => height.startsWith('scaleY('))).toBe(true)
    expect(heights()).not.toEqual(before)
  })

  it('go back to standing where the stylesheet puts them once nobody speaks', () => {
    const { heights, rerender } = show('speaking')
    pass(500)
    rerender(<VoiceBars phase="listening" level={() => 1} />)

    expect(new Set(heights())).toEqual(new Set(['']))
  })

  it.each<VoicePhase>(['listening', 'hearing', 'thinking', 'speaking'])(
    'do not move with reduced motion while %s',
    (phase) => {
      setReducedMotion(true)
      const { heights } = show(phase)
      pass(1000)

      expect(new Set(heights())).toEqual(new Set(['']))
    },
  )

  it('have no movement of their own left in the stylesheet with reduced motion', () => {
    // The sway while nobody speaks is the stylesheet's, which jsdom does not run.
    const css = readFileSync('src/voice/VoiceBars.module.css', 'utf8')
    const reduced = css.slice(css.indexOf('@media (prefers-reduced-motion: reduce)'))

    expect(reduced).toMatch(/\.bars\[data-phase\] > span \{\s*animation: none;/)
  })
})
