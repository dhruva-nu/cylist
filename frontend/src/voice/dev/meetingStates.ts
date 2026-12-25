/**
 * Meetings to look at, for the development page.
 *
 * `?meeting=` picks the one to begin with, which is then at
 * `/p/<project>/meetings/m1`. The cards named in it are ATL's, from
 * `make seed`; on another project it still draws, with cards that cannot be
 * opened.
 */

import { API_BASE } from '../../api/http'
import type { MeetingPerson } from '../../api/meetingTypes'
import { FakeMeetings, part } from '../../routes/meetings/testing/fakeMeetings'

const CARDS = {
  schema: { task_reference: 'ATL-41', task_title: 'Design ledger event schema' },
  webhooks: { task_reference: 'ATL-35', task_title: 'Stripe webhook idempotency' },
  invoices: { task_reference: 'ATL-30', task_title: 'Invoice PDF rendering' },
  auth: { task_reference: 'ATL-19', task_title: 'Auth middleware for billing routes' },
}

async function read<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`)
  if (!response.ok) throw new Error(`${path} answered ${response.status}`)
  return (await response.json()) as T
}

/** Everything the talk in the design comes to, and one of each thing it leaves out. */
async function platformSync(fake: FakeMeetings, people: MeetingPerson[]): Promise<void> {
  const [me, aditi, rahul] = people
  const meeting = { meeting_id: fake.meetings[0]?.id ?? '' }
  const ids = Object.fromEntries(
    await Promise.all(
      Object.entries(CARDS).map(async ([name, card]) => {
        const found = await read<{ id: string }>(`/tasks/${card.task_reference}`).catch(() => null)
        return [name, { ...card, ...meeting, task_id: found?.id ?? null }] as const
      }),
    ),
  )

  fake.say('Okay, is everyone here? Let’s start with the platform things.', { heard_ms: 4_000 })
  const review = fake.say(
    'I went through 238, the schema is good. I only want the versioning rule written down in the docs, then it can go.',
  )
  fake.change(review, {
    ...ids.schema,
    quote: 'the schema is good. I only want the versioning rule written down in the docs',
    parts: [
      part('comment', {
        text: 'From the meeting ‘Platform sync’: the schema was reviewed and is good. The versioning rule should be in the docs.',
      }),
      part('checklist', { text: 'Write the versioning rule down in the docs' }),
    ],
  })
  const slip = fake.say('Two endpoints left on the webhooks, so it’ll slip to Monday.')
  fake.change(slip, {
    ...ids.webhooks,
    quote: 'it’ll slip to Monday',
    parts: [part('due_date', { before: '2026-12-18', after: '2026-12-21' })],
  })
  fake.say('Fine by me.')
  const load = fake.say(
    `We need a load test on the new ingress. ${rahul?.name} will take it, Tuesday.`,
  )
  fake.change(load, {
    ...meeting,
    quote: `${rahul?.name} will take it, Tuesday.`,
    is_new_card: true,
    task_id: 'new-card',
    task_reference: 'ATL-58',
    task_title: 'Load test the new ingress',
    parts: [
      part('assignee', { after: rahul?.name ?? '' }),
      part('due_date', { after: '2026-12-22' }),
    ],
  })
  const fonts = fake.say('The invoices are still stuck, finance hasn’t sent us the fonts.')
  fake.change(fonts, {
    ...ids.invoices,
    quote: 'finance hasn’t sent us the fonts',
    parts: [
      part('status', {
        before: 'active',
        after: 'blocked',
        text: 'Finance has not sent the fonts',
        waiting_on: [aditi?.name ?? ''],
      }),
    ],
  })
  const cancel = fake.say('And cancel the auth one, nobody needs it.')
  fake.change(cancel, {
    ...ids.auth,
    quote: 'cancel the auth one',
    status: 'not_changed',
    reason: 'A meeting can’t cancel a card. Do it on the board.',
    parts: [part('status', { before: 'active', after: 'cancelled' })],
  })
  const someone = fake.say('Someone should check the staging certificate, it runs out on Tuesday.')
  fake.ask(someone, {
    ...meeting,
    quote: 'Someone should check the staging certificate',
    due_date: '2026-12-22',
    people: people.slice(0, 3),
  })
  void me
}

/** Two that somebody went on to answer by talking, and one that was asked again, better. */
function settledByTalking(fake: FakeMeetings): void {
  const meeting_id = 'm1'
  const settled = { meeting_id, status: 'settled' } as const
  const dashboards = fake.say('And somebody has to look at the dashboards.')
  const who = fake.ask(dashboards, {
    ...settled,
    quote: 'somebody has to look at the dashboards',
    title: 'Look at the dashboards',
    answer: 'Rahul',
  })
  const rahul = fake.say('Rahul can do that one.')
  who.change_id = fake.change(rahul, {
    meeting_id,
    question_id: who.id,
    quote: 'Rahul can do that one',
    is_new_card: true,
    task_id: 'dashboards',
    task_reference: 'ATL-59',
    task_title: 'Look at the dashboards',
    parts: [part('assignee', { after: 'Rahul' })],
  }).id
  fake.ask(fake.say('The invoices one is blocked, the PDF thing.'), {
    ...settled,
    kind: 'card',
    text: 'Which card is blocked?',
    title: null,
    quote: 'The invoices one is blocked',
    answer: 'ATL-30',
  })
}

type Setup = (fake: FakeMeetings, people: MeetingPerson[]) => Promise<void> | void

/** What `?meeting=` can be. Each begins with one meeting, `m1`. */
const SETUPS: Record<string, Setup> = {
  none: () => undefined,
  live: async (fake, people) => {
    fake.meeting({ people, started_by: people[0] ?? null })
    await platformSync(fake, people)
  },
  watched: async (fake, people) => {
    fake.meeting({ people, started_by: people[1] ?? null })
    await platformSync(fake, people)
  },
  empty: (fake, people) => void fake.meeting({ people, started_by: people[0] ?? null }),
  questions: async (fake, people) => {
    fake.meeting({ people, started_by: people[1] ?? null })
    await platformSync(fake, people)
    const meeting_id = 'm1'
    const which = fake.say('Move the due date on the ledger one to Monday.')
    fake.ask(which, {
      meeting_id,
      kind: 'card',
      text: 'Which card is this about?',
      title: null,
      people: [],
      quote: 'Move the due date on the ledger one to Monday',
      cards: Object.entries(CARDS).map(([id, card]) => ({
        id,
        reference: card.task_reference,
        title: card.task_title,
      })),
      parts: [part('due_date', { after: '2026-12-21' })],
    })
    const page = fake.say('Tell the agent yes, page ops.')
    fake.ask(page, {
      meeting_id,
      kind: 'agent',
      text: 'Tell the agent: page #ops?',
      title: null,
      people: [],
      quote: 'page ops',
      cards: [{ id: 'webhooks', reference: 'ATL-35', title: CARDS.webhooks.task_title }],
    })
    fake.say('Anything else?', { state: 'not_checked' })
    fake.say('No, I think that’s it.', { state: 'checking' })
  },
  paused: async (fake, people) => {
    fake.meeting({
      people,
      phase: 'paused',
      pause_reason: 'pressed',
      started_by: people[0] ?? null,
    })
    await platformSync(fake, people)
  },
  'cut off': async (fake, people) => {
    fake.meeting({
      people,
      phase: 'paused',
      pause_reason: 'connection_lost',
      started_by: people[0] ?? null,
    })
    await platformSync(fake, people)
  },
  settled: (fake, people) => {
    fake.meeting({
      people,
      phase: 'paused',
      pause_reason: 'pressed',
      started_by: people[0] ?? null,
    })
    settledByTalking(fake)
  },
  ended: async (fake, people) => {
    fake.meeting({ people, phase: 'ended', started_by: people[0] ?? null })
    await platformSync(fake, people)
  },
  deleted: async (fake, people) => {
    fake.meeting({
      people,
      phase: 'ended',
      started_by: people[0] ?? null,
      transcript_deleted_at: '2027-03-18T06:00:00Z',
    })
    await platformSync(fake, people)
    fake.lines.length = 0
    fake.changes.forEach((change) => Object.assign(change, { line_id: null, quote: null }))
  },
  'nothing changed': (fake, people) => {
    fake.meeting({ people, phase: 'ended', started_by: people[0] ?? null })
    fake.say('Quick one: does Friday still work for everybody?')
    fake.say('It does.')
  },
  // Every length at its limit, and more of everything than a screen holds.
  long: async (fake, people) => {
    fake.meeting({
      people,
      started_by: people[0] ?? null,
      listened_ms: 3_723_000,
      title: 'The weekly platform and billing sync, with everybody who was on the cutover call',
    })
    await platformSync(fake, people)
    for (let index = 0; index < 400; index += 1) {
      const line = fake.say(
        index % 7 === 0
          ? 'And another thing about the retries, because it goes on for longer than fits on one line and somebody has to say all of it before anybody else gets a word in, https://example.com/a/very/long/address/that/has/nowhere/to/break/in/it/at/all.'
          : 'Right, and after that the next one.',
      )
      if (index % 20 === 0) {
        fake.change(line, {
          meeting_id: 'm1',
          is_new_card: true,
          task_id: `many-${index}`,
          task_reference: `ATL-${100 + index}`,
          task_title:
            'Back off properly when the payment provider answers 429 in the middle of a batch run',
          parts: [part('assignee', { after: people[1]?.name ?? '' })],
        })
      }
    }
  },
  list: async (fake, people) => {
    const started_by = people[0] ?? null
    fake.meeting({ people, phase: 'paused', pause_reason: 'pressed', started_by })
    await platformSync(fake, people)
    fake.meeting({
      people,
      phase: 'ended',
      started_by,
      title: 'The weekly platform and billing sync, with everybody who was on the cutover call',
      listened_ms: 3_723_000,
      change_count: 1,
      card_count: 1,
    })
    fake.meeting({ people, phase: 'ended', started_by, title: 'Retro' })
    fake.meeting({ people, started_by, title: 'Stand-up' })
  },
}

/** The server for `?meeting=`, ready to be asked. */
export async function meetingsAt(name: string, projectKey: string): Promise<FakeMeetings> {
  const setup = SETUPS[name]
  if (!setup)
    throw new Error(`No such meeting: ${name}. There is ${Object.keys(SETUPS).join(', ')}.`)
  const [me, { members }] = await Promise.all([
    read<{ person: MeetingPerson }>('/me'),
    read<{ members: MeetingPerson[] }>(`/projects/${projectKey}/members`),
  ])
  const people = [me.person, ...members.filter(({ id }) => id !== me.person.id)]
  const fake = new FakeMeetings(me.person, people)
  await setup(fake, people)
  fake.meetings.forEach((meeting) => (meeting.project_key = projectKey))
  return fake
}
