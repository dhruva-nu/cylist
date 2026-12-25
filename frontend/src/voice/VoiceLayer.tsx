/**
 * Everything of the voice that is drawn: the light at the edge, the outline,
 * the controls in the corner, and the dialogs the voice opens.
 */

import { useMatchRoute, useRouterState } from '@tanstack/react-router'
import { useEffect } from 'react'
import { stripBase } from '../api/basePath'
import { OpenCard } from '../components/OpenCard'
import { Overlay } from '../components/Overlay'
import { NewCardDialog } from './AskedChange'
import { useVoiceState } from './context'
import type { VoiceController } from './controller'
import { LookAt } from './LookAt'
import { useCorner } from './meetingContext'
import { VoiceDock } from './VoiceDock'
import { VoiceGlow } from './VoiceGlow'

export function VoiceLayer({ controller }: { controller: VoiceController }) {
  const { phase, change } = useVoiceState(controller)
  const corner = useCorner()
  useContextMessages(controller)
  useVoiceKeys(controller)

  return (
    <>
      <Overlay>
        <VoiceGlow
          phase={phase}
          level={() =>
            phase === 'speaking'
              ? controller.session.outputLevel()
              : controller.session.inputLevel()
          }
        />
      </Overlay>
      <LookAt controller={controller} />
      <VoiceCard controller={controller} />
      {change?.kind === 'create_card' ? (
        <NewCardDialog
          change={change}
          onConfirm={() => controller.confirm()}
          onCancel={() => controller.cancel()}
        />
      ) : null}
      {corner === 'mic' ? <VoiceDock controller={controller} /> : null}
    </>
  )
}

/** Keep the brain told which page, and which project, the person is on. */
function useContextMessages(controller: VoiceController): void {
  const path = useRouterState({ select: (state) => stripBase(state.location.pathname) })
  const match = useMatchRoute()({ to: '/p/$projectKey', fuzzy: true })
  const projectKey = match ? match.projectKey : null
  useEffect(() => controller.setContext(path, projectKey), [controller, path, projectKey])
}

/**
 * The two keys that work wherever focus is.
 *
 * Escape drops a waiting change before it means anything else. It is caught on
 * its way down, ahead of the dialogs, which would otherwise close and take the
 * question with them; the next Escape is theirs. Ctrl or Command with a full
 * stop starts and ends a session.
 */
function useVoiceKeys(controller: VoiceController): void {
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.isComposing) return
      if (event.key === 'Escape' && controller.state().change?.status === 'waiting') {
        event.preventDefault()
        event.stopPropagation()
        controller.cancel()
        return
      }
      if (event.key === '.' && (event.ctrlKey || event.metaKey) && !event.altKey && !event.repeat) {
        event.preventDefault()
        if (controller.state().phase === 'idle') controller.start()
        else controller.stop()
      }
    }
    window.addEventListener('keydown', onKeyDown, { capture: true })
    return () => window.removeEventListener('keydown', onKeyDown, { capture: true })
  }, [controller])
}

/**
 * The card the voice has open.
 *
 * Opened by a command, or because a change to it is waiting and no dialog on
 * screen can show that: the question must not go unseen because the person
 * went to another page, or has the card open in its form.
 */
function VoiceCard({ controller }: { controller: VoiceController }) {
  const { openCard, change, hosts } = useVoiceState(controller)
  const unseen =
    change?.status === 'waiting' && change.cardRef !== null && !hosts.includes(change.cardRef)
      ? change.cardRef
      : null

  useEffect(() => {
    if (unseen !== null) controller.openCard(unseen)
  }, [controller, unseen])

  if (openCard === null) return null
  return (
    <OpenCard
      projectKey={projectKeyOf(openCard)}
      reference={openCard}
      onOpen={(reference) => controller.openCard(reference)}
      onClose={() => controller.closeCard()}
    />
  )
}

/** The project a card is on, from its reference: `CYLIST-195-2` is on CYLIST. */
function projectKeyOf(reference: string): string {
  return reference.replace(/-\d+(-\d+)?$/, '')
}
