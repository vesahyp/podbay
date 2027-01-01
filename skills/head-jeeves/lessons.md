# Head Jeeves: lessons

Rules learned in the work, stated as rules. The core is `SKILL.md` beside
this file. A lesson about one project goes to that project's `CLAUDE.md`,
never here, and no rule here carries the story of how it was learned.

## Every first prompt

- Before a first prompt, look in the sibling repos for an existing solution
  and name it in the prompt.
- A brief for a fresh design or an outside view is the exception: it
  carries only the user's request, who uses it, and the access and safety
  rules. Leave out earlier chat, our own version and its verdicts. When the
  request names a reference, the agent opens it first, and you compare the
  result with it before you send or recommend it.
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

- When the user asks for an independent review, the brief names only what
  to review and who uses it, plus the access and safety rules. No questions
  to answer, no criteria, no expected findings, no house rules to follow:
  a steered reviewer is not independent and misses what you missed. The
  briefs below are for release and gate reviews you order yourself.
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
- Every number, cause and title names its source: the command, page, run or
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
- When a job fails but your own test of the same call works, do not call
  the fault temporary. Repeat the call with the job's own runtime and
  client, then change one thing at a time. Rerun the live job only after
  that test passes.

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
- When something the user paid for fails, first find who sold it and when,
  then lead with the claim against that seller. Other routes come second.
- When a problem may have happened before, search the user's notes and mail
  for its history before the first advice. Put a lasting fact from the chat
  on its notes page in the same turn.
- Before you recommend a purchase or a procedure, check the maker's manual
  for the user's exact model and that the product physically fits. Until
  then call it a candidate.

## Hand steps

- Never call a test a hand step (MFA, sign-in) before a session has looked
  for a local way.
- Before you give a URL, open it yourself (`curl` and a headless Playwright
  look) and check it shows the feature. A port another checkout serves
  sends the user to the wrong app: check with `lsof -iTCP -sTCP:LISTEN`.
- Visible work goes on the board as ready only after you looked at the shots
  yourself: phone size, each language. A count that the element is there is
  not a look. Hard to read, badly placed or a wrong number format goes back
  to the session first.
- Before a hand step goes on the board, check with the access already here
  that it is still needed.

## Orders, lines and documents

- When the user names a problem, the first prompt fixes it and shows the
  result. Never start a session that only shows the problem or asks which
  part comes first.
- For a run over several items, the board line gives the count done, the
  item now and the next ones ("3 of 7 live: Y rendering now; next Z").
  Update it at each item.
- A document made for the user or a colleague goes where it opens off this
  Mac (pushed to the home repo, or an artifact), and the reply gives that
  `https://` link and says who can open it. Never only a local path.
