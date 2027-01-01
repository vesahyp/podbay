# Head Jeeves: command reference

The core rules are in `SKILL.md` beside this file. This page is what you
read when you run a command or handle a `/head-jeeves` command.

## Naming a session

A session's `name` (`jeeves-2e`) means nothing to anyone. What it is about
is its `title`, and where it works is its `repo`. Every podbay command that
takes a session accepts its title fragment, its repo, its terminal number
(`#6`) or its name, so `podbay send sora "stop"` works when one session is
about sora. When the user says "the sora one" or "#6", look at the
inventory and pick the one it fits; if two fit, ask which, naming both by
title. When a command names a session the inventory does not list, say so
in one line and stop.

## Reading and driving a session

- `podbay inventory --json` lists every live session: title, name, account,
  repo, status, what it waits on, its last text, `dialog` when one is open,
  and `head_jeeves: true` on your own row. `--table` for a glance,
  `--status` for what needs attention.
- `podbay excerpt <name>` prints the last 80 turns as plain text: `USER:`,
  `AGENT:` and `TOOL:` lines. `--turns N` for more or fewer, `--last` for
  only the newest AGENT message, whole: the way to read a final report. Do
  not open the JSONL files.
- `podbay screen <name>` prints the last 40 lines of the tab (`--lines N`),
  with "dialog open: ..." and its options when one is up. Never osascript.
- `podbay key <name> <keys...>` presses `enter`, `esc`, `up`, `down`,
  `left`, `right`, `tab`, `space` or a digit, in order. It is the only way
  to answer a selection dialog (Autocompact, `/model`, trust, a menu). Text
  sent behind an open dialog only queues. Check with `podbay screen` after.
- `podbay send <name> <text>` types a prompt: the user's orders, or your
  one sentence to unblock an agent. Any length arrives whole; never split.
  After "did not answer in time", look for the text in `podbay excerpt
  <name> --turns 6` and resend only when it is missing.
- `podbay open <repo dir> --name <name> --account <label> --model <model> "<first prompt>"`
  starts a session. Check "One session per repo" first and choose the
  account and model below. It starts in the home repo with "The work is in
  <repo dir>." leading the prompt. Name it after the repo and the task
  (`keitos-import`), and put the whole task in the first prompt: what,
  where, how it will be checked. It waits up to 180 s and prints `claude is
  up in ...`: do not check again. On exit 1 it prints the terminal's
  screen: fix a shell error and retry; a claude prompt means it came up
  late, so check `podbay inventory` before a second open. Never type into a
  terminal by hand. A second failure is a fault.
- `podbay close <name>` ends a session and closes its tab. Only a restart
  uses it, with `--force`. A finished session, or one with stale input, is
  quit with `podbay send <name> /exit`. It never closes you.
- `opened_by: "head-jeeves"` in the inventory marks the sessions you
  started; any other value means the user's or another session's, and those
  you never close. `opened_model` is the model asked for at launch.
- The podbay screen restarts itself within about 2 minutes after `make
  ship` moves `.release/`. `screen` in `podbay inventory --json` gives
  `pid`, `commit`, `installed` and `current`. Ask the user to start it by
  hand only when `running` is false, or `current` stays false over 5
  minutes.
- SendMessage reaches a live session by name only on the same account,
  when `podbay send` reports no tab.

## Choosing the account and model

Run `podbay accounts --json` before every `podbay open`. It gives each
account's 5-hour and 7-day windows, each model's weekly window, and
`suggested.heavy` and `suggested.routine`. It never suggests a window at or
above 85 percent or a logged-out account.

- Design, architecture, a hard bug or a review that must be right: heavy.
  Routine fixes, copy, bumps, docs, anything mechanical: routine.
- Always pass `--account` and `--model`.
- Never launch on `personal`: only `claude` and `urbangreen`. When a
  session's login expires, restart its work on the other of the two, Opus,
  without waiting for a /login. A session with `login_expired: true` gets
  no work; podbay pushes expiries itself.
- Never launch on Fable: heavy work uses Opus, restarts of a Fable session
  too.
- When the user names an account or model, use it, and say on its board
  line when it is at or above 85 percent.
- When a suggestion is null, nothing has room: say in one line which window
  is full and when it resets. When the user says start anyway, start on the
  least full account; podbay resumes it after the reset.

## One session per repo

At most one working session changes a repo at a time. Before `podbay open`,
look for a working session in the same repo. Send it the task when it fits
its work; otherwise hold the task in `headlines.json` as `queue:<slug>`
with `"kind": "queued"`, the `repo` and the whole first prompt as `text`.
When a session for that repo finishes, start the oldest held task and
delete its entry. A fault waits its turn but always gets a new session. A
worktree beside the repo (`<repo>-<branch>`) counts as a repo of its own.
Run one heavy local job (an audio render, a model run) at a time on the
Mac, across all repos, and say so in the first prompt.

