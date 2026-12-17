/**
 * The mic in the bar (CYLIST-G14): talk to Cylist to get around it.
 *
 * Shown only where the server has a voice agent. Pressing it starts a call;
 * the brain answers out loud and sends commands, which this does as the person
 * signed in — opening a page, or a card over whatever page is showing. After
 * every navigation the page tells the brain where it now is, so "open the
 * goals" means this project's goals.
 */

import { useQuery } from '@tanstack/react-query'
import { useNavigate, useRouterState } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api/client'
import { errorMessage, request } from '../../api/http'
import { queryKeys } from '../../api/queries'
import { OpenCard } from '../OpenCard'
import { useAnnouncer } from '../ui'
import { readCommand, type WireCommand } from './commands'
import { useVoice } from './useVoice'
import styles from './VoiceControl.module.css'

export function VoiceControl() {
  const status = useQuery({
    queryKey: queryKeys.voice,
    queryFn: ({ signal }) => request<{ enabled: boolean }>('/voice', { signal }),
    staleTime: Infinity,
    retry: false,
  })
  return status.data?.enabled ? <VoiceButton /> : null
}

function VoiceButton() {
  const navigate = useNavigate()
  const { announce } = useAnnouncer()
  const here = useRouterState({ select: (s) => s.location.pathname + s.location.searchStr })
  const [card, setCard] = useState<{ projectKey: string; reference: string } | null>(null)
  const voice = useVoice(perform)

  function perform(data: WireCommand) {
    const command = readCommand(data)
    if (command === null) {
      voice.send('command_failed', { command: data.command, detail: 'the page refused it' })
      return
    }
    if (command.kind === 'navigate') {
      // `to` and `search` come from the brain, already checked to be one of
      // our own addresses; the router matches them like any typed link.
      void navigate({ to: command.pathname as never, search: command.search as never })
      return
    }
    api.getTask(command.reference).then(
      () => setCard({ projectKey: command.projectKey, reference: command.reference }),
      (caught: unknown) =>
        voice.send('command_failed', {
          command: 'open_card',
          detail: `${command.reference}: ${errorMessage(caught, 'could not be opened')}`,
        }),
    )
  }

  const { state, send, error } = voice
  useEffect(() => {
    if (state === 'live') send('page_changed', { path: here })
  }, [state, here, send])

  useEffect(() => {
    if (state === 'error' && error) announce(error)
  }, [state, error, announce])

  const live = state === 'live'
  const busy = state === 'connecting'
  const label = live ? 'Stop voice' : busy ? 'Connecting voice…' : 'Start voice'

  return (
    <>
      <button
        type="button"
        className={`${styles.mic} ${live ? styles.live : ''}`}
        aria-pressed={live}
        aria-label={label}
        title={state === 'error' && error ? `${label}: ${error}` : label}
        disabled={busy}
        onClick={() => void (live ? voice.stop() : voice.start())}
      >
        <MicIcon />
        {live && <span className={styles.state}>{voice.speaking ? 'Speaking' : 'Listening'}</span>}
      </button>
      {live &&
        // Outside #root, which turns inert while a dialog is open — and a
        // card the agent opened is a dialog. A call must always be endable.
        createPortal(
          <div className={styles.call} role="status">
            <span>{voice.speaking ? 'Voice: speaking' : 'Voice: listening'}</span>
            <button type="button" className={styles.end} onClick={() => void voice.stop()}>
              End voice
            </button>
          </div>,
          document.body,
        )}
      {card && (
        <OpenCard
          projectKey={card.projectKey}
          reference={card.reference}
          onOpen={(reference) => setCard({ projectKey: card.projectKey, reference })}
          onClose={() => setCard(null)}
        />
      )}
    </>
  )
}

function MicIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <rect x="5.5" y="1.75" width="5" height="8" rx="2.5" />
      <path d="M3.25 7.5a4.75 4.75 0 0 0 9.5 0M8 12.25v2" />
    </svg>
  )
}
