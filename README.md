# podbay

One terminal console over every local Claude Code session, across accounts.

Claude Code sessions multiply: one per repo, one per task, one per
subscription. podbay reads the live session registry and transcript tail of
every Claude Code config dir on the machine and maps each session to its
iTerm2 tab, so one screen says what every session is doing, which ones need
you and how much of each account's quota is left. Themed as a HAL 9000 ship
console.

The screen mostly shows: you do not start or close sessions from it. The
driving is done by Head Jeeves, a Claude Code session of its own that
podbay keeps running and feeds with every event, and that you talk to from
your phone (see Head Jeeves). The CLI subcommands are his instrument.

Read-only against Claude Code's own files too. podbay writes only its own
state under `~/.local/state/podbay/`, and the text it types into an iTerm2
tab is what reaches Head Jeeves, or what he sends on with `podbay send`.

```
  STATE          AGE  CTX  MODEL      ACCT     DIR                  TITLE                        #
● ? needs you    42m  27%  Opus 5.5   urbangreen Repositories/jeeves  Feature review (claude)      #5
● ? needs you     6m  21%  Fable 5.1  claude   Repositories/sora    Racing game (claude)         #6
  * working      25m  38%  Fable 5.1  claude   Repositories/jeeves  Home console (claude)        #2
  $ shell        now                           ~                    (-zsh)                       #1
```

## Requirements

