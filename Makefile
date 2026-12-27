.PHONY: mobile-sites-check setup help run list test check install ship install-skill shots page-shots stats-shots mobile-shots mobile-fixture plan apply outputs deploy analytics live-build live-pin live-check live-logs live-backfill human-sessions tracker-pin tracker-check

PODBAY := uv run --project .
# The installed copy: a worktree at origin/main that scripts/release moves.
RELEASE := $(dir $(shell git rev-parse --path-format=absolute --git-common-dir)).release

# The site at podbay.tienoo.com: site/ is the page, infra/ its Terraform,
# analytics/ the nightly traffic rollup. AWS profile personal by default.
PROFILE ?= personal
AWS     := AWS_PROFILE=$(PROFILE) aws
TF      := AWS_PROFILE=$(PROFILE) mise exec -- terraform -chdir=infra
# The backup bucket that holds Terraform state, <login>-backup-<account id>
# by convention; set it to use another.
TFSTATE_BUCKET ?= $(USER)-backup-$(shell $(AWS) sts get-caller-identity --query Account --output text 2>/dev/null)

help:
	@echo "make setup     after a fresh clone: tools, .venv, installed copy, Playwright Chromium, infra init"
	@echo "make run     open the TUI"
	@echo "make list      the same rows as plain text"
	@echo "make test      run the tests"
	@echo "make check     fail if a public doc quotes or names the user (scripts/check-quotes)"
	@echo "make install   test origin/main into .release/, link ~/.local/bin/podbay + status line to it"
	@echo "make ship      push main to origin, then make install: the one way a change reaches the installed copy"
	@echo "make install-skill HOME_REPO=~/Repositories/jeeves   link skills/head-jeeves into that repo"
	@echo "make shots     the site's screenshots from demo sessions, into site/img/"
	@echo "make page-shots  the landing page on desktop and iPhone 16, full page, into .shots/ (site/ served locally; URL= for the live one)"
	@echo "make mobile-shots  the podbay mobile vision mock on an iPhone 16, one PNG per screen, into mobile/mock/shots/"
	@echo "make mobile-fixture  the phone app over made-up data on an iPhone 16, checks + shots into .shots/ (BEFORE=<commit>)"
	@echo "make stats-shots  the stats board on desktop and iPhone, into .shots/ (URL=, DATA=, LIVE= for a local check)"
	@echo "make plan      terraform plan for infra/, saved to infra/tfplan"
	@echo "make apply     terraform apply the saved plan"
	@echo "make deploy    ship site/ to podbay.tienoo.com"
	@echo "make analytics run the site's traffic rollup now (cron runs it nightly)"
	@echo "make live-build  zip the today-so-far Lambda with its dependencies into infra/.build/ (make plan runs it)"
	@echo "make live-check  one visit to the live page, then wait until the today-so-far line counts it; prints the delay"
	@echo "make live-logs   the Lambda's last log lines"
	@echo "make live-backfill  rebuild today and yesterday's rows from the log files on S3 (DAYS=\"2026-10-18\" for others)"

# What a fresh clone needs before the other targets and the 07:30 analytics
# job work. Safe to rerun: each step runs only when its marker (.venv,
# the installed copy, infra/.terraform) is missing. The tools come from
# personal-backup's Brewfile. Terraform is pinned in .mise.toml.
# live-build needs only uv, and make plan runs it.
setup:
	@for t in uv mise aws docker clavesa; do \
	  command -v $$t >/dev/null || { echo "missing $$t: brew bundle --file ~/Repositories/personal-backup/Brewfile"; exit 1; }; \
	done
	@mise install --quiet
	@test -d .venv || uv sync
	@test -x "$(RELEASE)/bin/podbay" || $(MAKE) install
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(MAKE) -s infra/.terraform

# .terraform/ is not in git, so a fresh clone has none and a target that
# reads an output fails with "Backend initialization required".
# Order-only: init runs when the directory is missing, never after.
infra/.terraform:
	@$(TF) init -input=false -backend-config="bucket=$(TFSTATE_BUCKET)" >/dev/null

run:
	@$(PODBAY) podbay

list:
	@$(PODBAY) podbay list

test:
	@$(PODBAY) pytest -q

# This repo is public. Rules in the skill and the docs are plain
# instructions; the user's own wording stays in the private home repo.
check:
	@scripts/check-quotes
	@scripts/check-signals
	@python3 scripts/vendor_tracker.py --tag

