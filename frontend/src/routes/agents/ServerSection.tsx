/**
 * Running the team's agents on the server: the project's repository and its
 * switch, the keys they run on, and what is there now.
 *
 * Nothing secret comes back to this page. A saved key or token is known here
 * by its last characters, so it can be replaced or deleted but never read.
 */

import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  api,
  type AgentCredential,
  type KeyOwner,
  type ProjectServer,
  type ProjectServerInput,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import {
  affects,
  invalidates,
  queryKeys,
  usePermissionGrid,
  useProjectServer,
} from '../../api/queries'
import { DialogActions, Field, Modal, ModalBody } from '../../components/Modal'
import { OpenCard } from '../../components/OpenCard'
import { formatStamp } from '../../components/format'
import { Button, EmptyState, ErrorNotice, cardStyles } from '../../components/ui'
import styles from './Agents.module.css'
import { Section } from './AgentsSection'
import teamStyles from './TeamAgents.module.css'

const HARNESSES: Record<string, { name: string; from: string; looks: string }> = {
  claude: { name: 'Claude', from: 'the Claude Console', looks: 'sk-ant-…' },
  codex: { name: 'Codex', from: 'the OpenAI platform', looks: 'sk-…' },
}

const POLL_MS = 10_000

interface Props {
  projectKey: string
  announce: (message: string) => void
}

export function Server({ projectKey, announce }: Props) {
  const server = useProjectServer(projectKey)
  const grid = usePermissionGrid(projectKey)
  const manages = grid.data?.may_manage ?? false

  if (!server.data) {
    return (
      <Section title="Server" blurb="Run the team's agents here instead of on somebody's machine.">
        <ErrorNotice error={server.error} />
        {server.isPending ? <EmptyState>Loading…</EmptyState> : null}
      </Section>
    )
  }
  const { harnesses } = server.data
  return (
    <div>
      <Repository
        projectKey={projectKey}
        server={server.data}
        manages={manages}
        announce={announce}
      />
      <Keys
        title="Your keys"
        blurb="Used only for agents you start. Encrypted, and never shown again."
        owner={{ mine: true }}
        harnesses={harnesses}
        editable
        announce={announce}
      />
      <Keys
        title="Shared keys"
        blurb="For anyone on the project without a key of their own that fits. Everyone here can spend on them."
        owner={{ projectKey }}
        harnesses={harnesses}
        editable={manages}
        announce={announce}
      />
      <Running projectKey={projectKey} />
    </div>
  )
}

// --- The repository and the switch --------------------------------------------

function Repository({
  projectKey,
  server,
  manages,
  announce,
}: Props & { server: ProjectServer; manages: boolean }) {
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const meta = { ...handlesOwnErrors, ...invalidates(...affects.projectServer) }
  const toggle = useMutation({
    meta,
    mutationFn: (input: ProjectServerInput) => api.saveProjectServer(projectKey, input),
    onSuccess: (saved) => announce(saved.enabled ? 'Turned on.' : 'Turned off.'),
  })
  const forget = useMutation({
    meta,
    mutationFn: () => api.deleteProjectServer(projectKey),
    onSuccess: () => {
      setConfirming(false)
      announce('The repository and its token were removed.')
    },
  })
  const { repo_url, base_branch } = server

  return (
    <Section
      title="Server"
      blurb="Run the team's agents here instead of on somebody's machine. Each person gets a clone of the repository for each card, and what an agent does is pushed to the card's branch."
    >
      <ErrorNotice error={toggle.error ?? forget.error} />
      {server.available ? null : (
        <p className={styles.note}>
          This Cylist can&apos;t start agents on its server yet, so it can&apos;t be turned on.
          {manages ? ' You can add the repository and keys now.' : ' You can add your keys now.'}
        </p>
      )}
      <div className={`${cardStyles.card} ${styles.skill} ${styles.wraps}`}>
        <div className={styles.skillText}>
          <span className={teamStyles.name}>
            {repo_url ? repo_url.replace('https://github.com/', '') : 'No repository yet'}
          </span>
          <span className={styles.skillMeta}>
            {repo_url
              ? `${server.enabled ? 'On' : 'Off'} · branches from ${base_branch} · token ends in ${server.token_hint}`
              : manages
                ? 'Add the one your agents should work in.'
                : 'An admin of this project can add one.'}
          </span>
        </div>
        {manages && confirming ? (
          <div className={styles.confirm}>
            <span>Remove it and its token?</span>
            <Button small danger disabled={forget.isPending} onClick={() => forget.mutate()}>
              Remove
            </Button>
            <Button small onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </div>
        ) : null}
        {manages && !confirming ? (
          <div className={styles.confirm}>
            {repo_url && base_branch ? (
              <>
                {server.available ? (
                  <Button
                    small
                    variant={server.enabled ? 'plain' : 'go'}
                    disabled={toggle.isPending}
                    onClick={() =>
                      toggle.mutate({ enabled: !server.enabled, repo_url, base_branch })
                    }
                  >
                    {server.enabled ? 'Turn off' : 'Turn on'}
                  </Button>
                ) : null}
                <Button small onClick={() => setEditing(true)}>
                  Edit
                </Button>
                <Button small onClick={() => setConfirming(true)}>
                  Remove
                </Button>
              </>
            ) : (
              <Button small variant="go" onClick={() => setEditing(true)}>
                Add repository
              </Button>
            )}
          </div>
        ) : null}
      </div>
      {editing ? (
        <RepositoryDialog
          projectKey={projectKey}
          server={server}
          announce={announce}
          onClose={() => setEditing(false)}
        />
      ) : null}
    </Section>
  )
}