macOS, iTerm2 (`podbay send`, `podbay open`, `podbay close` and the Head
Jeeves loop use `osascript`; on another terminal the table still works and
those fail quietly), [`uv`](https://docs.astral.sh/uv/), `jq`, Python 3.12
or newer (uv fetches one if missing).

## Install

```
git clone https://github.com/vesahyp/podbay.git
cd podbay
make install
```

`make install` does three things:

1. Checks out `origin/main` into `.release/`, a git worktree of this repo,
   and runs the tests there. If they fail, `.release/` stays at the commit
   it was at and the install stops. The installed podbay runs from this
   copy, never from your working tree, so an edit in progress cannot break
   a running podbay. `make ship` pushes `main` and runs `make install` in
   one step, so the installed copy never lags a push.
2. Symlinks `.release/bin/podbay` into `~/.local/bin/podbay`. The launcher
   execs `uv run --project <checkout>/.release podbay`, so uv creates the
   venv on first run.
3. Sets `statusLine` in `~/.claude/settings.json` and every
   `~/.claude-*/settings.json` that exists to `sh <checkout>/.release/statusline.sh`,
   for the accounts podbay lists: a removed label such as `personal` gets
   nothing, and no directory is created. The status
   line is the only place Claude Code exposes the context window and
   rate-limit figures, so this script renders a status line (directory, git
   branch, context, 5h and 7d usage) and first saves the status JSON as a
   snapshot under `~/.local/state/podbay/status/`, which is where podbay's
   CTX column and header quotas come from. If you want to keep your own
   status line, paste the snapshot block from the top of `statusline.sh`
   into it instead, and skip step 3.

Then `podbay` opens the TUI; `podbay list` prints the same rows as text.
The rest of the commands are what Head Jeeves runs (and what you can run
by hand from any shell):

```
podbay                 # the TUI
podbay --no-splash     # without the HAL startup and shutdown sequences
podbay list
podbay focus <sessionName|pid>
podbay send <sessionName|pid> <text...>   # any length, arrives as one prompt
podbay notify [--url <url>|--no-url] <text...>
podbay inventory [--json|--table|--status] [--exclude NAME]...
podbay accounts [--json]
podbay excerpt <sessionName|pid|id> [--turns N] [--last]   # AGENT turns whole; --last: newest AGENT message only
podbay screen <sessionName|pid|id> [--lines N]       # the tab's visible text now (an open permission dialog)
podbay key <name> <keys...>                              # press enter, esc, up, down, left, right, tab, space or a digit: answers a selection dialog send cannot
podbay open <dir> [--account LABEL] [--model ID] [--name NAME] [--wait SECONDS] [first prompt...]
podbay close <sessionName|#N|title> [--force]
podbay pause [<sessionName> [text...]]   # finish the step, commit, wait; no name lists the paused sessions
podbay resume <sessionName> [text...]
podbay snapshot [--out PATH]            # state.json: what the board shows, on the Mac and in the phone app
```

Settings live in `~/.config/podbay/config.json`, set from the command line
and read at the next start:

```
podbay config user-name Alex     # how HAL addresses you; the first start asks and saves it here ("" asks again)
podbay config home-repo jeeves   # the repo under ~/Repositories you launch every session from
podbay config voice off          # HAL stops remarking on what changed (on | off; default on)
podbay config head-jeeves on     # keep a Head Jeeves session running and send it work (default off)
podbay config head-jeeves-account claude   # the account he runs as (default: the default account)
podbay config head-jeeves-model opus   # the model Head Jeeves runs on, at every start (default opus[1m]: Opus with the 1M window)
podbay config head-jeeves-compact-at 60   # compact Head Jeeves in place at this context use (a /head-jeeves precompact first), idle only, once per 30 min (default 60; off never)
podbay config spare-terminals 3   # free terminals kept; podbay closes the oldest extras (default 3)
podbay config notify-command "~/bin/push --tag ''"   # what `podbay notify` runs; empty (default) means off
podbay config                    # show every setting
```

`podbay accounts` shows each account's 5-hour and 7-day windows, every
per-model weekly window that `claude -p /usage` lists (such as Fable), and
the account and model to open a new session on: one for heavy work (the
strongest model with room) and one for routine work (Sonnet and below).
Nothing at or above 85 percent of any window is suggested, nor a model listed in `podbay config never-suggest-models` (default `fable`; `none` allows all), which the output names. Heavy work then falls back to Opus. Among the rest
the most room wins, counted as percent left times the plan's multiplier
(Max 5x counts five times), so the larger quota wins a tie. The windows
come from the same snapshots and `/usage` cache as the header; a cache older
than ten minutes is refreshed first. An account whose login has expired or
was logged out (its keychain item has no token left) shows as "logged out"
and is never suggested; `podbay inventory` lists it under
`logged_out_accounts` and marks each of its sessions `login_expired`, and
the board's machine section says the same. Each logged-in account shows the time
left on its login. `podbay notify` pushes a warning 24 hours and 1 hour
before a login ends (not at night unless under 2 hours are left), and one
line when the login has ended, with or without a session on the account
(held until 07:00 at night). How the end is known:
`docs/login-expiry.md`.

`podbay open` starts claude in a terminal sitting at an empty shell prompt
(one stuck on a half-typed line does not count), or in a new window. With a
home repo set the session starts there and its first prompt names `<dir>`.
The prompt reaches claude through a file under `~/.local/state/podbay/prompts/`,
so its length does not matter. It waits (180 s by default) until the session
is up, and otherwise exits 1 with the end of that terminal's screen. Each
launch is recorded in `~/.local/state/podbay/opened.json` with the session
that ran it, the first prompt and the model. `--model` goes to claude as
`--model`: an alias (`fable`, `opus`, `sonnet`, `haiku`) or a full model id;
without it the session runs on the account's default. `podbay inventory`
shows who ran it as `opened_by` and the model asked for as `opened_model`,
next to `model`, the one the session runs on now.

`podbay close` ends a finished session (SIGTERM, as closing its terminal
would) and closes its iTerm2 tab, or its window when that tab was the only
one. A session that is working, watching a background task or stalled stays
open unless `--force`; Head Jeeves is never closed. `podbay close '#N'` also
closes a free terminal (an idle shell left after a session quit), never the
screen's or one running claude. The screen keeps only `spare-terminals` (default 3)
free terminals and closes the oldest extras after each scan; `podbay open` uses a
free terminal first. iTerm2 can keep a window
with no tab after its last session closes: podbay closes every such window
after a close or a failed open, and the screen closes them as it finds them.
`podbay inventory` lists any that remain, and any idle shell
`podbay open` left, as `unlisted_terminals`.

When the installed copy in `.release/` is behind `origin/main`, which is what
a bare `git push` without `make ship` leaves, `podbay inventory` reports it
under `release` (commits behind, both short hashes). It is `null` when the
installed copy is current.

When the CPU stays overloaded (every sample of the last 5 minutes at a
1-minute load of 3 times the cores or more, with a mean CPU use of 70
percent or more) and two or more sessions work, podbay sends Head Jeeves
`/head-jeeves overload` with the working sessions, once per episode. When
the load has stayed under 2 times the cores for 5 minutes, it sends
`/head-jeeves overload-cleared`. Free memory and swap are in the event as
information only. Head Jeeves pauses sessions with `podbay pause`, which
types the message and records the pause in `~/.local/state/podbay/paused.json`,
and resumes them with `podbay resume`. A paused session shows `"paused"` in
`podbay inventory`, and when it goes idle podbay
raises no finished or stalled event for it.

With a home repo set, every session starts there, and a tool call that
only reads there says nothing about where the work is, so that repo counts
in the Repos column only when the session edits a file in it.

Optional environment:

- `PODBAY_HOME_REPO=<name>`: overrides the home repo for one run.
- `PODBAY_USER=<name>`: how HAL addresses you, for one run. Default: the
  name the first start asked for (`podbay config user-name`), else your
  login name.
- `PODBAY_NO_SPLASH=1`: same as `--no-splash`.
- `PODBAY_LOG_LEVEL=DEBUG`: more in `~/.local/state/podbay/podbay.log`.

## Accounts

Claude Code keeps everything per `CLAUDE_CONFIG_DIR`: sessions, transcripts,
login, quota. A second subscription is a second config dir, usually through
an alias such as

```
alias claude-urbangreen='CLAUDE_CONFIG_DIR="$HOME/.claude-urbangreen" command claude'
```

podbay discovers every `~/.claude` and `~/.claude-<label>` directory that
Claude has used (`podbay/accounts.py`) and labels sessions with the suffix:
`claude` for the default, `urbangreen` for the one above. The label `personal` is not an account: podbay never offers or runs anything as it and refuses it. A claude still running on ~/.claude-personal is listed all the same, its account shown as "personal (removed)", and its terminal is never free.

- the **Acct** column and the detail pane name the account
- the header shows one quota group per account, labelled
- an account that is logged out, or has never logged in (a config dir made
  ready with an empty `projects/` folder), is shown as logged out: podbay
  never suggests it, never runs `/usage` there, and `podbay open` refuses it

With one config dir nothing changes: no label, no Acct value.

## Keys

The screen shows. It changes a session in three ways only: the message you type, the park time you set, and the session you open. The keys:

- arrow keys move the highlight; the lower half follows it: the session's
  details on the left, its last turns on the right
- `Enter` focuses the selected session's iTerm2 tab. This is the only action
  that switches to iTerm2
- `p` parks (snoozes) the selected session: `+2h`, `+3d`, `today 14`,
  `tomorrow`, `tomorrow 9`, `fri 14`, `2026-09-12`, `2026-09-12 09:00`,
  `14:30`, `14`. A parked session sorts to the bottom until it is due
- `u` unparks
- `t` toggles keyboard focus between the table and the transcript pane
  (arrow keys and PageUp/PageDown scroll it); `Escape` returns to the table
- `m` opens a one-line input and types the text into the highlighted
  session's tab, the same way as `podbay send` (any length). Enter sends,
  `Escape` cancels
- `j` does the same for Head Jeeves, whichever row is highlighted. Its
  prompt shows a blue bow tie, the `m` prompt HAL's red eye, so you see
  which one you are typing into
- `b` opens the board: what the phone app shows, from the same
  `state.json` (decisions, ready to test, in progress, the thread with Head
  Jeeves, the machine, the nightly jobs and the clavesa run timings).
  `Escape` or `b` closes it
- `o` asks for a repo (a name under the repos directory, or a path), then,
  with more than one account, which account: each row shows the strongest
  model that account has room for and its 5-hour and 7-day use, and the
  account `podbay accounts` suggests is pre-selected. Enter or the row's
  digit picks. claude then starts the same way as `podbay open`: in a free
  terminal or a new window. The result shows as a notification when claude
  is up
- `v` shows the newest file Head Jeeves wrote about the highlighted session
  (a checkup or a handover, see Head Jeeves)
- `h` shows today's notification history
- `r` refreshes now
- `q` quits through the shutdown eye (again to skip it). When a background
  poll still runs a wait screen lists it; any key there force-quits

`podbay inventory` prints the same session data as JSON for another agent to
read (`--table`, `--status` for text), with each session's account and its
terminal number: iTerm's window number, with `.T` added for a session outside
its window's first tab (`7.2`). "terminal #N" means the session that
`podbay inventory` lists with tab N.

The machine's health is on the screen (load, CPU, free memory, memory
pressure, swap, free disk space on the data volume, the three heaviest processes by CPU and by memory, and a
sparkline of the last hours), under `machine` in `podbay inventory --json`,
and in the board's machine section. Free disk at or under 15 GB
(powerwatch's threshold) counts as overloaded; podbay sends no event for it,
jeeves pushes. When the machine is starved,
`podbay inventory` answers from the last good scan within 20 s and marks it
`"stale": true`, iTerm2 calls are retried with backoff, errors say the machine
is overloaded, and `podbay open` refuses to start a session while memory
pressure is critical.

## Status derivation

The transcript is the primary signal, not the stale-prone session registry.
Each session's newest transcript record classifies it as `in_progress` (a
prompt or tool result awaiting the model, or an assistant turn that stopped
on a tool call) or `end_turn`.

