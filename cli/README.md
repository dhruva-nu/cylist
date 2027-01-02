# `cylist` — the command line

Everything the web app can do, from a terminal. This package talks to the
Cylist HTTP API over `/api/v1` and imports nothing from `backend/`; if a
command here works, the API is genuinely enough on its own.

```
uv sync
uv run cylist --help
```

To install it on your PATH rather than running it through `uv run`:

```
uv tool install .
```

## Setting up, in one command

From a machine that has never seen a board and has none of this installed,
one line is the whole of it — no clone, no `make`, nothing outside your home
directory and nothing needing `sudo`:

```
# Linux and macOS
curl -fsSL https://raw.githubusercontent.com/dhruva-nu/cylist/main/scripts/install.sh \
  | sh -s -- --url https://cylist.example.ts.net
```

```powershell
# Windows PowerShell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/dhruva-nu/cylist/main/scripts/install.ps1))) `
  -Url https://cylist.example.ts.net
```

The PowerShell invocation looks like that, rather than `irm … | iex`, because
`iex` on a piped string has nowhere to put `-Url`. Saved to a file it is the
ordinary `.\install.ps1 -Url …`.

Both scripts install [uv](https://docs.astral.sh/uv/) if it is missing,
install this CLI and the `cylist-mcp` server from the repository, and then run
the command below. `--ref` installs from a branch or tag rather than `main`,
and `--repo` from a fork; the MCP server is always taken from the same ref as
the CLI, so a machine cannot end up with halves from two branches.

With the CLI already installed, that last step on its own is:

```
cylist setup
```

It finds
the server, asks for your email and password **once**, mints an agent token
(the scopes the server names: the board and the vault) named after this machine, stores it `0600`, installs Claude Code's lifecycle
hooks and the `/work` command, and registers the Cylist MCP server. Run it
again after a reinstall and it re-points everything at where things are now —
without asking for the password, because a token that already works is kept.

```
$ cylist setup
Cylist owner password for http://localhost:8000 (input is hidden).
Password:
Cylist at http://localhost:8000 (dev), also on https://cylist.in.
Minted 'my-laptop agent' with read, write.
Wrote /home/you/.config/cylist/config.toml (mode 0600 — owner only).
Claude Code hooks in /home/you/.claude/settings.json: SessionStart, UserPromptSubmit, PostToolUse, Stop, Notification, SessionEnd.
Wrote /home/you/.claude/commands/work.md — type /work <REF> in a session.
Wrote /home/you/.claude/commands/cylist-setup.md — type /cylist-setup <KEY> in any repository.
Registered the 'cylist' MCP server (user scope).

Open a new Claude Code session, then 'cylist work <REF>' or /work <REF>.
```

From a clone, `make agent` does the `uv tool install` first and then this.

| Flag | For |
|---|---|
| `--url URL` | a server that is not `http://localhost:8000` |
| `--password-stdin` | provisioning scripts |
| `--scope user\|project\|local` | which Claude Code scope the MCP server goes in (default `user`) |
| `--no-hooks`, `--no-mcp` | configure the token and nothing else |
| `--mcp-dir PATH` | where the MCP server lives, if it cannot be found |
| `--mcp-source URL` | where to install it from when it cannot be found at all |
| `--no-install` | never fetch anything; print what to run instead |

**Where the MCP server comes from.** Three answers, in this order: whatever
`cylist-mcp` is on your PATH; an `mcp` directory beside the CLI, which a clone
has; and otherwise `uv tool install` from this repository, because a machine
that installed the CLI from git has a checkout of nothing. That last case is
the ordinary one for a laptop joining a board, and it used to end the command
with "could not find the MCP server" and a piece of homework. `--mcp-source`
points it at a fork, and `CYLIST_MCP_SOURCE` does the same from the
environment — which is how the bootstrap scripts keep the CLI and the server
on one ref.