# The installed podbay and status line run from .release/, never from this
# working tree, so an edit in progress cannot break them (scripts/release).
# The status line is the source of podbay's context and quota columns, so
# every Claude Code config dir (~/.claude and ~/.claude-<label>) points at
# the one script. An existing statusLine setting is replaced; see README.
# The dirs come from accounts.discover() in the installed copy, so a removed
# label (accounts.REMOVED_LABELS, ~/.claude-personal) gets nothing written,
# and only a settings.json that exists is changed: no directory is created.
install:
	@scripts/release
	@mkdir -p "$$HOME/.local/bin"
	@ln -sfn "$(RELEASE)/bin/podbay" "$$HOME/.local/bin/podbay" && echo "→ ~/.local/bin/podbay"
	@dirs=$$(uv run --project "$(RELEASE)" python -c 'from podbay.accounts import discover; print("\n".join(str(a.config_dir) for a in discover()))') \
	  || { echo "✗ cannot list the Claude config dirs; statusLine not written" >&2; exit 1; }; \
	echo "$$dirs" | while IFS= read -r d; do \
	  [ -n "$$d" ] && [ -f "$$d/settings.json" ] || continue; \
	  jq '.statusLine = {"type":"command","command":"sh $(RELEASE)/statusline.sh"}' \
	    "$$d/settings.json" > "$$d/settings.json.tmp" && mv "$$d/settings.json.tmp" "$$d/settings.json" \
	    && echo "→ $$d/settings.json statusLine"; \
	done

# A push alone leaves the installed copy behind, and nobody remembers the
# second step, so the push and the install are one target.
ship:
	@git push origin main
	@$(MAKE) install

# Head Jeeves' instructions, linked into the repo every session starts from
# (the home repo), where Claude Code picks skills up. A link, so the skill
# in this checkout stays the one copy.
install-skill:
	@test -n "$(HOME_REPO)" || { echo "usage: make install-skill HOME_REPO=<path>"; exit 1; }
	@mkdir -p "$(HOME_REPO)/.claude/skills"
	@ln -sfn "$(CURDIR)/skills/head-jeeves" "$(HOME_REPO)/.claude/skills/head-jeeves" && echo "→ $(HOME_REPO)/.claude/skills/head-jeeves"

# The real TUI mounted headless over made-up sessions, and the phone app's
# board from the vision mock, rendered to PNG by Playwright. The first run
# downloads Chromium.
shots:
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(PODBAY) --with playwright python scripts/shots.py

# The landing page as a reader sees it, from site/ on a local port by
# default. Not committed: the proof for one change.
page-shots:
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(PODBAY) --with playwright python scripts/page_shots.py $(if $(URL),--url $(URL))

# The stats board as a reader sees it, live by default. Not committed.
# The podbay mobile vision mock (docs/adr/0001-podbay-mobile.md), one PNG per
# screen. Committed: the build is checked against these.
mobile-shots:
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(PODBAY) --with playwright python scripts/mobile_shots.py

stats-shots:
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(PODBAY) --with playwright python scripts/stats_shots.py $(if $(URL),--url $(URL)) $(if $(DATA),--data $(DATA)) $(if $(LIVE),--live $(LIVE))

# The today-so-far Lambda (analytics/live/) with its two pure-Python
# dependencies, laid out for Terraform's archive_file. Pure Python, so the
# build machine's platform does not matter; --no-compile keeps the zip's
# hash a function of the sources alone.
live-build:
	@rm -rf infra/.build/live && mkdir -p infra/.build/live
	@uv pip install --quiet --no-compile --target infra/.build/live --python 3.13 -r analytics/live/requirements.txt
	@$(PODBAY) python scripts/vendor_clavesa_bots.py infra/.build/live || { rm -rf infra/.build/live; exit 1; }
	@cp analytics/live/handler.py infra/.build/live/
	@echo "→ infra/.build/live ($$(du -sh infra/.build/live | cut -f1))"

# After a clavesa upgrade, once a pipeline run has refreshed the runner:
# records the version and the hashes of its clavesa_bots files that the
# Lambda zip must carry (analytics/live/clavesa_bots.pin).
live-pin:
	@$(PODBAY) python scripts/vendor_clavesa_bots.py --pin