- registry status `waiting`, not older than the newest transcript turn:
  **needs you**, Wait column `dlg`. Claude Code writes an AskUserQuestion or
  a permission-gated tool call to the transcript only after the dialog is
  answered, so while the dialog is up the registry status is the only signal
- `in_progress` for more than 10 minutes: **stalled** (`~`)
- `in_progress`: **working** (`*`)
- `end_turn`, or no transcript signal: parked / due / needs-you, using park
  state first, then the iTerm2 tab-title glyph, then the registry status
- a background subagent still `in_progress` (its own transcript under
  `<session-id>/subagents/`) counts as the session working
- `end_turn` while a subagent it started still runs: **working**; with a
  background Bash command or Monitor still running: **watching** (`o`)
- a turn after the park's due time clears the park, so a resumed session goes
  back to needs-you instead of staying **due**
- no transcript file at all: **empty** (`-`), opened and never typed into
- an iTerm2 pane with no Claude session: **shell** (`$`), with its screen text
  in the right pane

Only a window's first tab is listed. Tabs after it count as that session's
helper terminals (a login, a log tail) and stay out of the table.

The **RC** column shows `⇅` while Remote Control is on for a session (the
registry reports its claude.ai session id); the detail pane shows the link.

The **⚡** column marks a session whose last prompts read heated: a lexicon
over your newest typed prompts (swearing in English and Finnish, shouting,
`!?` clusters, the words of a third attempt such as "still" and "again"),
the newest prompt counting most, code spans and URLs left out. No model, no
tokens. Only your own words count: the first prompt of a session that
`podbay open` started, and anything a Claude session typed into another with
`podbay send`, are recorded at the source (`opened.json`, `sent.json`) and
left out. HAL remarks once when a session turns hot (see HAL speaks).