**Why it asks for the password rather than a token.** Minting a token needs the
`admin` scope, and your own session already grants everything. So setup
borrows a session with it, mints the narrow token an agent should hold, and
revokes the session on the way out — nobody has to keep an `admin` token around
in order to hand out narrow ones.

**The MCP registration holds no credential.** The MCP server reads this same
0600 file. A token used to be copied into the `env` block of a `.mcp.json` in
the repository, which is how live credentials get committed by accident.

## One server, several addresses

A server is often reachable more than one way — `localhost` on the machine it
runs on, a tailnet name from your laptop, a public hostname from anywhere.
`cylist setup` asks the server which (`GET /setup`) and stores **all** of them:

```toml
url = "http://localhost:8000"
urls = ["http://localhost:8000", "https://cylist.in"]
token = "cyl_…"
```

Every request tries them in order and moves on only when it cannot *connect*;
the one that answers is used for the rest of the command and remembered for
half an hour. So a laptop set up at home keeps working from a café, and goes
back to the fast local address when it comes home — no reconfiguration, and
nothing to think about. `cylist whoami` names the address that actually
answered.

Only a failure to connect moves down the list. A timeout *after* the connection
was made might mean a write that was applied and whose response was lost, and
re-sending that could create a second card.

## Getting a token by hand

`cylist login` is the older path, for a token you have been given rather than
one minted for you. To mint one yourself, from a credential that already holds
`admin`:

```
curl -sX POST http://localhost:8000/api/v1/tokens \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"my laptop","scopes":["read","write"]}'
```

`cylist login` reads it from a prompt that does not echo, checks it against
`GET /me`, and only then writes it to disk:

```
$ cylist login --url http://localhost:8000
Paste an API token for http://localhost:8000 (input is hidden).
Token:
Signed in to http://localhost:8000 as my laptop.
Scopes: read, write
Token written to /home/you/.config/cylist/config.toml (mode 0600 — owner read/write only).
```

`cylist login --token-stdin` reads it from stdin instead, for provisioning
scripts. It asks the server for its other addresses too, so a login is not a
quieter way of throwing that list away.

### Where configuration comes from

First match wins:

| Source | Sets |
|---|---|
| `--url` | the server URL, and then it is the only one tried |
| `CYLIST_URL`, `CYLIST_TOKEN` | both; `CYLIST_URL` is likewise the only one tried |
| `~/.config/cylist/config.toml` (or `$XDG_CONFIG_HOME/cylist/`) | both, including the address list |
| built-in default | `http://localhost:8000` |

Naming a server means *that* server: quietly reaching a different one because
the named one was down would be the opposite of what was asked.

The config file is created with mode `0600` — owner read/write only — and
re-tightened on every write, so a file that already existed with looser
permissions does not stay that way.

**There is no `--token` flag, deliberately.** A token in an argument is written
to your shell history, is visible in `ps` for the life of the process, and is
captured by any shell trace. The environment variable and the 0600 file are
both strictly better, and leaving the flag out means nobody reaches for the
worse option because it was closer to hand.

## Commands

