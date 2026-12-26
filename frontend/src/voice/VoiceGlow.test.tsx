// @vitest-environment jsdom
import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mountPage, setReducedMotion } from '../test/dom'
import type { VoicePhase } from './session'
import { VoiceGlow } from './VoiceGlow'

function show(phase: VoicePhase, level = 0) {
  const view = render(<VoiceGlow phase={phase} level={() => level} />, {
    container: mountPage().app,
  })
  const glow = view.container.firstElementChild as HTMLElement
  return { ...view, glow, loud: glow.children[1] as HTMLElement }
}

const pass = (ms: number) =>
  act(() => {
    vi.advanceTimersByTime(ms)
  })

afterEach(() => vi.useRealTimers())

describe('VoiceGlow', () => {
  it.each<[VoicePhase, string]>([
    ['idle', 'dark'],
    ['connecting', 'dark'],
    ['listening', 'listening'],
    ['hearing', 'hearing'],
    ['thinking', 'thinking'],
    ['speaking', 'speaking'],
  ])('is lit only while the microphone is live: %s is %s', (phase, lit) => {
    expect(show(phase).glow.dataset.phase).toBe(lit)
  })

  it('is hidden from a screen reader', () => {
    expect(show('listening').glow.getAttribute('aria-hidden')).toBe('true')
  })

  it('swells with the voice, and stops when it does', () => {
    vi.useFakeTimers()
    const { glow, loud, rerender } = show('speaking', 1)
    pass(1000)
    expect(Number(loud.style.opacity)).toBeGreaterThan(0.9)

    rerender(<VoiceGlow phase="idle" level={() => 1} />)
    expect(loud.style.opacity).toBe('')
    expect(glow.dataset.phase).toBe('dark')
  })

  it('does not move with reduced motion', () => {
    vi.useFakeTimers()
    setReducedMotion(true)
    const { loud } = show('speaking', 1)
    pass(1000)

    expect(loud.style.opacity).toBe('')
  })

  it('stops turning after ten quiet seconds and starts again when somebody speaks', () => {
    vi.useFakeTimers()
    const { glow, rerender } = show('listening')
    pass(9_999)
    expect(glow.dataset.settled).toBeUndefined()
    pass(1)
    expect(glow.dataset.settled).toBe('true')

    rerender(<VoiceGlow phase="hearing" level={() => 0} />)
    expect(glow.dataset.settled).toBeUndefined()
  })
})