A `●` in the first column marks a finished answer you have not looked at yet.
It clears when that tab is the current one in iTerm2, or when you move into
the transcript pane.

Rows sort: due first, then needs-you and stalled (oldest idle first), then
working and watching, then empty, then shells, then parked (soonest first).

The **Repos** column lists the repos under `~/Repositories` a session has
touched with a tool call, starred when it edited a file there, with a leading
`⇄` when another live session works in the same repo.

## HAL speaks

HAL remarks when something changed, never at random: a session finished and
waits for you, asked a question, stalled, or a park came due; an account's
five-hour window or week passed 85%; your prompts in a session turned
heated. One remark per event, none for a
session whose answer you have already seen. An answer counts as seen when
you open its chat in podbay, or when its tab is the current one in iTerm2
while iTerm2 is the front app and you used the keyboard or mouse in the last
two minutes. When nothing has needed you for
two hours he says so once. Remarks are toasts and go into the `h` history.
`podbay config voice off` silences him. He never speaks aloud.

## Head Jeeves

When a session goes south, the agent in it is the wrong one to ask why. Head
Jeeves is a standing Claude Code session of his own, named `head-jeeves`,
that reads the other sessions and says what he sees. podbay starts him from
the home repo when none is live (`podbay config head-jeeves on`, on Opus with
the 1M token window unless `podbay config head-jeeves-model` says otherwise;
a model with the `[1m]` tag also gets `--autocompact 1M`, because Claude Code
otherwise auto-compacts 1M models at near 400K) and sends him work as prompts:

- the moment a session's prompts turn heated: `/head-jeeves checkup`, at
  most 150 words on what the friction is and the one sentence that gets the
  session back on track. If the agent is the problem and one sentence would
  fix it, he sends that sentence to the agent himself
- on his own, when a session stalls or goes wrong: the handover. He writes
  what was asked, where and when it went south, which of your prompts were
  ambiguous or short of a fact the agent needed (quoted), the agent's own
  failures, and the opening prompt for the next agent; then he starts the
  replacement session with that prompt and closes the old one. You never
  trigger it

He is also the operator you talk to from elsewhere. podbay starts him with
`--remote-control head-jeeves`, so his session is the one the Claude app
shows on your phone, and the other sessions of his account stay off it. podbay forwards him every event it
toasts (a session finished, asked, stalled, ended) and he reports it to
you in one line there; you can ask him what is going on, tell him to start
a session somewhere with a task (`podbay open`), or to pass a message to a
session (`podbay send`), and he does it and reports back.

He lives only while a screen runs, so with head-jeeves on, a screen that
ends by a signal or a crash starts again in the same tab after 5 seconds,
and one line goes to your phone. A quit in the screen (q) stays a quit, and
closing the tab ends it. Three ends each within a minute of their start
stop the restarts, with one more push.

The board says, by project, what needs a decision from you, what is ready
for you to test (with its URL and the steps), what finished today and what
is in progress, then the machine, the nightly jobs and the clavesa run
timings. Every minute the screen writes it all to
`~/.local/state/podbay/mobile/state.json` (`podbay snapshot`), and two
views read that one file: the board screen on the Mac (`b`) and the phone
app (`mobile/`, docs/adr/0001 and 0002), so both always show the same. The
lines come from Head Jeeves, who writes them to
`~/.local/state/podbay/headlines.json` (format in his skill); a session
without one shows the first sentence of its recap. In the phone app,
tapping a line opens a reply sheet; what you type reaches him in about 15
seconds as `/head-jeeves phone <id> #6 sora, on "<line>": <text>`, he
passes it on with `podbay send` and answers with `podbay reply`, which the
app shows under your message. The app's Thread tab has a chat box of its
own, tied to no line: what you type there reaches him as `/head-jeeves
phone <id> head-jeeves: <text>`, the same as typing into his session, with
the same passkey gate, limits and audit. Everything he would tell you in
his own session he writes to that thread with `podbay say "<line>"`, so the
app is the only place you need to read him.

