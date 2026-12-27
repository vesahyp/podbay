# podbay

One terminal console over every local Claude Code session, across accounts:
a status screen, the background loop that keeps Head Jeeves
running and fed, and the CLI he drives sessions with. `README.md` is the
user page: what it does, install, keys. This file is for agents working on
the code.

## Commands

```
make setup      after a fresh clone: checks the tools, uv sync, make install,
                Playwright Chromium, terraform init in infra/. Safe to rerun
make run        the TUI (uv run --project . podbay)
make list       the same rows as plain text
make test       pytest, about a minute; the app tests mount the real TUI
                headless and read the real session registry read-only
make check      this repo is public: fails if a doc, the skill, a page or
                a test quotes or names the user (scripts/check-quotes)
make install    test origin/main in .release/, then point
                ~/.local/bin/podbay and the statusLine in every
                ~/.claude*/settings.json at that copy
make ship       git push origin main, then make install. Always this,
                never a bare push: a push alone leaves the installed
                copy on the old commit

make shots      the site's screenshots into site/img/ (Playwright)
make page-shots the landing page, full page, on desktop and iPhone 16 into
                  .shots/, not committed; site/ served locally, URL= for live
make mobile-shots  the podbay mobile vision mock on an iPhone 16 into
                  mobile/mock/shots/, committed (docs/adr/0001)
make stats-shots  the stats board on desktop and iPhone, into .shots/,
                  not committed; URL= and DATA= check a local copy first
make plan       terraform plan for infra/, saved to infra/tfplan
make apply      apply the saved plan
make deploy     sync site/ to the bucket and invalidate
make analytics  the traffic rollup now; cron runs it nightly at 07:30
make mobile-build  the podbay mobile API Lambda with its Linux arm64
                  wheels, for Terraform (make plan runs it)
make mobile-check  the mobile API through CloudFront as the test user
make mobile-deploy the app (mobile/app/) to its bucket; writes config.js
make mobile-test   the live app on an emulated iPhone 16 as the test user,
                  plus the service worker in Node; SEND=1 also sends one
                  test message through to the Mac. Shots into .shots/
make mobile-sites-check SITES=<file>  the live Sites tab as the test user
                  in WebKit: six names in the bar, one fetch, three numbers
                  equal to the Mac's sites file
make mobile-fixture the app on an iPhone 16 over tests/fixtures/mobile, no
                  AWS: shots into .shots/ and the chat order checks;
                  --part sites --sites <file> walks the Sites tab over a
                  real sites file, shots only;
                  BEFORE=<commit> also shoots that commit's app. The
                  tab bar with short pages is checked in WebKit; the
                  script's --part runs one part alone
make mobile-errors the app's errors of the last 7 days, from the rollup
make live-build zip the today-so-far Lambda for Terraform (make plan runs it)
make live-check one visit, then the minutes until the board's today chart counts it
make live-logs  the Lambda's last log lines
make live-backfill  rebuild today and yesterday's rows from the log files on S3
```

## Layout

