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
import { NEW_CARD, needsShowing, type VoiceController } from './controller'
import { LookAt } from './LookAt'
import { levelOf } from './session'
import { VoiceDock } from './VoiceDock'
import { VoiceGlow } from './VoiceGlow'

export function VoiceLayer({ controller }: { controller: VoiceController }) {
  const { phase } = useVoiceState(controller)
  useContextMessages(controller)
  useVoiceKeys(controller)

  return (
    <>
      <Overlay>
        <VoiceGlow phase={phase} level={() => levelOf(controller.session, phase)} />
      </Overlay>
      <LookAt controller={controller} />
      <VoiceCard controller={controller} />
      <VoiceQuestion controller={controller} />
      <VoiceDock controller={controller} />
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

/** The card the voice was asked to open. */
function VoiceCard({ controller }: { controller: VoiceController }) {
  const { openCard } = useVoiceState(controller)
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

/**
 * A dialog of its own for a change that no dialog in front can show.
 *
 * A new card always needs one. A change to a card needs one when the card is
 * not open, or is open in its form, or under something else: the question must
 * not go unseen, and nor may what the person is in the middle of be taken away
 * to make room for it. The same goes for being told that it was refused.
 */
function VoiceQuestion({ controller }: { controller: VoiceController }) {
  const { change, question, hosts } = useVoiceState(controller)
  const about = needsShowing(change)
  const unseen = about !== null && !hosts.includes(about) ? about : null
  useEffect(() => {
    if (unseen !== null) controller.ask()
  }, [controller, unseen])

  if (question === null) return null
  if (question.about === NEW_CARD) {
    if (change?.kind !== 'create_card') return null
    return (
      <NewCardDialog
        key={question.turn}
        change={change}
        onConfirm={() => controller.confirm()}
        onCancel={() => controller.cancel()}
      />
    )
  }
  return (
    <OpenCard
      key={question.turn}
      projectKey={projectKeyOf(question.about)}
      reference={question.about}
      onOpen={(reference) => controller.leaveQuestionFor(reference)}
      onClose={() => controller.closeQuestion()}
    />
  )
}

/** The project a card is on, from its reference: `CYLIST-195-2` is on CYLIST. */
function projectKeyOf(reference: string): string {
  return reference.replace(/-\d+(-\d+)?$/, '')
}