```
cylist projects [ls] [--all]           cylist project show ATL
cylist project new --key ATL --name "Atlas migration"
cylist project members ATL [--add NAME] [--remove NAME]

cylist board ATL                       columns, side by side

cylist tasks ls ATL [--status blocked] [--assignee "Aditi K"] [--column "In progress"]
cylist task show ATL-41
cylist task history ATL-41 [--page 1] [--per-page 10]
cylist task new ATL --title … --description … --type feature --due 2026-03-31 --assignee "Aditi K"
cylist task move ATL-41 --column "In progress" [--position 0]
cylist task status ATL-41 blocked --reason "…" --waiting-on "Lena W"
cylist task comment ATL-41 "…"

cylist goals ls ATL [--open]           cylist goals show ATL-G1
cylist goals new ATL --name "Search revamp" --owner PERSON_ID [--target 2026-12-01]
cylist goals link ATL-41 ATL-G1        cylist goals unlink ATL-41
cylist goals status ATL-G1 achieved

cylist people ls [--kind team|client] [--project ATL]
cylist people new --name … --kind team --role … --responsibilities …

cylist files ls ATL [Contracts/2026]
cylist files get ATL Contracts/2026/msa.pdf [-o FILE]

cylist skills ls ATL
cylist skills pull [ATL] [NAME …] [--user | --dest DIR] [--force]
                                       install skills where Claude Code loads them

cylist vault ls ATL [Logins]
cylist vault reveal ATL Logins/Billing/Stripe [--show | -o FILE]
cylist vault add ATL Logins/Billing/Twilio [--username …] [--value-stdin]

cylist activity [--project ATL] [--entity task] [--limit 20]
cylist whoami

cylist repo setup ATL [--path PATH] [--dry-run]
                                       teach this repository's CLAUDE.md to use a board

cylist setup                           token, hooks and MCP, in one command
cylist work ATL-41 [-- --model opus]   open Claude Code on a card
cylist run ATL-41 [PROMPT] [--model M] run an agent on a card, answered from the board
cylist runner ATL [--anyone] [--once]  play the project's team agents on this machine
cylist hook install                    wire the board up to Claude Code's hooks
cylist hook uninstall
```

Every command takes `--json`, which prints the API's own response unshaped —
what `curl` would have returned. Nothing is renamed or flattened on the way
through, so a script built on `cylist --json` and one built on `curl` see the
same documents.

## Showing an agent's work on the board

`cylist setup` does this along with everything else; `cylist hook install` is
the same step on its own. Either adds one command — `cylist hook` — to Claude
Code's user-level `settings.json`, on eight lifecycle events, and writes the
`/work` and `/cylist-setup` slash commands beside it. It never touches hooks
you already have, and running it again only points it at wherever the binary
is now.

After that, a Claude Code session bound to a card shows up on the board while
it runs: the card's border pulses while the agent is working, turns amber the
moment it is waiting on you — a permission prompt, or just the end of its turn
— and green when the session ends. Nothing the model does or says is involved;
the harness's own hooks report it.

While it works, the card also says *what* it is doing: each tool call's
`PreToolUse` hook sums the call up in one line — "Running pytest
test_pr_states.py", "Editing tasks.py", "Reading models.py" — and sends it as
the session's note, which the card's agent line and the task's Now line show.
The line is redacted before it leaves the machine (tokens, `password=…`,
`Bearer …`, keys in URLs), and it is one line that each call replaces, never a
row in the card's history. A hook installed before this was added has no
`PreToolUse` entry: run `cylist hook install` again to add it.

An open card also carries the session's **feed**: what the agent read, edited,
ran and said, line by line. The daemon below follows the session's Claude Code
transcript (every hook event names it) from the moment it starts, and sends
the agent's text, a one-line subject for each tool call, and — for shell
commands and failures only — the last or first line of what came back. Never
a file's contents or a whole command's output, never your prompts or the
model's thinking, and everything through the same redaction as the note. The
server keeps the newest 200 lines of each session, so a card opened halfway
through shows how it got there. The feed needs the daemon: with
`CYLIST_PRESENCE=http` the card still shows its state and note, but no feed.

A **permission prompt** can be answered from the card as well as from the
terminal. Claude Code runs the `PermissionRequest` hook as it is about to ask;
the hook hands the request to the daemon, which puts it on the card — "Running
git push origin staging" — with *Allow once*, *Allow for this session* and
*Deny*. Whichever is answered first wins: an answer on the board comes back
down the daemon's socket and the hook returns it as the harness's decision
(*Allow for this session* adds allow rules for this session only, never to a
settings file and never a change of mode). Claude Code keeps the hook running
when its own dialog is answered, so the card learns the terminal won from what
happens next — the tool's `PostToolUse`, or the session's next report — and
takes the prompt down then. This one hook is installed with
a 600-second timeout instead of three, and the board stops offering a prompt
after 580 — nobody answering there leaves it to the terminal. It needs the
daemon too: with no daemon, or `CYLIST_PRESENCE` not `ws`, the hook says
nothing and the terminal decides alone. A hook installed before this has no
`PermissionRequest` entry: run `cylist hook install` again.