### Usage limits

A session that stops on a Claude Code usage limit continues by itself. podbay
records the session, its account and the reset time, and a minute and a half
after the reset it types "The usage limit has reset. Continue where you
stopped." into the session, once, and tells Head Jeeves which sessions it
resumed. It does this only when `/usage` shows that the window really reset
and the session still sits on the stop with an empty input box. A session whose
subagent stopped on the limit gets the same message. A paused session, or one
that has moved on, gets nothing. If it cannot send for 30 minutes, Head Jeeves
gets the session's name and the reason. The record is in
`~/.local/state/podbay/autoresume.json`.

### Pushes to your phone

podbay has no push transport of its own. Give it one with `podbay config
notify-command <command>`: a script, with any fixed arguments, that takes
the message as an argument. `podbay notify "<text>"` then runs it with the
text appended, and after it the phone app's board (`podbay config
mobile-url`) as the link to open when you tap the notification; `--line
<id>` opens that line's reply sheet (`--url <url>` for another link, `--no-url` for none),
waits up to 30 seconds, and prints one line: `sent`, or on stderr why not
(exit 1). A failing or missing command is logged in
`podbay.log`, never a traceback. With no command set, nothing is sent and
`podbay notify` says so.

Head Jeeves uses it for two things only: a decision only you can make (the
question with its options) and shipped work ready for you to test (what to
test, with its full URL). One push per item, nothing for progress or
routine events, and none between 23:00 and 07:00 local time unless it is
urgent. The rules are in his skill.

His instructions are the skill in `skills/head-jeeves/`; `make install-skill
HOME_REPO=~/Repositories/jeeves` links it into the home repo's
`.claude/skills/`, since every session, his included, starts there. He reads
a session with `podbay excerpt <name>` (the last 80 turns as plain text) and
writes under `~/.local/state/podbay/reviews/`; podbay watches that directory,
HAL says when a file lands, `v` shows the newest one for the highlighted
session. His row has its own colour, sorts first, and is never scored.

## Header

The header carries each account's rate limits on one line, in the compact
form `claude 5H 36% ↻2h15m  7D 17% ↻1d7h →~17%  Fable 32% →~32%`:

- `5H` and `7D` come from the status-line snapshots; `↻` is the time until
  that window resets
- one `<model> N%` group per model that `claude -p /usage` reports, a weekly
  figure like `7D` (polled every 10 minutes per account, cached in
  `~/.local/state/podbay/usage.json` and `usage-<label>.json`)
- `→` is the straight-line projection to the reset: `→~88%` when the quota
  lasts, `→out 1d5h` when it runs out that long before the reset. The pace
  is measured on weekday time only, and the projection waits until four
  weekday hours of the window have passed. Green under 85%, yellow to 99%,
  red when it runs out

## State and logs

- `~/.local/state/podbay/state.json`: park and seen-at per session.
  Entries for dead sessions are pruned after 14 days. Delete the directory
  to reset.
- `~/.local/state/podbay/status/*.json`: status-line snapshots.
- `~/.local/state/podbay/podbay.log`: the application log (rotating, 1 MB x 3):
  start, exit, every crash traceback and every error podbay recovers from.
  Textual's own crash output scrolls away with the next run, so read this
  first.
- `~/.local/state/podbay/notifications.log`: the toasts behind `h`.

## Development

```
make test
```

`podbay/voice.py` holds every string HAL says. `podbay/model.py` is the
status derivation, `podbay/sources.py` the file reads, `podbay/iterm.py` the
AppleScript, `podbay/app.py` the Textual TUI and the CLI. `make check`
fails when a doc, the skill, a page or a test quotes or names the user:
the repo is public.

## License

MIT, see `LICENSE`.