```
bin/podbay          launcher: execs uv run from its own location; the
                      screen it starts again after a signal or a crash
                      while head-jeeves is on (tests/test_launcher.py)
scripts/release     moves .release/ (a worktree at origin/main) to a
                      new commit after its tests pass
statusline.sh       the Claude Code status line for every account; saves
                      the status JSON as a snapshot podbay reads
podbay/
  app.py            the Textual TUI and the CLI subcommands
  accounts.py       one Account per ~/.claude and ~/.claude-<label> dir
  sources.py        every read of Claude Code's files: registry,
                      transcripts, snapshots; the iTerm2 join
  model.py          Session and the status derivation; repo groups;
                      asks_user and WAITING_ORANGE, the one colour of a
                      session that asks a question or waits on a dialog
  iterm.py          AppleScript: list tabs, focus, send text, open and close windows
  state.py          park/seen state; parse_when for park expressions
  opened.py         the sessions `podbay open` started and who ran it, and
                      what agents typed into sessions through podbay, so
                      the mood gauge skips it; its own files, since the
                      TUI rewrites state.json
  mood.py           the heat lexicon behind the ⚡ column
  usage.py          `claude -p /usage` per account, cached
  quota.py          `podbay accounts`: the windows per account and the
                      suggested account and model for a new session
  inventory.py      the JSON/table/status views for other agents; the
                      last good scan kept as a snapshot, served stale when
                      the live scan misses its budget
  overload.py       when the CPU stays overloaded and two or more sessions
                      work, the /head-jeeves overload event; overload-cleared
                      after it; thresholds and why in its header
  paused.py         the sessions `podbay pause` paused, read by hal.py,
                      inventory and the board
  machine.py        load, CPU, memory, pressure, swap, disk, top processes and
                      their history; what "overloaded" means (see below)
  voice.py          every string HAL says; the header segments
  splash.py         the HAL eye: startup and shutdown sequences
  logs.py           the rotating application log
  selfupdate.py     the screen restarts itself when `make install` moves the
                      installed commit, so a fix is live without a manual quit;
                      release_lag() reports a push that skipped make install;
                      screen.json and inventory's "screen" show the pid
                      and commit the screen runs (exec keeps the pid)
  notifications.py  the history behind `h`
  macsteps.py       hand steps "At the Mac:": never pushed (podbay notify
                      refuses them), shown once as a toast and a macOS
                      notification when the Mac is next in use (HID idle)
  notify.py         `podbay notify`: one line to the user's phone through
                      the configured command (config notify-command)
  autoresume.py     continues a session stopped on a usage limit after the
                      reset, once, and tells Head Jeeves; its header has the
                      three forms of a stop and the conditions
  logins.py         the push before a Claude login ends and the one when a
                      session says "Login expired"; docs/login-expiry.md
                      has how the end is known
  board.py          the board's lines by section, from the inventory and
                      Head Jeeves' headlines.json; a line whose session
                      stopped is marked stale and Head Jeeves hears of it; an
                      order:<slug> entry (an open order) is never shown, and
                      one open over 24 h reaches Head Jeeves once; a
                      decision or shipped entry without `was` and `now`
                      stays off the board, and he hears of it once
  snapshot.py       `podbay snapshot`: state.json, what both boards show
                      (board lines with ids, machine, accounts, nightly
                      cells from cronrun's history, clavesa run timings by
                      phase, the AWS cost report as `spend`, every push
                      of 30 days as `pushes` (the Mac's history file and
                      the AWS sender's table, alarm states from
                      CloudWatch, AWS read at most every 5 min), the lines
                      the API may quote); log tails
                      scrubbed of keys. The screen writes it every minute
  boardview.py      the board screen in the TUI (key b), drawn from
                      state.json, so the Mac shows what the phone shows
docs/               findings about Claude Code that the code depends on
docs/aws-costs.md   the Costs screen: data path from the home repo's monthly
                      aws-costs report, the screen, its monthly cost
docs/adr/           architecture decisions; 0001 is podbay mobile, 0002 makes
                      it the only phone app and removes the artifact board
mobile/mock/        the podbay mobile vision mock: one static page, made-up
                      data, and its screenshots; the design, not the app
mobile/api/         the mobile API Lambda (every /api/ route, passkeys,
                      rate limit, audit; table layout in its header) and
                      the Cognito pre-signup allowlist
infra/mobile.tf     app.podbay.tienoo.com: Cognito, SES, the app and state
                      buckets, CloudFront with /api/* to the HTTP API, the
                      table. The owner's address is the SSM parameter
                      /podbay/mobile/owner-email, never in this repo
mobile/app/         the phone app, static, no build: index, app.js, app.css,
                      thread.js (the chat's time order, tested in Node by
                      scripts/thread_check.mjs), auth.js (the sign-in;
                      only Cognito's refusal of the refresh token signs
                      the phone out; scripts/auth_check.mjs), sw.js (shell cache, push,
                      tap), the vendored tracker, sites.js (the Sites
                      tab: every site's visits, Google search, speed and
                      errors, counted in the app from GET /api/sites, which
                      it fetches only when the tab opens; the tab shows only
                      when the snapshot's `sites` stamp says the Mac has the
                      file, podbay config mobile-sites-file; tested in Node
                      by scripts/sites_check.mjs over the made-up
                      tests/fixtures/mobile/sites.json that
                      scripts/sites_fixture.py writes)
  podbay/mobile.py  the Mac side: snapshot upload, the 15 s message poll,
                      podbay reply, podbay say (Head Jeeves' own lines in
                      the thread), podbay mobile ..., push registration
tests/              pytest; conftest pins one account and a home base
scripts/shots.py    the site's screenshots: the real TUI over made-up
                      sessions and the app's board from the mock, by Playwright
site/               podbay.tienoo.com, static: index, 404, stats/ board,
                      tracker.js (clavesa's, vendored unmodified), t.gif
infra/              its Terraform: S3 + CloudFront + ACM + Route 53
analytics/          clavesa workspace: CloudFront logs to data/analytics.json
  clavesa/podbay-mobile-traffic/  the phone app's logs (prefix mobile/,
                      source spec mobile_logs) to stats/analytics.json in
                      the private state bucket; run-analytics.sh runs it
                      after podbay-traffic at 07:30. make mobile-test adds
                      podbay-check to its user agent and the pipeline files
                      those beacons as a bot, so checks never count as use
  live/             the today-so-far Lambda: each log file as it lands, to
                      DynamoDB day rows and data/live.json; its header has
                      the design and why sets, not counters
```

