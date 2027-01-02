/**
 * `/featureflag`: this deployment's feature flags, and who each is on for
 * (CYLIST-219).
 *
 * Not one of the app's routes. It has one shared password and a session of its
 * own, so it sits outside the sign-in gate and needs no account — see
 * `App.tsx`.
 */

import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect, useState, type FormEvent } from 'react'
import {
  api,
  ApiError,
  errorMessage,
  type FeatureFlag,
  type FlagSubject,
  type FlagSubjectKind,
} from '../../api/client'
import { handlesOwnErrors } from '../../api/mutationErrors'
import { queryKeys } from '../../api/queries'
import { Modal, ModalBody } from '../../components/Modal'
import { showToast } from '../../components/toasts'
import { Button, EmptyState, ErrorNotice } from '../../components/ui'
import gate from '../SignIn.module.css'
import styles from './FeatureFlagPage.module.css'

const signedOut = (error: unknown) => error instanceof ApiError && error.isUnauthenticated

/** Not where the server answered and the answer was no. */
const retry = (failureCount: number, error: unknown) =>
  !(error instanceof ApiError && error.status < 500) && failureCount < 2

/** How long typing has to pause before it is searched for. */
const SEARCH_AFTER_MS = 200

export function FeatureFlagPage() {
  const flags = useQuery({
    queryKey: queryKeys.flags,
    queryFn: ({ signal }) => api.listFlags(signal),
    retry,
  })

  // Asked first: a refetch that is refused keeps the list it had.
  if (signedOut(flags.error)) return <FlagSignIn />
  if (flags.data) return <Flags flags={flags.data} />
  if (flags.isPending) return <EmptyState>Loading…</EmptyState>
  return <ErrorNotice error={flags.error} />
}