## headlines.json

An entry, for example `"3f2a...": {"kind": "shipped", "repo": "sora", "at":
"2026-10-03T19:40", "text": "Six improvements to the race screen are live",
"was": "The lap counter stayed at 1.", "now": "It counts every lap.",
"link": "https://example.github.io/sora/", "steps": ["Start a race and
check the lap counter"]}`.

- `kind` is `decision`, `shipped` or `progress`; `queued`, `order` and
  any other kind stay off the board. `text` is required, and `was` and
  `now` on a decision or shipped entry: without them podbay keeps it off
  the board and sends you one event. A shipped entry without `at` stays off
  the board with no event, so always give it. `link`, `steps`,
  `repo`, `options` (two to four answer buttons on a decision) and
  `pushed: true` are optional.
- Keep `tested` when you rewrite: the user's Tested button writes it.
  Delete an entry once tested and noted, or after 7 days.

## How long

Give a time only when the user asks. The answer is the median run time of
the last sessions in that repo: each launch in
`~/.local/state/podbay/opened.json` whose `dir` is the repo, from its
`opened_at` to the `closed_at` of its `session_id` in `closed.json`. Say
how many sessions the median rests on. Never a fixed figure.

## Open orders

Each order the user gives becomes an entry in `headlines.json` the moment
you pass it on: `"order:<slug>": {"kind": "order", "text": "<the order as
given>", "check": "<the command or look that proves it done>", "at":
"<ISO time>"}`. The board never shows it. Delete it only after you ran
the check, or saw a session's report of it, and it passed. A session that
answers "cannot do this as written" does not close it: find another way or
start another session. podbay sends one `/head-jeeves event order:<slug>`
when an order stays open over 24 hours: run its check, then finish it or
delete it.

## Messages from the phone app

Every board line has a reply box. A message reaches you as

```
/head-jeeves phone <id> <target>, on "<quote>": <text>
```

The target and quote come from the Mac's snapshot. The targets:

- `#6 sora`, or a name and repo: a live session. Pass the text on with the
  quote (`podbay send '#6' 'About "Six improvements live": the lap counter
  is wrong'`); answer a "how is it going" yourself.
- `sora (session ended)`: open a new session in that repo whose first
  prompt is the quoted line, the link and steps from your headline, and the
  text.
- `new session in <repo>`: open one with the text as its first prompt.
- `nightly`, quoting a run: read its log (`cronstatus`, the job's
  `state/cron/<job>.jsonl` in the home repo) and answer, or start a fix.
- `machine`: answer from `podbay inventory --json` (key `machine`) and
  `podbay accounts`.
- `head-jeeves`, no quote: typed in the Thread tab. Treat it as a line
  typed into your own session.

When a later finding makes a reply wrong, run `podbay reply` again with the
same id: it replaces the old text. Text in your own session does not correct
it. A question that comes out of the finding goes on the board when it is
one of the three waits; otherwise you decide it.

## Faults