Two ways to bind a session, and nothing else binds one:

```
cylist work ATL-41       start a session on a card
/work ATL-41             bind the session you are already in
/work off                unbind it
```

A prompt that merely mentions `ATL-41` never binds — "don't touch ATL-41"
would otherwise put you on it. An unbound session makes no requests at all, so
the sessions you run on other projects never appear on any board.

Either way, the session is told what it is on before it starts: fetch the card
— which lists the project's docs it needs — read those, and add a line to a
topic's `learned.md` with `write_doc` as it learns something the next agent
would otherwise have to work out again. `/work` says
so in the command it expands to; `cylist work`, and a `/clear` or a compaction
that keeps the binding, get the same brief from the `SessionStart` hook.

`cylist hook` is not a command to run yourself. It reads one JSON event from
stdin, always exits 0, and prints nothing but the JSON Claude Code expects —
a board that is down, a token that is missing, a malformed event: none of them
may cost you a prompt. Set `CYLIST_HOOK_DEBUG=1` to see why it did nothing.

### The connection it holds

A bound session gets one small background process, which holds a single
WebSocket to the board for as long as the session is on a card. The hooks
talk to it over a unix socket in `$XDG_RUNTIME_DIR/cylist` rather than making
a request each — or, on Windows, over a loopback port; see below.

That is not about saving handshakes. It is so the board can tell a session
that *finished* from one that was killed: a connection closing says so at
once, where a series of requests that stops arriving says nothing at all, and
the board used to have to guess from how long it had been quiet.

```
cylist hook status       what is running, on which card, and whether it is connected
cylist hook stop         end them (the next prompt starts a fresh one)
cylist hook stop --session <id>
```

One process per bound session, and never for an unbound one. It exits when
the session ends, when the `claude` it belongs to exits, or when the board
has been unreachable for half an hour. Its log is one file per run under
`$XDG_STATE_HOME/cylist/logs` (`%LOCALAPPDATA%\cylist\logs` on Windows),
truncated each time so it cannot grow. `cylist hook uninstall` stops whatever
is still running.

Ten sessions open at once is an ordinary day, and they do not interfere with
each other: each has its own daemon, its own socket and its own row, and the
only traffic a quiet one makes is a heartbeat a minute. **Leaving a session
waiting does not take its card off the board.** The daemon watches the
`claude` process it was started by — found by walking up from the hook, and
remembered as a pid *and* the moment that pid started, so a recycled pid
cannot impersonate it — and ends the session when that process does. Closing
one terminal clears that card within a couple of seconds and touches no
other.

Where that process cannot be named — Windows today — the daemon falls back to
the rule it used to use everywhere: five minutes of waiting on you and it
gives the session up. That is the worse answer, kept only so that a card can
never stay lit forever.

If you would rather not have a background process at all:

```
CYLIST_PRESENCE=off      report over HTTP, exactly as before
CYLIST_PRESENCE=http     the same, said explicitly
CYLIST_PRESENCE=ws       the default
```

`off` and `http` are not degraded modes — that HTTP path is also what carries
the first event of every session, before a daemon exists to carry it, and
what a machine that cannot start a daemon falls back to on its own.

### On Windows

Everything above works the same, and nothing here is a flag you have to set.
Three things underneath it are different, and they are worth knowing if you
are ever looking at why a session is not on the board.

CPython has no `socket.AF_UNIX` on Windows, so the hook reaches the daemon
over a port on `127.0.0.1` instead. A port cannot be given a mode, and any
process on the machine may connect to the loopback, so the daemon writes a
fresh 256-bit token beside the port in `%LOCALAPPDATA%\cylist\run` and
refuses a caller that cannot quote it back before it reads a word of the
message. What keeps that token private is the ACL Windows puts on your
profile directory — the same thing already keeping your API token private in
`config.toml`.

