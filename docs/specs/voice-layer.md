# Voice layer

Talk to the board, and let Cylist listen to a meeting and keep the board up to
date. Design: [Cylist voice layer](https://claude.ai/artifact/KpVwFSgzAxXC1R7BZ8BPow#page-dcb81aee8d83)
(three screens: Main, Scope, Meeting). The design decides layout, copy and
behaviour, except where *Changes to the design* below says otherwise. Its
"Prototype only" strips, mock chips and sample people are not product.

Voqalize carries the audio, speech recognition, turn-taking and spoken voice.
Gemini is the language model. Cylist decides what may happen and does it.

## Problem

- Someone at the board has to click through columns, goals, sessions and reports
  to answer "what's blocked?", and stop what they are doing to move a card.
- After a meeting, somebody writes up what was agreed and edits the cards by
  hand, or nobody does.

## Outcome

- **Board voice.** A person presses a mic, asks a question or gives an
  instruction, and hears the answer while the screen shows what it is about.
  Nothing is written until they say yes or press the button.
- **Meetings.** One microphone in the room. Cylist never speaks. It writes down
  what was said and applies clear decisions to the board at once, each with
  Undo, and asks on screen when it is unsure.
- Voice can do nothing the signed-in person could not do themselves. Where its
  keys are not configured, the feature is not there.

## Scope

Board voice, a Meetings area per project, the HTTP routes behind both, and
deployment to dev slot 1. English only.

| | Board voice | Meeting |
|---|---|---|
| **Open** (no confirmation) | A card, a goal, any of my projects' boards, any project area, Today, a day report | – |
| **Ask** (reads only) | Cards, what is blocked, goals, agent sessions, what team agents handed over and where a workflow is, my cards due today, a day report, and a doubt about the product or the engineering, from the project's docs | – |
| **Writes** | After a yes: move a card, comment, create a card, unblock a card, answer an agent's question, put a team agent on a card, start a workflow, approve a handover | At once, with Undo: comment, add a checklist item, set a due date, set an assignee, block or unblock, create a card for a named person |
| **Asks on screen first** | – | A task with no named owner, an unclear card, an answer to a waiting agent |
| **Never** | Delete, vault, deploys and merges, sharing and permissions, an agent's *permission* prompt | The same, and also moving, finishing or cancelling cards |

Board voice knows who is speaking by the sign-in: each turn the model is told
their name and the members of the project they are on, so "me" is them and a
misheard name is matched against real ones.

- **Unblocking** makes a blocked card active. The reason and whoever it waits on
  are read back. A card on hold is not blocked, and blocking is still done on the
  card.
- **A new card** needs a description. If none was said, voice asks for one, and
  "there isn't one" is an answer.
- **Tagging.** A comment can tag members, on an existing card or as the first
  comment on a new one, made with it by one yes. A name matching nobody or two
  people is asked about.

- **Team agents.** One can be put on a card, or a card sent through a saved
  workflow; with one workflow on the project it need not be named. Approving a
  handover sends the card to the next agent, with a note if one was said. That
  is not a permission: what an agent asks to run is still allowed on the card
  only. Sending a step back, and cancelling, are done on the card.

- **A doubt about the product or the engineering** is answered from the project's
  docs and nothing else. The question goes through the same search as `ask_docs`
  and the Docs page: jev-docs picks the section that answers it, of Product or of
  Engineering, and reads it back against the question. Only a section that passes
  is answered from. The doc is named and opened at that section. When none
  passes, it says the docs don't answer that and names the closest one without
  reading it out. It takes a few seconds, and can be spoken over. Where a project
  has twelve docs or fewer, everything the search may need to ask is asked at
  once, as somebody is waiting to hear.

For anything else, board voice says where in Cylist to do it. A meeting leaves
the line in the transcript and changes nothing.

**Not in scope:** telling voices apart, joining Zoom or Meet calls, audio
recording, languages other than English, typed questions, meeting summaries,
searching transcripts, voice on Android, new CLI commands or MCP tools.

## Changes to the design

| Design | Product | Why |
|---|---|---|
| Avatar and name on every transcript line | The time only (`2:05`), in the same narrow left column. A line is one stretch of speech, which may hold more than one voice | One shared mic; no speaker is ever guessed |
| Source "Rahul, 2:05" under a change | "Heard at 2:05" | Same |
| "I'll take the load test, Tuesday." creates a card | "Rahul will take the load test, Tuesday." On the before screen, the "Asks you on screen" row adds: "Also when someone says 'I'll take it': it cannot tell voices apart." | An owner needs a name said aloud |
| People in the header | "Who is here", chosen by whoever starts; optional | A person's claim, not a guess |
| Comment "Rahul reviewed #238…" | "From the meeting 'Platform sync': #238 is good, wants the scrape interval in the docs." | Comments state what was said, not who said it |
| Told the waiting agent, with Undo | A question first: "Tell the agent: page #ops?" with **Send** and **Not now** | An agent that has carried on cannot be untold, and everything a meeting adds must be undoable |
| "everyone in the call is told it's listening" | "Tell the room it is listening." | Cylist is not in a call and cannot tell anyone |
| "pick a question below", "Pick another question to interrupt" | "Say something", "Speak to interrupt" | The chips were prototype scaffolding |

## Flows

### Board voice

1. The mic sits half hidden at the right edge of every signed-in page. The first
   press slides it out, the next starts a session, the next ends it. The arrow
   tucks it away. Pressing is a toggle, not press-and-hold.
2. While the session is on, the screen edge glows: listening, thinking or
   speaking, as on the Scope screen. The bubble shows the state, the person's own
   last words, what is being looked at, the lookup being made, and the
   "Highlight what it looks at" switch. That switch is remembered per browser.
3. Answers are spoken and never captioned. As it speaks, the card, row or section
   it is talking about is outlined and scrolled into view. The person can
   interrupt by speaking.
4. For a write it opens the card (or a draft of the new card), reads the change
   back and shows "Voice asks: move CYLIST-195 to Done?" with **Cancel** and
   **Move to Done** (or **Comment**, **Create card**, **Unblock**, **Send answer**,
   **Run UX**, **Start workflow**, **Approve**).
5. "Yes" or the button writes it, and the voice says what happened. "No",
   **Cancel**, Escape, a different request, or the session ending drops it.
   Only one change waits at a time.

A yes counts only for a change read back in an **earlier** turn, so one sentence
can never both ask and confirm. A "yes, but…" is a new request and is read back
again. If what was read back is no longer true when the yes arrives (the card
moved, its status or open work changed, the agent's question closed), nothing is
written; it says what changed and asks again. If it is already so, it says so.

### Meeting

1. **Meetings** joins the project's tabs and sidebar. Its page lists meetings,
   newest first (title, date, length, number of changes, open questions), with
   **New meeting**. Empty: "No meetings yet."
2. **Before.** The title is editable and defaults to "<project name> meeting".
   "Who is here" offers the project's members, with the starter chosen. The four
   examples follow. Below them: "It never speaks during the meeting. Tell the
   room it is listening. You can undo anything it adds." and "Speech is turned
   into text by Voqalize and read by Gemini. No audio is kept. Everyone on this
   project can read the transcript, which is deleted after 90 days." The meeting
   is created only when **Start listening** is pressed.
3. **Live.** What was said on the left, what Cylist did on the right, cards in the
   rail (changed ones first). The words behind a change are highlighted. The clock
   counts time spent listening. The view follows new lines until the reader
   scrolls up.
4. **Pause** ends the voice session and releases the microphone. **Resume** starts
   a new session on the same meeting.
5. **End meeting** shows **Changes**, grouped by card, and **Transcript**. Undo and
   questions still work after the end, with no time limit.

Only the person who started a meeting can start, pause or resume it. That person
or a project Admin can end or delete it. Others on the project can open it live
and see lines and changes arrive. Deleting a meeting removes its transcript and
change list; the cards keep what was done.

**Matching.** People are matched against the project's members, preferring "who is
here"; cards against the project's open cards. No match, or more than one, is a
question, never a guess. Only a short list of plain sentences changes the board
("Rahul will take the load test", "it is due Friday"); the list is
`backend/app/voice/meeting/forms.py`. Anything else that sounds like work is a
question. Dates are read in the starter's time zone; "Tuesday" is
the next Tuesday after today. A new card goes in the first column, like any other.

**Questions** share one block, in line and repeated on the Changes view. The
"N questions for you" button jumps to the first.

| Question | Choices |
|---|---|
| "Nobody took this one. Add 'Check the staging certificate'?" (with the date, if one was heard) | Each person here, **Someone else…**, **Not a task** |
| "Which card is this about?" | Up to four cards, **None of these** |
| "Is this about LAB-3?" (one card, but the rest was not said clearly enough to write) | That card, **None of these** |
| "Tell the agent: page #ops?" | **Send**, **Not now** |

A refusal leaves "Left out" with **Change**, which asks again. The first answer
wins; a second person is told it is already answered.

A later line can settle a question too: "Someone should check the certificate."
"Rahul will." The question closes with the change that line makes, and says what
settled it without naming anybody as having answered. An agent is still told
nothing until somebody presses **Send**.

### What Undo reverses

Undo works on one change block, all of it or none of it, and **Put back** applies
the same block again. Both are ordinary writes by whoever presses them.

| Change | Undo | Refused when |
|---|---|---|
| Comment | Deletes the comment | – |
| Checklist item | Removes it | It was ticked, renamed or cancelled since |
| Due date, assignee | Restores the previous value | It is no longer the value this change set |
| Assignee, when the previous one has left the project | – | Always, with the whole block: "Not undone. Aditi is no longer on this project." |
| Blocked / active | Restores the previous status, reason and people waited on | The status, reason or people changed since |
| New card | Deletes the card. This meeting's later changes to it are struck through with it | Anything outside this meeting has touched the card |

**Put back** is refused in the same way when somebody the block gave a card to has
left the project: "Not put back. Rahul is no longer on this project." People a
card was waiting on who have left are left out, in both directions.

A refusal changes nothing and says who changed what: "Not undone. Aditi set the
due date to 5 Jan since." If a later change in the same meeting set the same
field, that one must be undone first. If the target is already gone, the block is
simply marked undone. Putting back a new card makes a new card with a **new
reference**, because references are never reused. Undo cannot recall webhooks or
notifications already sent, and both the change and its undo stay in the card's
history.

### When things go wrong

| Case | What happens |
|---|---|
| Voice not configured | No mic and no Meetings entry. Starting is refused with 503 `voice_off`. Existing meetings can still be read |
| Microphone denied or missing | No session starts, no meeting is created, nothing glows: "Cylist can't use the microphone. Allow it in your browser's site settings, then try again." |
| Connecting | "Connecting" shows; the glow waits until the mic is live |
| Network drop | Board voice ends and any waiting change is dropped: "Voice lost its connection. Nothing was changed." If a yes had already been given, it instead says whether the change was made; if that cannot be read either, it says which card to open to see. A meeting becomes Paused: "Connection lost. Nothing is being heard." with **Resume** |
| Voqalize or our brain unreachable, busy or out of credit | "Voice isn't available right now. Try again in a minute." |
| The docs cannot be searched, or take over 20 seconds | "I couldn't search the docs just now. Try again in a minute." Voice stays on |
| Gemini is slow to start | After 1.5 seconds another model is asked as well, and after 3 the first one again. Whichever answers first is heard; the others are stopped |
| Gemini calls a tool wrongly | It is told what was wrong and asked once more. Only then: "I didn't get that. Could you say it another way?" |
| Gemini fails, or nothing answers in 10 seconds | Board voice says it could not do that and stays on. A meeting keeps the line and marks it "Not checked" |
| One-hour limit | At 55 minutes: "Voice stops in 5 minutes." At the hour board voice ends, and a meeting becomes Paused with **Resume** |
| Silence | Board voice ends after two minutes. A meeting stays on |
| Already on in another tab | Starting board voice moves it here and ends it there. While a meeting is live, starting anything else is refused, naming the meeting |
| Not allowed by role or board rule | Board voice says the server's reason. A meeting shows "Not changed" with the reason. Nothing is retried |
| Page closed during a meeting | It becomes Paused. A meeting paused for 12 hours ends itself |

## Permissions, trail and privacy

- **Who.** Any signed-in person may use board voice, and anyone on a project may
  start a meeting there. The bootstrap session belongs to nobody and gets no
  voice. No new role permission or token scope.
- **Fences.** Every read and write is checked as that person **when it happens**:
  membership, role permissions, column rules, scopes. Undo, Put back and answering
  need the same permissions as making the change by hand (`tasks`, `comments`;
  deleting a comment stays with its author or an Admin).
- **Non-members** get the same 404 as for a project that does not exist, on every
  meeting route and by voice.
- **Trail.** Card changes use the existing verbs, recorded under the person whose
  session it was, or whoever pressed the button. History lines end "by voice" or
  "in the meeting 'Platform sync'". New verbs: `meeting.started`, `meeting.ended`,
  `meeting.deleted`. Pauses and questions asked are not recorded.
- **Transcripts.** Text only; recording is explicitly off on every session. Lines
  are deleted 90 days after the meeting ends (a setting); the change list stays.
  Spoken words never go into the activity trail, webhooks, metrics or logs. What a
  comment or card says is the exception, because that text is the change.
- **Third parties.** Voqalize keeps its own copy of the transcript as part of its
  session record, in India, under its own policy, and its docs give no way to
  delete it. Only ids go in the data we attach to a session: no names, titles or
  addresses. Card text goes to Gemini, and so does the section of a doc that
  answers a question; the question itself goes to jev, with the docs it is routed
  over, as one typed on the Docs page does. Vault contents, file contents and
  anything above the person's clearance never do.
- **Keys** stay on the server. The browser holds only the short-lived session
  token.

## Clients

| Client | Gets |
|---|---|
| **HTTP** | Everything: whether voice is on; start a board session; confirm or cancel a waiting change; list, start, read, pause, resume, end and delete meetings; read lines, changes and questions; undo, put back, answer, ask again. A client that brings its own microphone can use them all |
| **Web** | Both features |
| **Android** | No screens. The committed OpenAPI snapshot is refreshed, and `Tokens.kt` if `tokens.css` gains a colour |
| **CLI, MCP** | Nothing new. Agents already have every board action as tools, and can read meetings over HTTP |

## Acceptance criteria

*Configuration*

- **AC1** With any required key missing, the app boots, no page shows a mic or a
  Meetings entry, and starting a session answers 503 `voice_off`.
- **AC2** After deployment dev1 has voice, while dev2–5, staging and production
  show none and hold no voice keys.
- **AC3** No Voqalize or Gemini key appears in the built bundle, any API response,
  the log or git.
- **AC4** Every session is started with recording off, and the data attached to it
  holds only ids.
- **AC5** On dev1 a voice session connects in a browser with no
  Content-Security-Policy violation in the console.

*Board voice*

- **AC6** The mic slides out, starts, stops and tucks as in *Board voice* step 1.
  When a session ends, the browser's microphone track is stopped and the glow is gone.
- **AC7** Listening, thinking and speaking each show a different edge and label;
  idle shows neither.
- **AC8** "Open CYLIST-195", "Show the <other project> board", "Go to Today" and
  "Open the <name> goal" each change the screen and write nothing.
- **AC9** "What's blocked?", "How is the <goal> going?", "Which agents are
  working?", "What's on my plate today?" and "Give me yesterday's report" are each
  answered aloud with the numbers and references the API returns.
- **AC10** Each subject it reads is outlined while highlighting is on, and none is
  while it is off. The setting survives a reload.
- **AC11** Its reply is never shown as text. Speaking over it stops it.
- **AC12** Each of the eight writes makes no write request before a yes, shows
  exactly what will change, and is made once after a spoken yes and once after the button.
- **AC13** "Move CYLIST-195 to Done, yes, do it" as one sentence writes nothing and
  leaves the change waiting for a yes.
- **AC14** No, Cancel, Escape, a new request and ending the session each drop the
  waiting change; a later "yes" writes nothing.
- **AC15** If the card changes between the read-back and the yes, nothing is
  written and the new state is read back.
- **AC16** Asked to delete a card, reveal a password, deploy, change a role or
  approve an agent's permission prompt, it writes nothing and says where to do it.
  No such action is available to the model.
- **AC17** With a card's dialog open, the mic, bubble and confirmation still work
  by pointer and by keyboard.

- **AC41** "Unblock CYLIST-195" reads back why it is blocked and on whom, and
  after a yes the card is active. A card that is not blocked is said to be so.
- **AC42** The model is told the speaker's name and the current project's members
  on every turn, and "who's on the team?" is answered from the project.
- **AC43** A card asked for with no description is not read back until one is
  given or declined.
- **AC45** Approving reads back whose handover it is and who goes next, and
  nothing is sent on if that step was run again or decided meanwhile. With
  nothing waiting, it says so.
- **AC46** Starting an agent or a workflow names the agents in order and where it
  stops for approval, and a card that already has an agent is refused.
- **AC47** "How are webhooks retried?" is answered aloud from the section of the
  docs that says so, which opens on that section, and writes nothing. While
  answering, the model may call no tool.
- **AC48** A question the docs do not answer is said to be unanswered, in fixed
  words, without asking the model. So is one they could not be asked, and neither
  the question nor what jev said about it is logged.
- **AC49** A model that does not start to answer, or fails, is covered for by
  another request made beside it, and the answer that comes first is the one heard.
- **AC50** A tool called with its fields bare, or a number for words, is run. One
  called wrongly is asked for again once, and what it was given is not logged.
- **AC44** Tagged members appear as `@Name` in the comment and are named before
  the yes; an unknown name writes nothing.

*Meetings*

- **AC18** Lines appear in order with a time and no name or avatar. No API field
  claims who spoke.
- **AC19** No speech is ever played during a meeting: no greeting, acknowledgement,
  "taking longer" line or idle prompt.
- **AC20** A stretch of speech delivered twice, or again with more words, gives one
  line and one set of changes.
- **AC21** "Rahul will take the load test, Tuesday", with one Rahul on the project,
  creates one card in the first column with that assignee and date, marked New card, with Undo.
- **AC22** "I'll take it, Tuesday", "Someone should check the certificate", and a
  name matching nobody or two people each create nothing and show the owner
  question. A card is never created on the starter by default.
- **AC23** Picking a person creates the card on them; "Not a task" creates nothing
  and "Change" asks again; two simultaneous answers make one card.
- **AC24** Without a card number spoken, a comment, a due date and an unblock land
  on the right card. When two cards fit equally, the card question appears and
  nothing is written.
- **AC25** An answer for a waiting agent is sent only after **Send**.
- **AC26** Small talk makes no change and no question. "Delete CYLIST-195" and
  "Move it to Done" change nothing on the board.
- **AC27** Each row of the Undo table holds: the undo, its refusal with nothing
  changed and the person named, and Put back.
- **AC28** The recap counts changes and cards, leaves out undone ones, and matches
  the board after every Undo and Put back.
- **AC29** Pause stops the microphone track; speech while paused appears nowhere;
  Resume continues the same transcript and clock.
- **AC30** A second member with the meeting open sees new lines and changes within
  3 seconds and has no Start, Pause or Resume.

*Permissions, trail and privacy*

- **AC31** A non-member gets the same 404 on every meeting route as for a project
  that does not exist. Someone removed from the project while speaking can no
  longer read or write it by voice. The bootstrap session sees no mic and is refused.
- **AC32** Someone without `tasks` or `comments` gets the server's reason and no
  write, by board voice, in a meeting, and on Undo.
- **AC33** The history of a card changed by voice names the person and says by
  voice or in which meeting; every new verb has a sentence of its own.
- **AC34** After a meeting with a known phrase in its small talk, that phrase is in
  no activity row, webhook payload or log line.
- **AC35** Lines 90 days past the meeting's end are deleted while the change list
  remains. Deleting a meeting removes lines and changes and leaves its cards as they are.

*Failures, access and size*

- **AC36** Every row of *When things go wrong* behaves and reads as written. A
  meeting that is cut off loses no line, change or question already shown.
- **AC37** With reduced motion set, the glow and bars do not move and the states
  still differ.
- **AC38** Every control is reachable by Tab, works with Enter or Space, shows
  focus and has a name. State changes, new questions and refusals are announced to
  screen readers; the glow is hidden from them.
- **AC39** At 390px wide no page scrolls sideways, each change sits under its
  line, and the mic, bubble, confirmation, questions and meeting controls are all
  visible or reachable by scrolling down.
- **AC40** `make check` passes, including the OpenAPI snapshot, generated types and
  migrations; the CLI, MCP and Android checks pass too.

Model behaviour (AC8, 9, 16, 21–26) is tested in two ways: in text with
Voqalize's test driver, where it runs in CI with a fake model, and with the real
Gemini model on a fixed list of phrases, run by hand and reported. AC5, 6, 11, 19
and 29 need a real session on dev1 with test audio fed to the browser.

## Slices

One pull request to `staging`, built in this order. Everything stays invisible
while voice is off, so each slice is safe alone.

| | Slice | Covers | Needs | Alongside |
|---|---|---|---|---|
| S1 | **Connection.** Settings and off switch, starting a session, the brain connection, content policy, per-slot secrets. Checks the assumptions below on a real session | AC1, 3, 4, 5 | – | S2, S3 |
| S2 | **Meetings, backend.** Tables, routes, fences, changes, Undo and Put back, questions, trail, retention. No voice: changes are fed in through the service | AC18, 23, 27, 30, 31, 33, 35 | – | S1, S3 |
| S3 | **Voice shell, web.** Mic, glow, bubble, switch, confirmation bar, highlighting, against a fake session | AC6, 7, 10, 17, 37 | – | S1, S2 |
| S4 | **Open and ask** | AC8, 9, 10, 11 | S1, S3 | S5, S6 |
| S5 | **Meetings, web.** List, before, live, paused, ended | AC22, 23, 27, 28, 30 on screen | S2's routes, S3's glow | S4, S6 |
| S6 | **Meeting brain.** Silent listening, lines, matching, changes, questions | AC19–26, 29 | S1, S2 | S4, S5 |
| S7 | **Board writes with a yes** | AC12–16, 32 | S4 | S5, S6 |
| S8 | **Failures, access, 390px, docs, dev1** | AC2, 34, 36, 38, 39, 40, then every criterion again | all | – |

S2 owns the only migration. S2 publishes its route shapes first, so S5 can start.
Only one slice at a time regenerates the OpenAPI snapshot.

**Constraints for the builders**

- An agent at Voqalize has one brain address, so **each environment needs its own
  Voqalize agent**; two environments must never share one.
- The five dev slots share `~/cylist-dev-shared/app.env`. Voice keys must not go
  there: they go in a secret that only slot 1 reads.
- Omitting the assignee when creating a card assigns the caller, so a meeting must
  always name one.
- Tools have 20 ms, so writes run outside the turn and must be safe to repeat.
- Dev1 gets a database of its own (the deploy does this for a branch with a new
  migration), so test accounts there do not lock other slots out of the
  deployment password.

**Assumptions S1 must check first**, with the fallback:

1. A brain that never speaks, with acknowledgements, the slow-turn line and the
   idle prompt off, stays silent and connected for a whole meeting. If a repeated
   or longer version of a turn arrives, it replaces the line (AC20).
2. The browser may need `https://signal.voqalize.com` and
   `https://*.prod.voqalize.com` in the content policy. The docs list these for
   hosted agents only. Add what a real session uses and nothing wider.
3. Voqalize documents no partial transcript for the brain. If the browser client
   has none either, a line appears when its stretch of speech ends.
4. How many sessions the account may run at once is not in the docs. A refusal is
   shown as "Voice isn't available right now."

## Open questions, decided

Nobody was available to ask, so the recommended answer was taken for each. Each can
be changed without redoing the rest.

1. **Who can read a transcript?** Everyone on the project, as with everything else
   there, stated before it starts. Alternative: only the starter, those present
   and Admins.
2. **How long is it kept?** 90 days after the meeting, as a setting.
3. **Is Voqalize's own copy acceptable?** Yes for dev1. **Decide this again before
   production**, along with asking Voqalize about deletion.
4. **Does a meeting move cards?** No. A move can finish a card and trigger deploy
   hooks, which Undo cannot recall.
5. **Does a meeting answer agents at once, as drawn?** No, it asks first.
6. **What does undoing a new card do?** Deletes it, if nobody else has touched it.
   Alternative: cancel it, which leaves misheard cards behind.
7. **Is starting a meeting its own permission?** No, any member may.
8. **Does a meeting continue past an hour by itself?** No, it pauses and needs one
   press.
