/**
 * Everything of the voice that is drawn: the light at the edge, the outline,
 * the controls in the corner, and the dialogs the voice opens.
 */

import { useMatchRoute, useNavigate, useRouterState } from '@tanstack/react-router'
import { useEffect } from 'react'
import { stripBase } from '../api/basePath'
import { ReportDialog } from '../components/DayReport'
import { RaisedContext } from '../components/modalStack'
import { OpenCard } from '../components/OpenCard'
import { Overlay } from '../components/Overlay'
import { NewCardDialog } from './AskedChange'
import { VoiceDialogKey, useVoiceState } from './context'
import { NEW_CARD, type VoiceController } from './controller'
import { go } from './destinations'
import { LookAt } from './LookAt'
import { useCorner } from './meetingContext'
import { levelOf } from './session'
import { VoiceDock } from './VoiceDock'
import { VoiceGlow } from './VoiceGlow'

export function VoiceLayer({ controller }: { controller: VoiceController }) {
  const { phase } = useVoiceState(controller)
  const corner = useCorner()
  useContextMessages(controller)
  useGoing(controller)
  useVoiceKeys(controller)

  return (
    <>
      <Overlay>
        <VoiceGlow phase={phase} level={() => levelOf(controller.session, phase)} />
      </Overlay>
      <LookAt controller={controller} />
      <VoiceDialogs controller={controller} />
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

/** Go where the voice says to. */
function useGoing(controller: VoiceController): void {
  const navigate = useNavigate()
  useEffect(() => controller.onGo((target) => go(navigate, target)), [controller, navigate])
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
 * The cards the voice opened, and the question it is waiting on.
 *
 * A change is asked about in whatever dialog on its card is in front. Where
 * there is none — the card is not open, or is open in its form, or is under
 * something else, or is not written yet — it gets one here, for as long as it
 * waits and again if it is refused: neither must go unseen.
 */
function VoiceDialogs({ controller }: { controller: VoiceController }) {
  const { change, front, dialogs, report } = useVoiceState(controller)
  useEffect(() => controller.ask(), [controller, change, front, dialogs])

  return (
    <>
      {report ? (
        <ReportDialog
          key={`${report.projectKey} ${report.day}`}
          projectKey={report.projectKey}
          initialDay={report.day}
          onOpenCard={(reference) => controller.openCard(reference)}
          onClose={() => controller.closeReport()}
        />
      ) : null}
      {dialogs.map(({ key, about, raised }) => (
        <VoiceDialogKey.Provider key={key} value={key}>
          <RaisedContext.Provider value={raised}>
            {about !== NEW_CARD ? (
              <OpenCard
                projectKey={projectKeyOf(about)}
                reference={about}
                onOpen={(reference) => controller.openCard(reference)}
                onClose={() => controller.closeDialog(key)}
              />
            ) : change?.kind === 'create_card' ? (
              <NewCardDialog
                change={change}
                onConfirm={() => controller.confirm()}
                onCancel={() => controller.cancel()}
              />
            ) : null}
          </RaisedContext.Provider>
        </VoiceDialogKey.Provider>
      ))}
    </>
  )
}

/** The project a card is on, from its reference: `CYLIST-195-2` is on CYLIST. */
function projectKeyOf(reference: string): string {
  return reference.replace(/-\d+(-\d+)?$/, '')
}