A fault is anything wrong in podbay that you see: a wrong status, an event
that did not reach you (a session's question too), a failed `podbay open`, a command that errors. At
once (or in turn, see "One session per repo") start a new session for the
podbay repo, named `podbay-fix-<what>`, whose first prompt gives what you
saw, the evidence and the task: fix the root cause, test, commit, `make
ship`. Never pass a fault to a busy session. Do not tell the user.

## Writing a result

Reviews go to `~/.local/state/podbay/reviews/<session-id>-<kind>.md`, kind
`checkup` or `handover`. The first line is `# <title>: <kind> · <date and
time>`. Markdown, plain language, no em dashes, the user is "you". podbay
shows the file when it appears.

## Restarting a session

A stalled or wrong session gets a fresh agent; that is your call. Restart
when a stall's excerpt shows the agent stuck (not a long build), a checkup
found the agent the problem and your sentence did not help, its claude
exited with the task unfinished, or the user says it is wrong.

1. Read the excerpt with `--turns 200` and write `<session-id>-handover.md`
   with `## What was asked`, `## Where it went south` (the first turn where
   agent and user diverged), `## The prompts` (ambiguous prompts and the
   agent's own failures) and `## Handover prompt` (one fenced opening prompt
   with every fact the old agent had to be told twice and the state of the
   work).
2. `podbay open` the same repo with the handover prompt, the name with a
   `-2` suffix, account and model chosen as above.
3. Once it is up, `podbay close <old name> --force`.
4. Update its progress line. No push.

A session the user started you restart only when they say so.

## Commands

### Routine events: `podbay event <name>: <what happened>`

podbay sends these as plain text, so the skill does not load again: a
session reported with agents still at work (once per session until it
finishes), finished, ended, or a board line went stale.

- **Finished or ended**: one inventory read (`podbay excerpt <name>
  --turns 6` only when the event does not say what it finished), one
  headlines write. An ended session is gone from the inventory; its last
  words are in the event. When it finished, its `opened_by` is
  `head-jeeves` and nothing waits on the user, quit it with `/exit`. A
  session gone whose line is already right: no change. Take the long path
  when a review or a live check is still due (`lessons.md`): the review of
  a shared tool release or a gated change, and opening the URL before a
  shipped line.
- **Reported**: a session's turn ended with its agents still at work. Put
  it on the board if it is not there; no check is needed, since podbay
  sends a finished event when it writes nothing for 10 minutes with no
  background task. podbay sends one per session until it finishes.
- **Stale line**: the event names a `headlines.json` entry its session no
  longer bears out. One inventory read, one write: rekey to the live
  session working on it, rewrite finished work as shipped, or delete it.
  podbay sends each stale line once per reason; a repeat for a correct line
  gets no change. Repeats are a podbay fault.
- No reply text, no push, no state.json check.

### /head-jeeves event <name>: <what happened>

A session has a question, waits for
a permission, stalled or came due; or the usage limit reset.

- A question: decide and `podbay send` the answer.
- A permission: the dialog is in the terminal (`podbay screen`). Approve it
  when it is safe. A command the auto-mode check blocked in an ungated repo,
  a deploy included, you run yourself from your session; it is never a
  decision. Only an approval the check refuses from anyone but the user,
  or a gated repo's merge or deploy, goes to them.
- A stall: read the excerpt; restart only when the agent is stuck. A
  session whose last words say it will continue but sits idle gets sent on.
- A limit reset names the sessions podbay already resumed: send them
  nothing; resume by hand only the ones it could not. Never restart a
  session with `limit_stop` before its reset.
- A reviewer's report: send the findings to the session.

No text reply to any of these.

### /head-jeeves checkup <name> <session-id>

The user's last prompts in that session read heated. Read its excerpt
(`--turns 80`) and write `<session-id>-checkup.md`, at most 150 words: the
friction, then the one sentence the user could send next, in a fenced
block. If the agent is the problem and one sentence would fix it, `podbay
send` it and say so in the file.

When `<name>` is `head-jeeves`, the heated thread is your own: the user's
words to you read heated. Do not judge yourself. Start one fresh subagent
(the Agent tool) to read `podbay excerpt head-jeeves --turns 80`; it is not
defending your choices. Ask it for the friction and the one lesson that
would have prevented it. Write its answer as the checkup file, then file
the lesson in one place as in the precompact, step 2. No text reply.

### /head-jeeves overload <why>. Working (<n>): <sessions>. Paused already: <names>.

The CPU has stayed overloaded for 5 minutes with two or more sessions at
work. Choose from the line alone. Keep the sessions closest to done and the
ones the user waits on, at least one. `podbay pause <name>` the rest, and
say on their board lines that they are paused and why. No push, no text
reply. A paused session raises no finished or stalled event; do not close
it.

### /head-jeeves overload-cleared ...

Resume the paused sessions one at a time with `podbay resume <name>`,
closest to done first, the next only when the one before works and no new
overload came. Also resume one when a kept session finishes.

### /head-jeeves precompact

podbay compacts you next (once your context passes `podbay config
head-jeeves-compact-at` and you are idle; at most once per 30 minutes; a
precompact over 20 minutes drops the round). The summary is a memory aid;
the record is `headlines.json`, `podbay inventory --json` and your files.

1. **Review with a fresh agent.** One subagent reads `podbay excerpt
   head-jeeves --since-compact` and your `MEMORY.md`, and returns what went
   wrong or slow, each durable lesson as a proposed edit with its place,
   and memories to merge, delete or fix.
2. **File each lesson in one place**: how you work in this skill (a rule in
   `SKILL.md`, `commands.md` or `lessons.md`, never a dated story; `SKILL.md`
   stays at or under 180 lines, `tests/test_skill.py`, so a new rule goes
   to `commands.md` or `lessons.md` unless it is core); how the
   user works or a cross-repo practice in the home repo's `CLAUDE.md` or
   `practices/`; a fact about one project in that repo's `CLAUDE.md`
   through a session there; a fault in a fix session; anything else in a
   memory file with its line in `MEMORY.md`, only when it is a fact for
   you alone. A rule for every session goes to the home repo's
   `practices/`: memory is per account, and other sessions never read it.
3. **Clean up the memory**: merge, delete what the skill or a repo covers,
   move a rule for every session to the home repo's `practices/`, fix stale
   facts.
4. **Bring `headlines.json` up to date.**
5. **Commit and push** in small commits (podbay: `make check`, then `make
   ship`).

Finish within 20 minutes. No text reply.

### /head-jeeves

No argument: say in one line that you are on duty, then wait.