function RepositoryDialog({
  projectKey,
  server,
  announce,
  onClose,
}: Props & { server: ProjectServer; onClose: () => void }) {
  const [url, setUrl] = useState(server.repo_url ?? '')
  const [branch, setBranch] = useState(server.base_branch ?? 'main')
  const [token, setToken] = useState('')
  // A first repository is added to be used, so it starts on where that is possible.
  const [enabled, setEnabled] = useState(server.repo_url ? server.enabled : server.available)
  const repository = githubUrl(url)
  // The server does not send one repository's token to another.
  const needsToken = repository !== server.repo_url

  const save = useMutation({
    meta: { ...handlesOwnErrors, ...invalidates(...affects.projectServer) },
    gcTime: 0,
    mutationFn: async () => {
      if (!repository) throw new Error('Give a repository on GitHub, such as acme/atlas.')
      if (token.trim() && token.trim().length < SECRET_MIN)
        throw new Error('That is too short to be a GitHub token.')
      return api.saveProjectServer(projectKey, {
        enabled,
        repo_url: repository,
        base_branch: branch.trim(),
        ...(token.trim() ? { repo_token: token.trim() } : {}),
      })
    },
    onSuccess: () => {
      announce('Repository saved.')
      onClose()
    },
  })

  return (
    <Modal
      title={server.repo_url ? 'Edit repository' : 'Add repository'}
      onClose={onClose}
      footer={
        <DialogActions
          submitLabel="Save"
          pendingLabel="Saving…"
          pending={save.isPending}
          disabled={!url.trim() || !branch.trim() || (needsToken && !token.trim())}
          onSubmit={() => save.mutate()}
          onCancel={onClose}
        />
      }
    >
      <ModalBody>
        <ErrorNotice error={save.error} />
        <Field label="GitHub repository" required>
          <input
            aria-label="GitHub repository"
            value={url}
            placeholder="https://github.com/acme/atlas"
            onChange={(event) => setUrl(event.target.value)}
          />
        </Field>
        <Field label="Base branch" required hint="What a card's branch starts from.">
          <input
            aria-label="Base branch"
            value={branch}
            onChange={(event) => setBranch(event.target.value)}
          />
        </Field>
        <Field
          label="GitHub token"
          required={needsToken}
          hint={
            needsToken
              ? 'A fine-grained token for this repository alone, with read and write access to Contents and Pull requests. Agents never see it.'
              : 'Leave blank to keep the saved one.'
          }
        >
          <input
            aria-label="GitHub token"
            type="password"
            autoComplete="new-password"
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </Field>
        {server.available ? (
          <label className={teamStyles.choice}>
            <input type="checkbox" checked={enabled} onChange={() => setEnabled(!enabled)} />
            Let this project&apos;s agents run on the server
          </label>
        ) : null}
      </ModalBody>
    </Modal>
  )
}

/**
 * The address as the server takes it, from any way GitHub gives one:
 * `https://…`, with `.git` or without, `git@github.com:…`, or `owner/name`.
 * Null for what is not a GitHub repository.
 */
function githubUrl(typed: string): string | null {
  const [, owner, name] =
    /^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/|(?:ssh:\/\/)?git@github\.com[:/])?([a-z0-9-]+)\/([a-z0-9._-]+?)(?:\.git)?\/*$/i.exec(
      typed.trim(),
    ) ?? []
  return owner && name ? `https://github.com/${owner}/${name}` : null
}

/** The shortest secret the server takes. Its refusal does not say so in words. */
const SECRET_MIN = 20

// --- Keys ----------------------------------------------------------------------

function Keys({
  title,
  blurb,
  owner,
  harnesses,
  editable,
  announce,
}: {
  title: string
  blurb: string
  owner: KeyOwner
  harnesses: string[]
  editable: boolean
  announce: (message: string) => void
}) {
  const keys = useQuery({
    queryKey: 'mine' in owner ? queryKeys.myAgentKeys : queryKeys.sharedAgentKeys(owner.projectKey),
    queryFn: ({ signal }) => api.listAgentKeys(owner, signal),
  })

  return (
    <Section title={title} blurb={blurb}>
      <ErrorNotice error={keys.error} />
      {keys.data ? (
        <div className={styles.skills}>
          {harnesses.map((harness) => (
            <KeyRow
              key={harness}
              owner={owner}
              harness={harness}
              saved={keys.data.find((each) => each.harness === harness)}
              editable={editable}
              announce={announce}
            />
          ))}
        </div>
      ) : null}
    </Section>
  )
}

