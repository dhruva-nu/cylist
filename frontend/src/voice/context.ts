/** How a component anywhere in the app reaches the voice shell, where there is one. */

import { createContext, useCallback, useContext, useEffect, useSyncExternalStore } from 'react'
import type { AskedChange, VoiceController, VoiceState } from './controller'

/** Null where voice is off, which is what everything outside `voice/` must allow for. */
export const VoiceContext = createContext<VoiceController | null>(null)

export function useVoiceState(controller: VoiceController): VoiceState {
  return useSyncExternalStore(controller.subscribe, controller.state)
}

const silent = () => () => undefined

export interface AskedOfCard {
  change: AskedChange
  confirm: () => void
  cancel: () => void
}

/**
 * The change the voice is asking about on this card, or null.
 *
 * Calling it says that this dialog can show one, which is what stops the voice
 * opening a second dialog on a card somebody already has open.
 */
export function useAskedOfCard(reference: string): AskedOfCard | null {
  const controller = useContext(VoiceContext)
  const change = useSyncExternalStore(
    controller?.subscribe ?? silent,
    useCallback(() => controller?.state().change ?? null, [controller]),
  )
  useEffect(() => controller?.host(reference), [controller, reference])

  if (!controller || change?.cardRef !== reference) return null
  return { change, confirm: () => controller.confirm(), cancel: () => controller.cancel() }
}