# site/tracker.js and mobile/app/tracker.js are clavesa's web-tracker/tracker.js
# of a public release tag, pinned in analytics/tracker.pin. tracker-pin copies
# the tag's file into both and pins it (VERSION=v2.34.2); tracker-check checks
# the copies and the pin against the tag (make check runs it). make deploy and
# make mobile-deploy refuse a copy that is not the pin's.
tracker-pin:
	@test -n "$(VERSION)" || { echo "VERSION=<clavesa tag>, e.g. VERSION=v2.34.2"; exit 1; }
	@python3 scripts/vendor_tracker.py --pin $(VERSION) && python3 scripts/stamp_sw.py

tracker-check:
	@python3 scripts/vendor_tracker.py --tag

# One pageview beacon as an iPhone (the bot filter lets it through), then
# polls /data/live.json until the day's visits grow. The visit counts on
# the board like any other; run it when the delay is in question.
live-check:
	@$(PODBAY) python scripts/live_check.py $(if $(URL),--url $(URL))

live-logs:
	@$(AWS) logs tail /aws/lambda/podbay-live --since 3h --format short

# The Lambda's own code over the log files again, from this machine, for
# the days named (default today and yesterday). Run it after a change to
# the row shape, so the board is not empty until tomorrow.
live-backfill: live-build | infra/.terraform
	@AWS_PROFILE=$(PROFILE) TABLE=$$($(TF) output -raw live_table) SITE_BUCKET=$$($(TF) output -raw bucket_name) \
	  LOGS_BUCKET=$$($(TF) output -raw logs_bucket_name) \
	  $(PODBAY) --with boto3 --with crawlerdetect==0.4.3 --with tzdata python scripts/live_backfill.py $(DAYS)

# The podbay mobile API Lambda (mobile/api/) for Terraform's archive_file.
# py_webauthn needs cryptography, a compiled wheel, so the install asks for
# Lambda's platform (Linux arm64), never this Mac's.
mobile-build:
	@rm -rf infra/.build/mobile-api && mkdir -p infra/.build/mobile-api
	@uv pip install --quiet --no-compile --target infra/.build/mobile-api --python-version 3.13 \
	  --python-platform aarch64-manylinux2014 --only-binary :all: -r mobile/api/requirements.txt
	@cp mobile/api/handler.py infra/.build/mobile-api/
	@echo "→ infra/.build/mobile-api ($$(du -sh infra/.build/mobile-api | cut -f1))"

# The Terraform outputs the mobile scripts read, as environment variables.
MOBILE_ENV = AWS_PROFILE=$(PROFILE) MOBILE_URL=$$($(TF) output -raw mobile_url) \
  MOBILE_POOL_ID=$$($(TF) output -raw mobile_pool_id) MOBILE_CLIENT_ID=$$($(TF) output -raw mobile_client_id) \
  MOBILE_TEST_CLIENT_ID=$$($(TF) output -raw mobile_test_client_id) MOBILE_TEST_EMAIL=$$($(TF) output -raw mobile_test_email) \
  MOBILE_TEST_PASSWORD=$$($(TF) output -raw mobile_test_password) MOBILE_TABLE=$$($(TF) output -raw mobile_table) \
  MOBILE_STATE_BUCKET=$$($(TF) output -raw mobile_state_bucket)

# The phone app (mobile/app/) to its bucket. config.js is written here from
# Terraform, plus the public half of the Web Push key from VAPID_PARAM, the
# SSM parameter the push sender keeps its keys in ({"vapid_public": ...}).
# Everything revalidates, the pixel is never stored.
VAPID_PARAM ?= /jeeves/push
mobile-deploy: | infra/.terraform
	@python3 scripts/vendor_tracker.py
	@BUCKET=$$($(TF) output -raw mobile_bucket); DIST=$$($(TF) output -raw mobile_distribution_id); \
	VAPID=$$($(AWS) ssm get-parameter --name "$(VAPID_PARAM)" --with-decryption --query Parameter.Value --output text \
	  | python3 -c 'import json,sys; print(json.load(sys.stdin)["vapid_public"])'); \
	printf 'window.PODBAY = {"region": "%s", "clientId": "%s", "vapidKey": "%s"};\n' "$$($(TF) output -raw mobile_pool_id | cut -d_ -f1)" \
	  "$$($(TF) output -raw mobile_client_id)" "$$VAPID" > mobile/app/config.js && \
	python3 scripts/stamp_sw.py && \
	$(AWS) s3 sync mobile/app "s3://$$BUCKET" --delete --exclude ".*" --exclude "t.gif" --cache-control "public,no-cache" --only-show-errors && \
	$(AWS) s3 cp mobile/app/t.gif "s3://$$BUCKET/t.gif" --cache-control "no-store" --content-type "image/gif" && \
	$(AWS) cloudfront create-invalidation --distribution-id "$$DIST" --paths "/*" >/dev/null && \
	echo "✓ deployed → $$($(TF) output -raw mobile_url)"