`cylist hook stop` asks the daemon to end over that channel rather than
signalling it. `os.kill` on Windows is `TerminateProcess`: it runs no handler
and no `finally`, so a daemon killed that way would never say goodbye and the
card would sit there looking live until the server's own idle window closed
it. Termination is still the fallback when the channel is the thing that has
gone wrong, and what the daemon could not clean up is cleaned up for it.

Windows is also where the five-minute fallback still applies, because
neither `/proc` nor `ps` is there to say which process started the hook or
when. It is counted from a clock that stops while the machine is asleep,
Windows having no `CLOCK_BOOTTIME`, so a laptop shut for the night comes back
and starts the five minutes again rather than ending the session on the spot
— which is the right answer anyway: you were waiting on it before the lid
closed and you still are.

You can run that loopback transport anywhere with `CYLIST_IPC=tcp`, which is
how the test suite exercises it on Linux. `CYLIST_IPC=unix` forces the other
way. Neither is something a normal install needs to set.

### On Windows

The hooks work; the background process does not exist. Python on Windows has
no `AF_UNIX`, and the obvious substitute — a loopback TCP port — is reachable
by every other process on the machine, where the unix socket was `0600`. So
Windows gets `CYLIST_PRESENCE=http` without being asked, and
`cylist hook status` says so rather than reporting nothing running.

What that costs is one thing, and it is worth knowing: a session that is
*killed* is noticed by the server's quiet window (ten minutes) instead of the
moment its socket closes. Working, waiting and done are all reported exactly
as they are elsewhere, and a session that ends properly says goodbye.

Two other Windows details, both handled:

* The command written into `settings.json` is quoted, because the path to the
  binary is routinely `C:\Users\…\cylist.exe` and one `Program Files` in it
  would otherwise be read as two arguments. An install recognises its own
  earlier command whichever shape it took, so running setup twice does not
  leave two hooks firing on every event.
* `cylist setup` registers the MCP server through `claude mcp add`, and runs
  the `claude.cmd` shim npm leaves on the path through the command processor —
  `CreateProcess` cannot start a batch file, and says only "not a valid Win32
  application" when asked to.

Configuration and state live in `~/.config/cylist` and `~/.local/state/cylist`
on Windows too, rather than under `%APPDATA%`. Unidiomatic, and deliberate:
the MCP server is a separate package that reads the same token file, and two
platform-dependent path rules that have to agree is a divergence waiting to
happen. `~/.claude` is already in the same place.

## Running an agent from Cylist

