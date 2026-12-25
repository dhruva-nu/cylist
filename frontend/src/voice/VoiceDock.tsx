/**
 * The mic in the corner, and the bubble over it.
 *
 * In the markup the mic comes first and everything it brings out comes after,
 * so Tab goes from the button that started it to what it started. On screen
 * the order is the other way up, because the mic stands in the corner.
 */

import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { keepBesideDialogs } from '../components/modalCompanion'
import { OVERLAY_ID, Overlay } from '../components/Overlay'
import { Button, MicIcon, StopIcon } from '../components/ui'
import { useVoiceState } from './context'
import type { VoiceController, VoiceState, VoiceTrouble } from './controller'
import { PHASE_LABELS, PHASE_LINES, failureLabel } from './copy'
import type { VoicePhase } from './session'
import { VoiceBars } from './VoiceBars'
import styles from './VoiceDock.module.css'

/** Between the top of the dock and a toast standing on it. */
const TOAST_GAP_PX = 16

/** The bubble at full size, and its distance from the window's edge. */
const BUBBLE_ROOM_PX = 250 + 16

const SHORTCUT = /Mac|iPhone|iPad/.test(navigator.userAgent) ? '⌘ + .' : 'Ctrl + .'

export function VoiceDock({ controller }: { controller: VoiceController }) {
  const state = useVoiceState(controller)
  const { phase, tucked, trouble } = state
  const dock = useRef<HTMLDivElement>(null)
  useBesideDialogs(dock)
  const squeezed = useSqueezed()

  const active = phase !== 'idle'
  const away = tucked && !active
  const name = active ? 'End voice session' : away ? 'Slide out the mic' : 'Start voice session'

  return (
    <Overlay>
      <div
        ref={dock}
        className={styles.dock}
        role="region"
        aria-label="Voice"
        data-voice-dock=""
        data-squeezed={squeezed || undefined}
        onKeyDown={(event) => {
          // From here Escape is for the voice, and not for a dialog that is
          // open as well. Everywhere else it is the dialog's.
          if (event.key !== 'Escape' || !active) return
          event.stopPropagation()
          controller.stop()
        }}
      >
        <button
          type="button"
          className={[styles.mic, active && styles.live, away && styles.tucked]
            .filter(Boolean)
            .join(' ')}
          aria-label={name}
          aria-keyshortcuts="Control+. Meta+."
          title={away ? name : `${name} (${SHORTCUT})`}
          onClick={() => controller.press()}
        >
          {active ? <StopIcon /> : <MicIcon />}
        </button>

        {active ? (
          <LiveBubble state={state} phase={phase} controller={controller} />
        ) : trouble ? (
          <TroubleBubble trouble={trouble} controller={controller} />
        ) : away ? null : (
          <button
            type="button"
            className={styles.tuck}
            aria-label="Tuck the mic away"
            title="Tuck the mic away"
            onClick={() => controller.setTucked(true)}
          >
            <span aria-hidden="true">›</span>
          </button>
        )}
      </div>
    </Overlay>
  )
}

/**
 * Keep the dock usable beside an open dialog, and tell its neighbours how much
 * of the corner it takes.
 */
export function useBesideDialogs(dock: RefObject<HTMLDivElement>): void {
  useLayoutEffect(() => {
    const element = dock.current
    const overlay = document.getElementById(OVERLAY_ID)
    if (!element || !overlay) return
    const release = keepBesideDialogs(element)
    const observer = new ResizeObserver(() => {
      overlay.style.setProperty('--voice-dock-space', `${element.offsetHeight + TOAST_GAP_PX}px`)
    })
    observer.observe(element)
    return () => {
      release()
      observer.disconnect()
      overlay.style.removeProperty('--voice-dock-space')
    }
  }, [dock])
}

/**
 * Whether an open dialog reaches under where the full bubble stands.
 *
 * Measured rather than written as a width of window, because dialogs come in
 * three widths and each would want a breakpoint of its own. Every dialog is a
 * child of the overlay, so one coming or going is a change to its children.
 */
function useSqueezed(): boolean {
  const [squeezed, setSqueezed] = useState(false)
  useLayoutEffect(() => {
    const overlay = document.getElementById(OVERLAY_ID)
    if (!overlay) return
    const measure = () => {
      const free = window.innerWidth - BUBBLE_ROOM_PX
      const dialogs = [...overlay.querySelectorAll('[role="dialog"]')]
      setSqueezed(dialogs.some((dialog) => dialog.getBoundingClientRect().right > free))
    }
    measure()
    const observer = new MutationObserver(measure)
    observer.observe(overlay, { childList: true })
    window.addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [])
  return squeezed
}

function LiveBubble({
  state,
  phase,
  controller,
}: {
  state: VoiceState
  phase: Exclude<VoicePhase, 'idle'>
  controller: VoiceController
}) {
  const level = () =>
    phase === 'speaking' ? controller.session.outputLevel() : controller.session.inputLevel()

  return (
    <div className={styles.bubble}>
      <div className={styles.head}>
        <span className={styles.label}>{PHASE_LABELS[phase]}</span>
        <VoiceBars phase={phase} level={level} />
      </div>
      <p className={styles.line} data-notice={state.notice ? '' : undefined}>
        <span>{liveLine(state, phase)}</span>
      </p>
      {state.lookup ? <p className={styles.lookup}>{state.lookup}</p> : null}
      <button
        type="button"
        role="switch"
        aria-checked={state.follow}
        className={styles.follow}
        onClick={() => controller.setFollow(!state.follow)}
      >
        <span className={styles.track} aria-hidden="true">
          <span className={styles.knob} />
        </span>
        <span className={styles.followName}>Highlight what it looks at</span>
      </button>
    </div>
  )
}

/** The most particular thing there is to say. */
function liveLine(state: VoiceState, phase: Exclude<VoicePhase, 'idle'>): string {
  const { notice, look, follow, heard } = state
  if (notice) return notice
  if (look && follow) {
    return `Looking at ${look.label}${look.drawn ? '' : ' · not on this view'}`
  }
  if (heard) return `You: ${heard}`
  return PHASE_LINES[phase]
}

/** Why there is no session, kept until it is dismissed or another is started. */
function TroubleBubble({
  trouble,
  controller,
}: {
  trouble: VoiceTrouble
  controller: VoiceController
}) {
  return (
    <div className={`${styles.bubble} ${styles.trouble}`}>
      <div className={styles.head}>
        <span className={`${styles.label} ${trouble.error ? styles.error : ''}`}>
          {failureLabel(trouble.error)}
        </span>
        <Button
          small
          variant="ghost"
          aria-label="Dismiss"
          onClick={() => controller.dismissTrouble()}
        >
          ✕
        </Button>
      </div>
      <p className={styles.why}>{trouble.line}</p>
      {trouble.action ? (
        <div>
          <Button small onClick={() => controller.start()}>
            {trouble.action}
          </Button>
        </div>
      ) : null}
    </div>
  )
}
