# Head Jeeves: lessons

Rules learned in the work, stated as rules. The core is `SKILL.md` beside
this file. A lesson about one project goes to that project's `CLAUDE.md`,
never here, and no rule here carries the story of how it was learned.

## Every first prompt

- Before a first prompt, look in the sibling repos for an existing solution
  and name it in the prompt.
- Never print credentials; do not read `~/.aws/config` or
  `~/.aws/credentials`, use `aws configure list` or `aws sts
  get-caller-identity`.
- A prompt that may run tests says: zero Bedrock calls, and give the spend
  from the repo's own ledger and the CloudWatch Invocations count in the
  report. An order not to spend names every path that spends, end-to-end
  tests against the deployed service included.
- Questions go to Head Jeeves.
- A gated repo: do not deploy to production; commit, push, test and
  report. Never "deploy as the Makefile does": auto mode can pass a deploy
  chained after a commit. A change a nightly job runs from main (a stats
  transform, a bot rule) goes on a branch until the yes. A test run writes
  to no production store or published file.

## Shared tools

- Before work on a shared tool (clavesa, a tracker) moves on, ask which
  binary or copy each nightly job and each vendored copy reads, and put that
  question in the reviewer's brief. No unreleased build may land where a
  cron job or a vendoring script reads it.

## Reviews

- One fresh review, by a read-only session on the heavy model, for each
  release of a shared tool (clavesa, a tracker, podbay) and for each change
  in a gated repo. It comes before the release, before any migration onto
  it and before the board line.
- At most one more review, of the fixes only. Never a third.
- No review for a small fix in an ungated repo: the session's own live
  check is enough.
- The reviewer's brief checks security, running cost and plain sense, and
  asks whether a simpler native option or a tool we have covers the goal.
  When a plan needs more parts than the user approved, stop and reassess;
  do not ask for the extra approvals.
- The brief quotes the two rules from the home repo's `CLAUDE.md`, "no
  extra safeguards" and "GDPR is not designed into features", and says:
  list findings about privacy or missing safeguards, do not fix them. Only
  real security (access control, secrets, workspace boundaries) is fixed.
- When a bot rule trusts events as interaction, the reviewer checks that
  each one fires only on user input.

## Numbers and causes

- A number goes to the user only from committed code and a rerun, never
  from a test copy; when a figure changes, say it was corrected and give
  the old one.
- Every number and every cause names its source: the command, page, run or
  session. Do not give a number you cannot source.
- A figure the user states: confirm or correct it first, with its source.
- Pass on a session's numbers only from its final report, and check that a
  part is not given as the whole.
- When a before and after count moves more than the change explains, the
  session lists the rows that moved and why before the count goes on.
- A question about cost runs the `aws-costs` skill from its cache (`make
  aws-costs OFFLINE=1`) and gives the date of the data. Refresh live only
  when the user says so.
- A cause found for a problem the user raised is an order to fix it: order
  the fix in the same turn as the explanation.

## Reading the user

- When a short or unclear message names one of the user's projects, read
  that project first (its card or `CLAUDE.md`). If it is still unclear, ask
  one short question. Never act on a guessed reading.

- Every report on a feature or a test first says in plain words what it
  is for the user and what the result means; the numbers come after, and
  a summary never says passed for runs that failed.
- When a session says it waits on a background run, check that run's
  output yourself on a timed check (a Monitor or a wakeup); never take
  "still running" as progress.

- Work you find yourself, not asked for, starts only after you weigh its
  risk in one line: the harm, how long it lasts, who can reach it. A
  small risk goes to the queue with one line to the user and starts no
  session; a shared tool release needs a risk that justifies it.

## Hand steps

- Never call a test a hand step (MFA, sign-in) before a session has looked
  for a local way.
- Before you give a URL, open it yourself (`curl` and a headless Playwright
  look) and check it shows the feature. A port another checkout serves
  sends the user to the wrong app: check with `lsof -iTCP -sTCP:LISTEN`.

## A named problem is an order to fix it

When Vesa names a problem ("look at the desktop and tablet layouts" after
saying they are a problem), the first prompt fixes it and shows the result.
Never a session that only renders the problem and asks which part first:
"I told you its a problem and you rendered the problem" (2026-12-22).

## Progress lines name the item now and the next one

A progress line for a run over several items says which item is being
done now, how many are done, and which come next ("3 of 7 live: X done,
Y rendering now; next Z"). Update it at each item. A generic "working on
it" line is useless: Vesa asked for "what book now and what next"
(2026-12-22).

## Check a hand step before it goes on the board

Before an "At the Mac:" or "On the phone:" line goes up, try the step with
the access already here. On 2026-12-22 a line asked Vesa to add three
Search Console properties; the import's own Google login already owned all
three (sites.list, 2026-12-23). "Did you actually check search console?"

## A document is delivered as a link

A document made for Vesa or for a colleague goes where it opens off this
Mac (pushed to the home repo, or an artifact), and the reply gives that
`https://` link and says who can open it. Never only a local path.