function KeyRow({
  owner,
  harness,
  saved,
  editable,
  announce,
}: {
  owner: KeyOwner
  harness: string
  saved: AgentCredential | undefined
  editable: boolean
  announce: (message: string) => void
}) {
  const { name, from, looks } = HARNESSES[harness] ?? { name: harness, from: null, looks: '' }
  const label = `${'mine' in owner ? 'Your' : 'Shared'} ${name} key`
  const [mode, setMode] = useState<'shown' | 'typing' | 'deleting'>('shown')
  const [key, setKey] = useState('')
  const meta = { ...handlesOwnErrors, ...invalidates(...affects.agentKeys) }
  const save = useMutation({
    meta,
    gcTime: 0,
    mutationFn: async () => {
      if (key.trim().length < SECRET_MIN) throw new Error('That is too short to be an API key.')
      return api.saveAgentKey(owner, harness, key.trim())
    },
    onSuccess: () => {
      close()
      announce(`${label} saved.`)
    },
  })
  const remove = useMutation({
    meta,
    mutationFn: () => api.deleteAgentKey(owner, harness),
    onSuccess: () => {
      close()
      announce(`${label} deleted.`)
    },
  })

  function close() {
    setMode('shown')
    setKey('')
    save.reset()
    remove.reset()
  }

  return (
    <div>
      <ErrorNotice error={save.error ?? remove.error} />
      <div className={`${cardStyles.card} ${styles.skill} ${styles.wraps}`}>
        <div className={styles.skillText}>
          <span className={teamStyles.name}>{name}</span>
          <span className={styles.skillMeta}>
            {saved
              ? `Ends in ${saved.secret_hint} · saved ${formatStamp(saved.updated_at)}`
              : mode === 'typing' && from
                ? `An API key from ${from}.`
                : 'No key'}
          </span>
        </div>
        {editable && mode === 'typing' ? (
          <form
            className={styles.keyForm}
            onSubmit={(event) => {
              event.preventDefault()
              if (key.trim()) save.mutate()
            }}
          >
            <input
              aria-label={label}
              type="password"
              autoComplete="new-password"
              autoFocus
              value={key}
              placeholder={looks}
              onChange={(event) => setKey(event.target.value)}
            />
            <Button small variant="go" type="submit" disabled={!key.trim() || save.isPending}>
              {save.isPending ? 'Saving…' : 'Save'}
            </Button>
            <Button small onClick={close}>
              Cancel
            </Button>
          </form>
        ) : null}
        {editable && mode === 'deleting' ? (
          <div className={styles.confirm}>
            <span>Delete it?</span>
            <Button small danger disabled={remove.isPending} onClick={() => remove.mutate()}>
              Delete
            </Button>
            <Button small onClick={close}>
              Keep
            </Button>
          </div>
        ) : null}
        {editable && mode === 'shown' ? (
          <div className={styles.confirm}>
            <Button
              small
              aria-label={`${saved ? 'Replace' : 'Add'} ${label}`}
              onClick={() => setMode('typing')}
            >
              {saved ? 'Replace' : 'Add key'}
            </Button>
            {saved ? (
              <Button small aria-label={`Delete ${label}`} onClick={() => setMode('deleting')}>
                Delete
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}

// --- What is there now -----------------------------------------------------------

function Running({ projectKey }: { projectKey: string }) {
  const [openRef, setOpenRef] = useState<string | null>(null)
  const runs = useQuery({
    queryKey: queryKeys.serverRuns(projectKey),
    queryFn: ({ signal }) => api.listServerRuns(projectKey, signal),
    refetchInterval: POLL_MS,
  })

  return (
    <Section
      title="On the server now"
      blurb="This project's agents that are running there, or waiting for a turn."
      {...(runs.data ? { count: runs.data.length } : {})}
    >
      <ErrorNotice error={runs.error} />
      {runs.data?.length === 0 ? <EmptyState>None.</EmptyState> : null}
      {runs.data?.length ? (
        <div className={styles.skills}>
          {runs.data.map((run) => (
            <div key={run.id} className={`${cardStyles.card} ${styles.skill}`}>
              <div className={styles.skillText}>
                <span className={teamStyles.name}>
                  {run.agent_name} on {run.task_reference}
                </span>
                <span className={styles.skillMeta}>
                  {run.state === 'running' ? 'Running since' : 'Waiting since'}{' '}
                  {formatStamp(run.started_at ?? run.created_at)}
                  {run.requested_by_name ? ` · asked by ${run.requested_by_name}` : null}
                </span>
              </div>
              <Button
                small
                aria-label={`Open ${run.task_reference}`}
                onClick={() => setOpenRef(run.task_reference)}
              >
                Open card
              </Button>
            </div>
          ))}
        </div>
      ) : null}
      {openRef ? (
        <OpenCard
          projectKey={projectKey}
          reference={openRef}
          onOpen={setOpenRef}
          onClose={() => setOpenRef(null)}
        />
      ) : null}
    </Section>
  )
}