function FlagSignIn() {
  const queryClient = useQueryClient()
  const [password, setPassword] = useState('')

  const signIn = useMutation({
    meta: { ...handlesOwnErrors, refreshesItself: true },
    mutationFn: async () => {
      await api.flagSignIn(password)
      await queryClient.resetQueries({ queryKey: queryKeys.allFlagAdmin })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    signIn.mutate()
  }

  return (
    <div className={gate.centred}>
      <form className={gate.card} onSubmit={submit}>
        <h1 className={gate.wordmark}>Feature flags</h1>
        <label className={gate.label} htmlFor="flag-password">
          Password
        </label>
        <input
          id="flag-password"
          className={gate.input}
          type="password"
          autoComplete="current-password"
          autoFocus
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          required
        />
        <ErrorNotice error={signIn.error} />
        <Button variant="go" type="submit" disabled={signIn.isPending || !password}>
          {signIn.isPending ? 'Opening…' : 'Open'}
        </Button>
      </form>
    </div>
  )
}

/**
 * A write to a flag, pending until the list has been read again — so a control
 * can show what was asked for until the list agrees. A refusal is said in a
 * toast; a session that has run out reads the list again, which brings the
 * password screen back.
 */
function useFlagWrite<Input>(mutationFn: (input: Input) => Promise<unknown>) {
  const queryClient = useQueryClient()
  return useMutation({
    meta: { refreshesItself: true },
    mutationFn: async (input: Input) => {
      await mutationFn(input)
      await queryClient.invalidateQueries({ queryKey: queryKeys.allFlagAdmin })
      // The app's own reading of what is on, elsewhere in this tab.
      void queryClient.invalidateQueries({ queryKey: queryKeys.allFeatures })
    },
    onError: (error) => {
      if (signedOut(error)) void queryClient.invalidateQueries({ queryKey: queryKeys.flags })
      else showToast(errorMessage(error))
    },
  })
}

function Flags({ flags }: { flags: FeatureFlag[] }) {
  const queryClient = useQueryClient()
  // By id, so the open card follows the list: a refetch redraws it, and a
  // deleted flag closes it.
  const [openId, setOpenId] = useState<string | null>(null)
  const opened = flags.find((flag) => flag.id === openId)
  const signOut = useMutation({
    meta: { refreshesItself: true },
    mutationFn: async () => {
      await api.flagSignOut()
      await queryClient.resetQueries({ queryKey: queryKeys.allFlagAdmin })
    },
  })

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1 className={styles.title}>Feature flags</h1>
          {/* Which deployment this is: they look alike and share a password. */}
          <p className={styles.muted}>{window.location.host}</p>
        </div>
        <Button variant="ghost" small onClick={() => signOut.mutate()}>
          Sign out
        </Button>
      </header>

      <NewFlag />

      {flags.length === 0 ? (
        <EmptyState>No flags yet.</EmptyState>
      ) : (
        <ul className={styles.list}>
          {flags.map((flag) => (
            <li key={flag.id} className={styles.row}>
              <button type="button" className={styles.opener} onClick={() => setOpenId(flag.id)}>
                <span className={styles.name}>{flag.key}</span>
                <span className={styles.muted}>{flag.description}</span>
                <span className={styles.muted}>For {counted(flag)}</span>
              </button>
              <FlagToggle flag={flag} />
            </li>
          ))}
        </ul>
      )}

      {opened && <FlagCard key={opened.id} flag={opened} onClose={() => setOpenId(null)} />}
    </main>
  )
}

/** A flag's off switch, as a switch: in its row and on its card. */
function FlagToggle({ flag }: { flag: FeatureFlag }) {
  const toggle = useFlagWrite((enabled: boolean) => api.setFlagEnabled(flag.id, enabled))
  const on = toggle.isPending ? toggle.variables : flag.enabled

  return (
    <label className={styles.switch}>
      <input
        type="checkbox"
        role="switch"
        className={styles.toggle}
        aria-label={`${flag.key} on`}
        checked={on}
        disabled={toggle.isPending}
        onChange={(event) => toggle.mutate(event.target.checked)}
      />
      <span className={styles.state}>{on ? 'On' : 'Off'}</span>
    </label>
  )
}

function NewFlag() {
  const [key, setKey] = useState('')
  const [description, setDescription] = useState('')

  const create = useMutation({
    meta: handlesOwnErrors,
    mutationFn: () => api.createFlag(key.trim(), description.trim()),
    onSuccess: () => {
      setKey('')
      setDescription('')
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    create.mutate()
  }

  return (
    <form className={styles.add} onSubmit={submit}>
      <input
        className={`${gate.input} ${styles.key}`}
        aria-label="Key"
        placeholder="new-board"
        pattern="[a-z0-9]+([._\-][a-z0-9]+)*"
        title="Lower-case words joined by . _ or -"
        maxLength={64}
        value={key}
        onChange={(event) => setKey(event.target.value)}
        required
      />
      <input
        className={`${gate.input} ${styles.description}`}
        aria-label="Description"
        placeholder="What it turns on"
        maxLength={300}
        value={description}
        onChange={(event) => setDescription(event.target.value)}
        required
      />
      <Button variant="go" type="submit" disabled={create.isPending}>
        Add flag
      </Button>
      <ErrorNotice error={create.error} />
    </form>
  )
}

/** "1 project and 14 people", or "nobody yet". */
function counted({ people_count: people, project_count: projects }: FeatureFlag): string {
  const parts = [
    projects > 0 && `${projects} ${projects === 1 ? 'project' : 'projects'}`,
    people > 0 && `${people} ${people === 1 ? 'person' : 'people'}`,
  ].filter(Boolean)
  return parts.join(' and ') || 'nobody yet'
}

interface FlagCardProps {
  flag: FeatureFlag
  onClose: () => void
}

/**
 * One flag, opened. It shows who the flag is on for; everybody else is found by
 * searching, since there can be thousands of them.
 */
function FlagCard({ flag, onClose }: FlagCardProps) {
  const [deleting, setDeleting] = useState(false)
  const [search, setSearch] = useState('')
  const remove = useFlagWrite(async () => {
    await api.deleteFlag(flag.id)
    onClose()
  })
  const typed = search.trim()
  const settled = useSettled(typed)

  return (
    <Modal
      title={flag.key}
      onClose={onClose}
      headerActions={<FlagToggle flag={flag} />}
      footer={
        deleting ? (
          <>
            <span className={styles.aside}>Delete {flag.key} for good?</span>
            <Button onClick={() => setDeleting(false)}>Keep it</Button>
            <Button danger disabled={remove.isPending} onClick={() => remove.mutate(undefined)}>
              Delete
            </Button>
          </>
        ) : (
          <>
            <span className={styles.aside}>
              <Button variant="ghost" onClick={() => setDeleting(true)}>
                Delete flag
              </Button>
            </span>
            <Button variant="go" onClick={onClose}>
              Done
            </Button>
          </>
        )
      }
    >
      <ModalBody>
        <div>
          <p className={styles.about}>{flag.description}</p>
          <p className={styles.muted} role="status">
            {flag.enabled
              ? `On for ${counted(flag)}.`
              : `Off for everyone. Kept for when it is on: ${counted(flag)}.`}
          </p>
        </div>

        <div className={styles.picker}>
          <input
            type="search"
            className={styles.search}
            aria-label="Add a person or project"
            placeholder="Add a person or project by name"
            maxLength={100}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <div className={styles.choices}>
            {typed ? <Found flag={flag} typed={typed} q={settled} /> : <Chosen flag={flag} />}
          </div>
        </div>
      </ModalBody>
    </Modal>
  )
}

/** Who the flag is on for, the last added first. */
function Chosen({ flag }: { flag: FeatureFlag }) {
  const targets = useInfiniteQuery({
    queryKey: queryKeys.flagTargets(flag.id),
    queryFn: ({ pageParam, signal }) => api.listFlagTargets(flag.id, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next,
    retry,
  })
  const drop = useFlagWrite((targetId: string) => api.removeFlagTarget(targetId))

  if (targets.error) return <ErrorNotice error={targets.error} />
  if (!targets.data) return <p className={styles.none}>Loading…</p>
  const rows = targets.data.pages.flatMap((page) => page.items)
  if (rows.length === 0) {
    return <p className={styles.none}>Nobody yet. Type a name above to add a person or project.</p>
  }

  return (
    <>
      <ul className={styles.targets}>
        {rows.map((target) => (
          <li key={target.id} className={styles.target}>
            <span className={styles.who}>{target.name}</span>
            <span className={styles.note}>{target.person_id ? 'Person' : 'Project'}</span>
            <Button
              variant="ghost"
              small
              aria-label={`Remove ${target.name}`}
              disabled={drop.isPending && drop.variables === target.id}
              onClick={() => drop.mutate(target.id)}
            >
              Remove
            </Button>
          </li>
        ))}
      </ul>
      {targets.hasNextPage && (
        <div className={styles.more}>
          <Button
            small
            disabled={targets.isFetchingNextPage}
            onClick={() => void targets.fetchNextPage()}
          >
            {targets.isFetchingNextPage ? 'Loading…' : 'Show more'}
          </Button>
        </div>
      )}
    </>
  )
}

interface FoundProps {
  flag: FeatureFlag
  typed: string
  /** What is being searched for: `typed`, as it was a moment ago. */
  q: string
}

/** The projects and people whose names hold what was typed, ticked where the flag is on. */
function Found({ flag, typed, q }: FoundProps) {
  const projects = useFlagSearch(flag, 'projects', q)
  const people = useFlagSearch(flag, 'people', q)

  const error = projects.error ?? people.error
  if (error) return <ErrorNotice error={error} />
  if (!projects.data || !people.data) return <p className={styles.none}>Searching…</p>

  // While the answer to `typed` is on its way these are the answer to less of
  // it. Only the rows that still match are shown, so that nobody ticks a row
  // that is about to become another.
  const waiting = q !== typed || projects.isPlaceholderData || people.isPlaceholderData
  const matching = (rows: FlagSubject[]) =>
    rows.filter((row) => row.name.toLowerCase().includes(typed.toLowerCase()))

  const groups = [
    {
      kind: 'projects',
      title: 'Projects',
      note: 'everyone working in it',
      page: projects.data,
      rows: matching(projects.data.items),
    },
    {
      kind: 'people',
      title: 'People',
      note: 'in every project',
      page: people.data,
      rows: matching(people.data.items),
    },
  ] as const
  const shown = groups.filter((group) => group.rows.length > 0)
  if (shown.length === 0) {
    return (
      <p className={styles.none}>{waiting ? 'Searching…' : 'No person or project by that name.'}</p>
    )
  }

  return shown.map(({ kind, title, note, page, rows }) => (
    <fieldset key={kind} className={styles.group}>
      <legend className={styles.legend}>
        {title}
        <span className={styles.note}>{note}</span>
      </legend>
      {rows.map((subject) => (
        <SubjectRow key={subject.id} flag={flag} subject={subject} kind={kind} />
      ))}
      {page.next && !waiting && (
        <p className={styles.none}>
          The first {page.items.length} are shown. Type more of the name to narrow it.
        </p>
      )}
    </fieldset>
  ))
}

function useFlagSearch(flag: FeatureFlag, kind: FlagSubjectKind, q: string) {
  return useQuery({
    queryKey: queryKeys.flagSearch(flag.id, kind, q),
    queryFn: ({ signal }) => api.searchFlagSubjects(flag.id, kind, q, signal),
    // The last results stay up while the next are fetched, rather than blinking.
    placeholderData: keepPreviousData,
    // Until typing has first paused there is nothing to search for.
    enabled: q !== '',
    retry,
  })
}

/** `value`, once it has stopped changing for a moment. */
function useSettled(value: string): string {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), SEARCH_AFTER_MS)
    return () => window.clearTimeout(timer)
  }, [value])
  return settled
}

interface SubjectRowProps {
  flag: FeatureFlag
  subject: FlagSubject
  kind: FlagSubjectKind
}

/** One person or project, ticked where the flag is on for them. Saved as it is ticked. */
function SubjectRow({ flag, subject, kind }: SubjectRowProps) {
  const tick = useFlagWrite(async (on: boolean) => {
    if (!on) return subject.target_id && api.removeFlagTarget(subject.target_id)
    return api.addFlagTarget(
      flag.id,
      kind === 'people' ? { person_id: subject.id } : { project_id: subject.id },
    )
  })

  return (
    <label className={styles.choice}>
      <input
        type="checkbox"
        checked={tick.isPending ? tick.variables : subject.target_id !== null}
        // Not `disabled`, which would drop the keyboard's place in the list.
        aria-busy={tick.isPending}
        onChange={(event) => {
          if (!tick.isPending) tick.mutate(event.target.checked)
        }}
      />
      {subject.name}
    </label>
  )
}
