import { useEffect, useState, type ReactNode } from 'react'
import { useVoiceOn } from '../api/queries'
import { VoiceContext } from './context'
import { VoiceController } from './controller'
import { voiceServices } from './services'
import { VoiceLayer } from './VoiceLayer'

/**
 * Voice, over the whole signed-in app: one session, held above the pages so
 * that moving between them does not end it.
 *
 * Where voice is off this is its children and nothing else: no session, no
 * mic, no listener. The children stay mounted either way, so finding out that
 * voice is on does not throw away the page that was being read.
 */
export function VoiceProvider({ children }: { children: ReactNode }) {
  const on = useVoiceOn()
  const [controller, setController] = useState<VoiceController | null>(null)

  useEffect(() => {
    if (!on) return
    const started = new VoiceController(voiceServices())
    const detach = started.attach()
    setController(started)
    return () => {
      detach()
      setController(null)
    }
  }, [on])

  return (
    <VoiceContext.Provider value={controller}>
      {children}
      {controller ? <VoiceLayer controller={controller} /> : null}
    </VoiceContext.Provider>
  )
}
