import { useEffect, useRef } from 'react'
import { modalCompanion } from '../components/modalCompanion'
import { useVoiceState } from './context'
import type { VoiceController } from './controller'
import { highlight } from './highlight'
import './highlight.css'

/** What somebody does when they want to look somewhere else. */
const TAKES_OVER = ['wheel', 'touchmove', 'pointerdown', 'keydown'] as const

/** Outlines what the voice is looking at, while the switch is on. Draws nothing itself. */
export function LookAt({ controller }: { controller: VoiceController }) {
  const { look, follow, phase } = useVoiceState(controller)
  const target = follow ? (look?.target ?? null) : null

  // Once the person scrolls, types or presses something the page is theirs, and
  // it is not pulled about again until they ask the next thing.
  const theirs = useRef(false)
  useEffect(() => {
    if (phase === 'hearing' || phase === 'idle') theirs.current = false
  }, [phase])
  useEffect(() => {
    function takeOver(event: Event) {
      const { target: at } = event
      if (at instanceof Node && modalCompanion()?.contains(at)) return
      theirs.current = true
    }
    const listening = { capture: true, passive: true }
    TAKES_OVER.forEach((name) => document.addEventListener(name, takeOver, listening))
    return () => {
      TAKES_OVER.forEach((name) => document.removeEventListener(name, takeOver, listening))
    }
  }, [])

  useEffect(() => {
    if (target === null) return
    return highlight(target, {
      mayScroll: () => !theirs.current,
      onDrawn: (drawn) => controller.setLookDrawn(drawn),
    })
  }, [controller, target])

  return null
}