`cylist work` opens Claude Code in your terminal and the board watches it from
outside. `cylist run` turns that round: Cylist starts the agent itself through
the [Claude Agent SDK](https://docs.claude.com/en/docs/agent-sdk/overview), and
the board is where you answer it.

```
uv tool install 'cylist-cli[agent]'     # the SDK is an extra: it bundles Claude Code (~100 MB)
cylist run ATL-41                        # the card's title and description are the prompt
cylist run ATL-41 "fix the flaky test" --model opus --permission-mode acceptEdits
```

* **The card follows it.** The Now line and the feed come straight from the
  SDK's messages, read the same way the daemon reads a transcript, and
  redacted the same way.
* **Permissions are answered on the board.** A tool call your settings would
  ask about waits on the card for **Allow once**, **Allow for this session**
  or **Deny**. There is no terminal dialog, so there is nothing to race; nobody
  answering within about ten minutes is a denial.
* **Questions too.** The agent has its own `ask_human` tool. It runs in the
  same process, so the question lands on this session and no other.
* **The terminal echoes along.** After each turn you can reply there, or press
  Enter to finish. Run it without a terminal (from a script, say) and it
  finishes after one turn.

It runs with your Claude Code login, settings, `CLAUDE.md` and MCP servers,
and speaks the same agent socket as the daemon, so nothing on the server
changes. The cylist hooks still fire inside it but stay quiet, since the
session is not bound through them. A session started this way can be picked
up later in a terminal with `claude --resume <session id>`; the id is printed
when it starts.

## Running the team's agents

A **team agent** is a role written down on a project's Agents page: UX, PM,
Coding. Anybody on the project can put one on a card. Unless it was asked to run
on the server, it runs on your machine, once a runner is open in the project's
repository:

```sh
cylist runner ATL                 # takes the runs you asked for
cylist runner ATL --anyone        # and everybody else's
cylist runner ATL --base origin/main
```

`--anyone` runs instructions other people wrote, with this machine's logins, so
it is off unless you ask for it.

The harness is started through the [Agent Client
Protocol](https://agentclientprotocol.com), and needs Node.js 22 or later.
There are two, Claude and Codex. An agent can say which it needs; one that
takes any gets Claude, or the first you name:

```sh
cylist runner ATL --harness codex
```

`CYLIST_ACP_CLAUDE` and `CYLIST_ACP_CODEX` replace the command that starts each.
Another harness is an entry in `cylist_cli/harnesses.py`.

Several agents can work on a card in order, as a **workflow**. The next one is
queued as soon as the last is done, or once somebody approves it on the card, so
an open runner carries a card from one end to the other. A **trigger** starts an
agent or a workflow when a card reaches a column. Its runs belong to whoever
saved it last.

Each card gets a git worktree and a branch, `agent/atl-41`, that every agent on
it shares. What an agent may do is decided by the runner: a tool it was not
given is taken away, edits inside the worktree go ahead, and commands and
anything else are approved on the card. Claude does not ask about commands it
knows only read. Codex runs commands in its own read-only sandbox and asks before
leaving it, and ends its turn if the answer is no. MCP servers in your own Codex
configuration are there for the agent too. None of this is a full sandbox: an
approved command can do whatever you can.

### On the server

A run asked for on the server is played by the same code in a container, from the
image in `deploy/runner`. `cylist server-run fetch`, `play` and `push` are its
three steps, each a container with only its own secrets; they are not for running
by hand. `cylist_cli/server_run.py` says what each does.

- Somebody's runs on a card share a clone, which outlasts them. What the agent
  leaves uncommitted when it is done is committed for it, if it may edit files.
- The agent never has the repository's token. The branch is pushed for it, and a
  draft pull request opened and put on the card.

## Setting a repository up to use a board

A machine that has had `cylist setup` run on it can reach every board. What it
does not know, standing in some other repository, is *which* board that
repository's work is on or how that project does things. That is one command,
run from the repository's root:

```
cylist repo setup ATL
```

or, inside a Claude Code session, the slash command `cylist hook install`
wrote for it:

```
/cylist-setup ATL
```

It appends a block to the repository's `CLAUDE.md`, so every session opened
there afterwards starts knowing it. Half of the block is the same everywhere —
ask the project's docs with `ask_docs` before reading the code and write back
what they could not answer with `place_doc` and `write_doc`; take a procedure
from `list_skills` rather than inventing one; take credentials from
`list_vault` and `reveal_secret` rather than from a config file. The other
half is read off the board as the command runs: the project's name, its
columns and what each one means — spelled exactly as `move_task` wants them —
which doc topics exist and how full they are, and which skills it has. None
of it is written from memory, which is the point: a paragraph describing a
board from memory is wrong the week after it is written, and a wrong
instruction in a `CLAUDE.md` is read by every session afterwards.

```
$ cylist repo setup ATL
Created /home/you/atlas/CLAUDE.md with ATL's Cylist block.
It describes 3 columns, 3 docs and 2 skills, between the
'<!-- cylist:begin ATL -->' markers. Run it again to refresh it.
```

Three things it will not do. It will not write anything if the project key is
not on the server — it says which keys are, and leaves the file closed. It
will not touch a byte outside its own two marker comments, so your own notes
are safe and a second project in the same repository gets a second block
rather than overwriting the first. And it will not duplicate itself: a re-run
replaces the block it wrote last time, and says `already says this` when the
board has not moved since.

| Flag | For |
|---|---|
| `--path PATH` | a `CLAUDE.md` somewhere other than the repository root |
| `--dry-run` | print the block on stdout and write nothing |

Line endings are the file's own: a CRLF `CLAUDE.md` stays CRLF and an LF one
stays LF, on either platform. A file it creates is LF, so the command produces
the same bytes on Windows as it does on Linux.

## Names, not ids

Anywhere the API wants a UUID, the CLI takes the name a human would say:

```
cylist task move ATL-41 --column "In progress"
cylist task status ATL-41 blocked --reason "…" --waiting-on "Lena W"
cylist task new ATL --assignee "Aditi K" …
```

Matching is case-insensitive and widens from exact to prefix to substring,
stopping at the first step that finds anything. **An ambiguous name is an error,
never a guess:**

```
$ cylist task status ATL-41 blocked --reason "…" --waiting-on "Le"
error: 'Le' matches more than one person in ATL's members: Lena W, Leo Wren. Use the full name or the id.
```

and an unknown one tells you what does exist:

```
$ cylist task move ATL-41 --column Shipped
error: No column called 'Shipped' on ATL's board. Known columns: Backlog, In progress, Done.
```

A value that parses as a UUID is passed straight through, so a script holding
ids pays for no lookups.

## Secrets

`cylist vault reveal` will not print a credential unless you say where it
should go:

```
$ cylist vault reveal ATL Logins/Billing/Stripe
Logins/Billing/Stripe
Username  billing@example.com
     URL  https://dashboard.stripe.com
   Notes  Live key.
 Updated  2026-01-11T09:00:00Z

The value was not fetched. Add --show to print it, or -o FILE to save it.
```

Without a flag the reveal endpoint is not even called, so nothing is written to
the audit log for a command that was never going to hand the value over.

- `--show` prints it to stdout and warns on stderr that it is now in your
  scrollback.
- `-o FILE` writes it to a file created `0600` from the instant it exists,
  and prints nothing.
- `--json` alone returns the metadata; `--json --show` includes the value.

In the other direction, `cylist vault add` reads the credential from a hidden
prompt or `--value-stdin`. A secret is never an argument in either direction,
so it never reaches your shell history.

Every `0600` on this page is a POSIX mode, and Windows has no such thing —
`os.chmod` there moves the read-only bit and nothing else, so these files
read back `0666` however they were created. What keeps them private is the
ACL Windows puts on your profile directory, which is where all of them live:
`config.toml`, the session state, and the daemon's endpoint token. It is the
same assumption pip and uv make about their own credentials. `cylist login`
says which of the two it actually got rather than quoting a mode it did not
set — a token file described as "owner read/write only" when it is `0666`
would be worse than saying nothing at all.

## Exit codes and errors

`0` on success, `1` on any failure, `2` for a usage error from the argument
parser. A failure prints one line to stderr — the server's own
`error.message`, not a traceback:

```
$ cylist project show NOPE
error: No project matches 'NOPE'.
$ echo $?
1
```

With `--json`, the failure is the API's error envelope on stderr instead, so a
script can branch on `error.code`:

```json
{
  "error": {
    "code": "not_found",
    "message": "No project matches 'NOPE'.",
    "details": {},
    "status": 404
  }
}
```

## Why argparse

`argparse` rather than `typer`, for three reasons: the CLI's runtime
dependencies are two — `httpx`, and `websockets` for the connection the
presence daemon holds — which makes "the API is enough" easier to believe;
every failure funnels through one `try` in `main.py` that owns the exit code
and guarantees no traceback reaches the terminal, rather than that being a
property of a framework's error handling being configured correctly; and
argparse is fully typed in typeshed, so `mypy --strict` passes without
placating decorator-inferred signatures. The cost is a verbose parser, which
for twenty subcommands is a fair trade. The reasoning is written out at the
top of `cylist_cli/main.py`.

## Development

```
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest -q
```

The tests drive `main()` exactly as a terminal would, against an
`httpx.MockTransport` standing in for the server (`tests/fake_api.py`), and
assert on both what was printed and the HTTP that went out.