# The live app on an emulated iPhone 16 as the test user; screenshots into
# .shots/. SEND=1 also adds a virtual passkey (inside a window this opens)
# and sends one test message, which the Mac never types.
# The live Sites tab as the test user in WebKit, against the Mac's file:
# make mobile-sites-check SITES=~/path/to/sites.json
mobile-sites-check: | infra/.terraform
	@$(PODBAY) --with playwright python -m playwright install webkit >/dev/null
	@$(MOBILE_ENV) $(PODBAY) --with playwright python scripts/mobile_sites_check.py --sites $(SITES)

mobile-test: | infra/.terraform
	@node scripts/sw_check.mjs
	@node scripts/auth_check.mjs
	@$(PODBAY) --with playwright python -m playwright install chromium >/dev/null
	@$(if $(SEND),$(PODBAY) podbay mobile passkey-allow >/dev/null &&) \
	  $(MOBILE_ENV) $(PODBAY) --with playwright python scripts/mobile_app_check.py $(if $(SEND),--send)

# The phone app's errors of the last 7 days from the nightly rollup
# (analytics/clavesa/podbay-mobile-traffic), per message and page.
mobile-errors:
	@AWS_PROFILE=$(PROFILE) $(PODBAY) python scripts/mobile_errors.py

# The API through CloudFront as the test user: refusals and reads.
mobile-check: | infra/.terraform
	@$(MOBILE_ENV) $(PODBAY) --with boto3 python scripts/mobile_check.py

plan: live-build mobile-build
	$(TF) init -input=false -backend-config="bucket=$(TFSTATE_BUCKET)"
	$(TF) plan -out=tfplan

apply:
	$(TF) apply tfplan

outputs: | infra/.terraform
	@$(TF) output

# Everything revalidates (no fingerprinted names here), the tracker pixel is
# never stored (a cached pixel never reaches the edge and is never logged),
# and data/ is excluded because the analytics pipeline owns it.
deploy: | infra/.terraform
	@python3 scripts/vendor_tracker.py
	@BUCKET=$$($(TF) output -raw bucket_name); DIST=$$($(TF) output -raw distribution_id); \
	$(AWS) s3 sync site "s3://$$BUCKET" --delete --exclude ".*" --exclude "data/*" --exclude "t.gif" \
	  --cache-control "public,no-cache" && \
	$(AWS) s3 cp site/t.gif "s3://$$BUCKET/t.gif" --cache-control "no-store" --content-type "image/gif" && \
	$(AWS) cloudfront create-invalidation --distribution-id "$$DIST" --paths "/*" >/dev/null && \
	echo "✓ deployed → $$($(TF) output -raw site_url)"

analytics:
	analytics/run-analytics.sh; tail -3 analytics/logs/analytics.log

# Human sessions per day in both pipelines, from the local warehouse.
# BEFORE=<file> also lists the days that moved (a clavesa upgrade).
human-sessions:
	@CLAVESA_WORKSPACE=$(CURDIR)/analytics/clavesa AWS_PROFILE=$(PROFILE) python3 scripts/human_sessions.py $(BEFORE)

# The phone app on an emulated iPhone 16 over tests/fixtures/mobile, no AWS:
# shots into .shots/mobile-fixture-after-*, and the checks (the chat in
# time order, line replies in their sheet). BEFORE=<commit> also shoots
# that commit's app as mobile-fixture-before-*.
mobile-fixture:
	@$(PODBAY) --with playwright python -m playwright install chromium webkit >/dev/null
	@$(if $(BEFORE),rm -rf .shots/app-before && mkdir -p .shots/app-before && git archive $(BEFORE) mobile/app | tar -x -C .shots/app-before && \
	  $(PODBAY) --with playwright python scripts/mobile_fixture.py --app .shots/app-before/mobile/app --prefix before --no-check &&) \
	  $(PODBAY) --with playwright python scripts/mobile_fixture.py
