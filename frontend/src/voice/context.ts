/** How a component anywhere in the app reaches the voice shell, where there is one. */

import { createContext, useCallback, useContext, useSyncExternalStore } from 'react'
import type { AskedChange, VoiceController, VoiceState } from './controller'

/** Null where voice is off, which is what everything outside `voice/` must allow for. */
export const VoiceContext = createContext<VoiceController | null>(null)

export function useVoiceState(controller: VoiceController): VoiceState {
  return useSyncExternalStore(controller.subscribe, controller.state)
}

/** Which of the voice's own dialogs a component is in. Null in one opened from the page. */
export const VoiceDialogKey = createContext<number | null>(null)

const silent = () => () => undefined

export interface AskedOfCard {
  change: AskedChange
  confirm: () => void
  cancel: () => void
}

/**
 * The change the voice is asking about on this card, or null.
 *
 * A dialog that shows it says so with `TellsVoice`, which is what stops the
 * voice opening a second one on a card somebody already has in front of them.
 */
export function useAskedOfCard(reference: string): AskedOfCard | null {
  const controller = useContext(VoiceContext)
  const change = useSyncExternalStore(
    controller?.subscribe ?? silent,
    useCallback(() => controller?.state().change ?? null, [controller]),
  )

  if (!controller || change?.cardRef !== reference) return null
  return { change, confirm: () => controller.confirm(), cancel: () => controller.cancel() }
}