## The site

podbay.tienoo.com is one static page, no build step. `make deploy` syncs
`site/` with `--delete` but excludes `data/`, which the analytics pipeline
owns, and uploads `t.gif` as `no-store`. Commit before you deploy.

- The console and board screenshots show made-up sessions. The chat and
  push mockups quote a real exchange with Head Jeeves, and the morning
  section on the page quotes real ones with the real project names: the
  author okayed it, nothing in them is confidential. Change the demo or
  the quoted lines in `scripts/shots.py`, run `make shots`, commit the
  PNGs.
- The tienoo.com zone is read as a data source, never declared here.
- The Terraform state bucket is not in the repo: `make plan` passes it as
  `TFSTATE_BUCKET`, by default `<login>-backup-<account id>`.
- Tracking follows jeeves' `practices/web-tracking.md`. Mark a new link
  with `data-track="<surface>-<name>"`; it reaches `/stats/` with no
  pipeline change. `section-*` and `card-*` are impression-only: a click
  inside one is a text selection and the SQL drops it. The board's
  questions and the event each one reads are in `site/stats/index.html`;
  the country lookup reads clavesa.dev's DB-IP range files from its log
  bucket and never keeps the address. `tracker.js` is never edited here: changes go to
  `clavesa-dev/web-tracker/` and are copied in.
- The clavesa workspace is local: never run `clavesa deploy` from
  `analytics/`. The nightly is `clavesa pipeline run podbay-traffic` on
  this machine, against a Delta warehouse under `.clavesa/warehouse/`.
- The board's first card, today so far, is a second source: an S3 event
  on the log bucket runs `analytics/live/handler.py` for each log file
  (`infra/live.tf`), which adds the file's human sessions to a DynamoDB
  row per Helsinki day, by the hour, and writes `data/live.json`; the
  card charts visits per hour against yesterday. The pipelines flag bots with clavesa's shared
  `flag_bots` (runner image); this Lambda still carries its own short
  bot lists, which the nightly run corrects. The nightly run stays the record; the card says so. After a
  change to the row shape, `make live-backfill` rebuilds the two days.

## Starved machine

Nightly jobs can push load past 100 with no memory free. Then every
AppleScript call to iTerm2 is late, and nothing may read that as "no such
tab". The rules: a call that never started (the gate stayed taken) is tried
again after 1, 2 and 4 s (`iterm.RETRY_DELAYS`); a call that started and
timed out is never repeated, because the text may have arrived; a missing
tab is retried only while `machine.overloaded_now()`. `podbay inventory`
answers within `inventory.BUDGET_SECONDS` from the last good scan, with
`"stale": true`. `podbay open` refuses to start under critical memory
pressure. Errors name the overload through `machine.overload_reason`. The
screen, `inventory --json` (key `machine`) and the board's machine section
show the figures and a chart from `machine.jsonl`, one sample a minute.

## Hard rules

- Read-only against Claude Code's files. podbay writes only under
  `~/.local/state/podbay/` and, on request, text into an iTerm2 tab.
  `podbay close` is the one command that ends a session and closes a tab.
- The TUI has few hands-on keys: `Enter` focuses a session's tab, `m` and
  `j` type a message into a tab, `p` and `u` park and unpark, `o` opens a
  session through `podbay open`. None selects, arranges or closes a
  session. Closing, and the opening Head Jeeves decides on, go through the
  CLI. Add a hands-on key only when the user asks for it.
- `Enter` is the only action that switches to iTerm2.
- Every user-facing string lives in `voice.py`.
- Nothing personal in the code, the tests or the docs: no login names,
  no home paths, no repo names from one machine. Tests build paths from
  `Path.home()` and set the home base in `conftest.py`. The one exception
  is the site: its quoted exchanges name the author's real projects (see
  The site above), and `make check` still fails on the author's name.
- Commit messages in English.
- The `podbay` on the PATH and the status line run from `.release/`, never
  from your working tree. To test a change, use `make run` or
  `uv run --project . podbay`. A change reaches the installed copy only
  through `make ship`, which pushes and then runs `make install`. End
  every slice on podbay with `make ship`, not `git push`.
