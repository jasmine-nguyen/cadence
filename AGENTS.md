Shared context for every card in the Cadence Linear team. Read this, then the card. Cards only hold what's specific to them.

## Board

Linear team: `cadence`
Card prefix: `CAD`
Default card label: `Feature`

## Filing cards

Cards are Linear issues in the `cadence` team. Every card title follows
`<icon> <title>` — e.g. `🚀 Show the adjusted plan in the app`.
Linear assigns the ticket number (`CAD-82`). Search Linear before filing so you
don't file a duplicate. Give each card the label that matches its icon:
🧪 Test · 🚀 Feature · 🐞 Bug · 🏗️ Tech debt · 🔬 Spike · 🗑️ No longer needed.

## What we're building

A running coach that adjusts the plan when life happens (illness, menstrual cycle, missed runs, poor recovery), which Runna can't. A nightly job reads Jas's COROS data, decides in plain code whether the plan needs changing, asks Claude only when it does, and writes the plan back to COROS (and pushes strength workouts to her Speediance Gym Monster 2). An Expo (React Native) client app shows the plan; Phase 3 connects it to real data.

The Expo app already exists: all 30 frames are built (PRs #2 and #3), running on seeded data in `src/state/data.ts`. Phase 3 is connecting it to real data, not building screens. Design reference: `design_handoff_full_app/`.

Three goals shape scope: (1) a real app Jas uses, (2) a portfolio piece for architect interviews, (3) hands-on AWS Solutions Architect practice. Don't over-build for multiple users, but keep a `user_id` on data.

## Current decisions (as of 2026-10-03)

- **Develop on Mac**, in the existing GitHub repo `jasmine-nguyen/cadence`.
- **Runtime: AWS Lambda**, triggered by **EventBridge Scheduler** at 22:00 **`Australia/Melbourne`** (Scheduler supports time zones; classic EventBridge cron rules are UTC-only). It starts `cadence-nightly-starter`, which invokes `cadence-nightly` once per person with an active or paused plan or a stored COROS login (async, event `user_id`), so each night has its own 15 minutes and fails alone; logs name a person by the first 8 characters of their id only. The Pi is no longer the runtime. To be recorded in ADR-008.
- **IaC: Terraform.** State in S3 with native locking (`use_lockfile = true`). **No DynamoDB** — DynamoDB locking is deprecated. A one-time `infra/bootstrap` config creates the state bucket (versioning + encryption + block public access); `infra/main` names it in its backend block.
- **AWS region: Sydney (`ap-southeast-2`)**, where the spike runs succeeded (Jas, 2026-10-03).
- **Secrets: AWS Secrets Manager**, one secret holding a JSON object with all keys (Claude, Turso, `CADENCE_CREDS_KEY`, …). Terraform creates the empty secret only; values are set via CLI/console so they never appear in code or Terraform state. Each person's COROS and Speediance logins live encrypted in the database (`account_logins`), not in the secret.
- **Releases: GitHub Actions** (`.github/workflows/deploy.yml`). Merges to `main` touching `infra/` or `backend/` apply `infra/main` via OIDC roles from `infra/bootstrap` after the backend tests pass; PRs get a plan comment. The build job has no AWS login. The plan role is Cadence-scoped; the apply role is service-wide and admin-equivalent.
- **Daily reminder: Expo Push Service.** The app saves its Expo push token on the server; a Lambda (`cadence-reminder`) runs every 15 minutes and sends the push over HTTPS (standard library), so it always follows the latest plan. The message is only the run's title and minutes plus "Tap for why today": never WHY TODAY or other health text.
- **Database: Turso (serverless SQLite)** — ADR-006. Plain SQLite file for local dev.
- **COROS: direct, no Intervals.icu (ADR-005).** All reads and writes go through the community library `cygnusb/coros-mcp` (web login only). The official MCP server isn't used (ADR-010).
- **AI: Claude API behind a swappable planner interface** so another provider can be added later.
- **When Claude is called (ADR-009):** only for a new plan (new goal or block) and for adjustments. The nightly check is plain code; most nights change nothing. Jas's edits (sick, period, skip, pause) come from the app; skip and pause need no AI. The coach hearing about a skip (with its reason) on the skipped day's night is an adjustment, which this allows. Claude Code Routines only for optional jobs, never the nightly check.
- **Strength content: ADR-007 (decided 2026-12-04):** Cadence generates strength workouts and pushes them to the GM2 through `speediance-cli`; Fitbod is out.
- **Weekly split is per plan,** chosen in the app (run days + strength days, at least one rest day). Jas: 4 run; strength days can be chosen again. Which weekday gets what is up to the planner.

## Repo layout

```
cadence/
├── CLAUDE.md
├── app/                      # Expo Router screens (exists)
├── src/                      # Expo app components, state, theme (exists)
├── design_handoff_full_app/  # design reference for the app (exists)
├── docs/                     # conventions (decision records: Jas's Obsidian vault, projects/cadence/adr/)
├── backend/
│   ├── nightly.py            # run_nightly() — all logic, no AWS knowledge
│   ├── activity_details_backfill.py  # one-off: fills older runs' start times and splits from COROS
│   ├── benchmark_results.py  # the 5-min benchmark's distance from its laps (nightly), + a day's lap layout command
│   ├── handler.py            # thin Lambda handlers: handler (nightly), nightly_starter_handler (starts each person's night), api_handler (app's server), plan_generation_handler (app's plan build), reminder_handler (daily reminder), pre_sign_up_handler (sign-up invite check)
│   ├── app_api.py            # the app's server addresses: one function + one ROUTES line each
│   ├── today_summary.py      # the Today screen's reply (GET /today), read-only
│   ├── check_in.py           # missed-runs check-in: count, dismiss, start, the coach re-plan worker
│   ├── post_run_message.py   # Today's "Nice work" line after a done run, plain code
│   ├── plan_overview.py      # the Plan screen's reply (GET /plan), read-only
│   ├── strength_days.py      # her saved strength days: Plan/Today rows, skip, and the week rules' items
│   ├── strength_pushes.py    # nightly: sends tomorrow's strength workout to the GM2 once, recorded in strength_pushes
│   ├── insights_summary.py   # the Insights screen's reply (GET /insights), read-only
│   ├── ad_hoc_runs.py        # runs she adds in the app (POST /workouts), outside the plan
│   ├── menstrual_cycle.py    # her period starts, logged in the app (dates only)
│   ├── running_shoes.py      # her current shoes (GET /shoes/current, POST /shoes) and their km
│   ├── daily_reminder.py     # the run-day push (reminder_handler, every 15 min) through Expo
│   ├── coros_client.py
│   ├── speediance_client.py  # runs speediance-cli (bundled at bin/ in the zip) with the secret's Speediance keys
│   ├── exercise_catalog.py   # her GM2 exercise shortlist (owned accessories), refreshed from the Mac
│   ├── strength_generation.py  # the strength coach: one checked GM2 workout (a new plan stores one per focus; --focus prints a sample)
│   ├── workout_planner.py + workout_planners/claude.py
│   ├── plan_generation.py    # new plan from config.yaml: saved, then COROS week (--dry-run prints it; --strength-only refills gym days)
│   ├── workout_steps.py      # planner blocks → coros-mcp heart-rate steps
│   ├── plan_adjustment.py    # nightly plan adjustment: ask Claude, save the changes (+ example preview)
│   ├── plan_validation.py    # checks planner replies (shape + coaching rules)
│   ├── db.py
│   ├── migrations/           # numbered SQL files, applied on release before the new code; python -m backend.db locally
│   ├── secrets.py            # Secrets Manager in AWS, .env locally
│   ├── account_logins.py     # each person's encrypted COROS/Speediance logins; user_credentials + copy-from-secret
│   ├── config.yaml           # goal settings (gitignored; copy config.example.yaml)
│   ├── lambda_package.py     # builds the Lambda zip: python -m backend.lambda_package
│   ├── lambda-requirements.txt  # pinned deps coros-mcp needs (installed --no-deps)
│   └── prompts/
└── infra/
    ├── bootstrap/            # S3 state bucket, run once
    └── main/                 # Lambdas, Scheduler, IAM, secret, logs; api.tf: Cognito + HTTP API
```

`app/` belongs to Expo Router (file-based routing), so all Python code lives in `backend/`.

**Key pattern:** `run_nightly()` must run on the Mac with no AWS involved. `handler.py` is the only file that knows about Lambda.

## Checks

The build runs these after every implementation round and once more before it
pushes, from the repo root, one per line. Any non-zero exit sends the work back
to the implementer. The build won't start without this block. They mirror
`client-tests.yml` and `python-tests.yml`. The backend tests run with the root
`.venv` Python, where setup (CLAUDE.md) installs pytest. There's no lint check:
the repo has no ESLint config.

The typecheck clears `.expo/types` first. That cache of route types is only
refreshed by the dev server, so it goes stale whenever a build adds a screen;
CI never has it, so this matches CI.

App tests (Jest, `jest-expo` preset) live next to their module as
`src/<path>/<module>.test.ts`, never under `app/` (Expo Router would treat them
as screens) and never in `tests/` (that's pytest's).

```checks
rm -rf .expo/types && npm run typecheck
npx expo export -p ios --output-dir "$(mktemp -d)"
npm test -- --ci
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m pytest
```

Agents check screens in the Simulator with the `simulator-check` skill
(`.claude/skills/simulator-check/`, needs AXe: `brew install cameroncooke/axe/axe`).
The build's QA only drives the Simulator when Metro is running from the build's
own checkout; otherwise screen checks stay manual.

## Lambda constraints

- Only `/tmp` is writable. Put token caches there (e.g. `SPEEDIANCE_TOKEN_CACHE=/tmp/speediance/token.json`, COROS tokens likewise). Expect a fresh login after cold starts.
- Default Lambda timeout is short — raise it; the Claude call and several API calls take time.
- Target arm64 (Graviton). Any bundled binary must be built for `linux/arm64`.
- Set `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring` — coros-mcp's login otherwise tries to use a system keyring and hangs on headless machines.

## Python conventions

Follow these for every Python file and environment variable you name:

@docs/python-conventions.md

## Working rules

- Never hardcode or commit secrets. `.env`, token caches, `*.tfvars`, `*.tfstate`, `.terraform/` are gitignored. Commit `.terraform.lock.hcl`.
- Writes to COROS / Speediance should be idempotent: a retried run must not create duplicate workouts.
- Coaching is conservative by default: when unsure, hold back rather than push harder.
- App screens never send Jas out to COROS or a browser: show the data in the app. iPhone sizes only, no iPad.
- Keep docs up to date in the same change (AGENTS.md, READMEs, ADRs and cards): short and to the point.
- Jas prefers to be guided and to write code herself: explain choices, keep changes small, one card at a time.

## Coding standards

- No copy-pasted code, in app code or tests. Before writing a function,
  component, setup or helper, search for one that already exists (app code:
  `src/components/`, `src/state/`, `src/features/`, `backend/`; tests:
  `tests/support/`, created the first time it's needed). If the same code would
  end up in 2+ files, move it into a shared place in the same change and import
  it — never copy it from another file.
- Plans must say "use / add a shared helper" — never "copy the pattern
  from <other file>".
- Reviewers treat copied code as a must-fix, not a follow-up card.

## Known gotchas

- COROS region `us`, endpoint `teamapi.coros.com`.
- Turso is reached over HTTPS with the standard library (no libsql: no arm64 wheel); errors never include the URL or token.
- Core tables exist (`backend/migrations/0001_create_core_tables.sql`). Plan changes never edit a workout: the old row becomes `replaced`, new rows carry the `adjustment_id`. `plans.days_per_week` means run days; `plans.strength_days_per_week` (migration 0002) holds strength days.
- Migrations apply to Turso on release, before Terraform apply (`deploy.yml`, reading `cadence/prod`); a failed one stops the release. Keep them additive: the old code runs on the new database for a while.
- The cost budget (`cadence-monthly-cost`) counts only `project = cadence`-tagged costs (the account is shared with Abundo); the `project` cost allocation tag is Active in Billing (check: `aws ce list-cost-allocation-tags --tag-keys project`).
- SQLite enforces foreign keys only with `PRAGMA foreign_keys = ON` per connection; `backend/db.py` sets it at local connect and sends it in every Turso pipeline (each is a fresh stream).
- Cycle and sleep aren't read from COROS (ADR-010). Don't use the official server, and never use coros-mcp's mobile login: it logs the phone app out.
- Run writes (add, remove) go through coros-mcp.
- Planner replies (new plan, adjustment) pass `backend/plan_validation.py` (one retry, then `ok: False`). New plans are held to the plan's weekly split there; adjustments too, per plan week they touch (counting the rest of a plan week past the coming 7 days). Every run a reply adds or changes needs watch steps (`blocks: []` would never reach the watch). The nightly check asks the planner on flagged nights (once a night), saves the changes before the COROS sync, and treats not-ok as a failed night: it syncs the unchanged week, then exits non-zero so the CAD-41 alarm emails. The coach's save (nightly and check-in) is all or nothing: if, while it answered, she skipped or moved a run it changes or moved a run onto a day it uses, or paused, her edit wins and nothing is saved (a check-in ends failed). The night is normal (`the plan changed while the coach answered; nothing saved`, or `the plan was paused while the coach answered; nothing saved`; the sync and GM2 push still run).
- Cycle data is sensitive: pass only what the planner needs, never log it.
- Cadence no longer adds strength to COROS (it goes to the GM2); the calendar sync still lists and removes any `Cadence · ` entry by name, strength included.
- `remove_scheduled_workout` returns `None` on success.
- Run writes go through coros-mcp (`backend/coros_client.py`). Cadence names its workouts `Cadence · <name>` and only ever matches or removes those.
- A calendar entity started from the watch carries `labelId` = the activity id; the nightly check pairs by that, never by length. Indoor runs are `sportType` 101; coros-mcp doesn't name them, so Cadence names them `Indoor run` (`backend/coros_client.py`).
- The nightly check saves today's results: done (+ activity id and actuals; partly done = done with fewer minutes) or missed. Done never goes back to missed; a run after 22:00 stays missed for now. Unplanned runs are saved as done one-offs (`plan_id` NULL, no `coros_name`); the day read leaves them out.
- The Activities screens (`backend/activity_history.py`) read saved `done` workouts only: the app server never calls COROS. The nightly check saves each run's Melbourne start time (`actual_started_at`) and per-km splits (`actual_splits_json`); runs saved before then are filled once by `python -m backend.activity_details_backfill` (COROS reads only, fills empty fields only). With Units = Miles the Activities replies re-cut them per mile (`backend/run_splits.py`, even pace assumed inside each km). "Moving time" is COROS's total duration, pauses included.
- Insights (`GET /insights`, `backend/insights_summary.py`) reads saved runs only, for Mon–Sun weeks in her time zone; each metric has `dataReady` and the app locks a card without it. Streak = planned runs done in a row (skipped passed over, missed breaks it). The app locks Consistency when the plan has no runs this week and hides a 0 streak. Volume counts every done run (one-offs too) in km; the app writes it in her units. Easy effort = share of this week's easy-intent running time (hard sessions and benchmarks left out) with an average HR at or under the easy band's top. Recovery unlocks after 3 days of resting HR or HRV in `daily_signals` (no sleep); readiness is `summarise_recovery`, null without data today or yesterday. Benchmark unlocks with her first saved result: the latest (metres, or yards with Miles, through `formatShortDistance`) and, from the second, the change since the one before. Never log the values.
- Shoes (`backend/running_shoes.py`, `GET /shoes/current`, `POST /shoes`; COROS has no gear data): one current pair per user, added or replaced in Settings; replacing retires the old pair (kept). Shoe km = starting km + her saved done runs (one-offs too) from the start day, so a run counts after the nightly check. Insights' shoe card turns gold from 85% of the Settings limit (`shoeCard`, `src/state/insights.ts`). The name is her text: never logged or echoed in errors.
- The Today "Nice work" line (`backend/post_run_message.py`) is plain code built at `GET /today` from saved data (actuals, planned minutes, rating, next planned run) in `users.units`. Nothing stored, no Claude (ADR-009), never uses the feedback note. It shows only from the nightly check until midnight Melbourne (Today shows today's run only).
- Post-run feedback (`backend/workout_feedback.py`, `POST /workouts/{id}/feedback`) is saved only for her own done runs; saving again overwrites it. The nightly coach gets the last 7 days of ratings and notes. Notes may hold health details: send them only to Claude, never log them or put them in errors.
- The 5-min benchmark's result (`backend/benchmark_results.py`) is `workouts.benchmark_distance_m` (whole metres), saved by the nightly check on done `session_type = 'benchmark'` workouts only. Strict rule: exactly one planned 5-min `Steady run` step, exactly one per-step lap group (not 1 km auto-laps, not the whole run) with one lap per planned step (repeats written out), and that step's lap lasting 300 s ± 2; anything else, or a failed lap read, saves nothing and never clears a saved value. The per-step layout is a guess until her first real benchmark is checked with `python -m backend.benchmark_results --date YYYY-MM-DD --dry-run` (prints lap types, counts and field names only; manual check in `docs/pending-manual-checks.md`, CAD-73 stays open until then). Health data: never print or log the distance.
- Splits come from `fetch_activity_detail`'s lap group with `lapDistance` 100000 (the watch's automatic 1 km laps; `type` -1 is the whole run). Lap distances are in cm and lap `time` in hundredths of a second with pauses left out. Without a 1 km group (a structured workout's per-step laps aren't confirmed to have one), the first other non-whole-run group is cut into km, assuming even pace inside a lap.
- The calendar sync (`backend/calendar_sync.py`) owns `Cadence · ` entries for tomorrow plus 6 days; names carry minutes, e.g. `Cadence · Easy run · 30 min`. The nightly check runs it every night, paused nights included (that's what takes a paused plan's runs off the watch). One sync at a time per user (`calendar_sync_locks`): a second waits for the first, so the nightly check and a check-in syncing at once never add a run twice. A sync renews its lock before each COROS write, so a slow one is never taken over as stopped (3 min); one that lost its lock stops writing.
- The app's server (`backend/app_api.py`) takes the user from the login's `sub` only, never from the request, and serves only verified emails in the secret key `CADENCE_INVITED_EMAILS` (comma-separated, any case; others get 403, no row written); an invited login's first `/me` creates its row. A login not on the saved list re-reads the secret once, so a new invite works right away; a removal reaches the server only on its next read, so also delete or disable that Cognito user. Each invited person gets their own nightly check and reminders; CLI tools need `--user-id` once there's more than one user. An outage (503) logs the error's type only and drops the saved secret, so a rotated Turso token is picked up on the next request.
- COROS and Speediance logins are per person (`backend/account_logins.py`, migration 0021): one Fernet-encrypted row per service (email, password, region, plus the row's user and service, checked on read), key `CADENCE_CREDS_KEY` in the secret. `user_credentials(database, secrets, user_id)` is the only source of `COROS_*`/`SPEEDIANCE_*` login keys for every sign-in (nightly, check-ins, plan builds, the login check, every command); it always drops the secret's own, so there's no fallback: no stored login means "COROS credentials missing" (Speediance: exit 2). Never print, log or return a login, not even the email. Each Speediance email gets its own token cache folder (`cli_environment`; under `SPEEDIANCE_TOKEN_CACHE`'s folder, else the temp folder's `cadence-speediance/`), so a shared GM2 never crosses accounts, on the Mac too. A login is tested live with `coros_client.check_login` (`CorosLoginError` kind `refused` only for a result code in `_WRONG_LOGIN_CODES`, `1030` seen for an unknown account; a wrong password on a real account is unconfirmed; any other code is `unavailable`) and `speediance_client.check_login(..., fresh_token_cache=True)` (an empty temp cache, so a cached token can't hide a wrong password). `python -m backend.account_logins copy-from-secret` copies the secret's logins into the only user's row (safe to rerun, prints no values), the only code that reads them from the secret. Settings → Connected accounts (`GET /me/accounts`: connected and when, never the login; `PUT /me/accounts/{coros|speediance}`) tries the login live inside the save (12 s cap; API Lambda timeout 29 s) through the checker `handler.api_handler` passes in, and saves only when it works: else 422 `login refused` / `login timed out` / `service unavailable`, nothing saved; bad input is 400 `bad login`, never echoed. A COROS or Speediance account another person already uses is 409 `account in use` (each sync removes every `Cadence · ` entry; GM2 pushes are named by date only); the app's sheet says which service's account is taken.
- The app builds a plan through `POST /plan/generate`: a background Lambda from the same zip (`plan_generation_handler`), one run at a time, never retried, refused (409 `accounts not connected`, nothing saved) until both COROS and Speediance logins are stored (onboarding step 4, `app/onboarding/accounts.tsx`, reuses Settings' sheet); the API Lambda itself never calls Claude, and signs in to COROS or Speediance only to test a login she's saving. Progress is in `plan_generation_runs` (`GET /plan/generate`); its `goal_json` holds health data and is never returned or logged. A plan (app or command) starts on the first Monday on or after `earliest_change_day` an hour from now (`plan_start_monday`), so a build from 21:00 Sunday Melbourne starts the Monday after next: the 22:00 check sends only tomorrow's GM2 workout.
- Missed-runs check-in (`backend/check_in.py`): 2 missed runs in a row (saved results before today; done ends the count, a run outside the plan too; skipped and still-planned past runs are passed over; only misses after the last check-in count, a stopped one aside) badge Today's bell. "I'm fine" saves a dismissal; "Adjust my plan" runs the coach on the plan-build Lambda (`check_in_id` event) and saves `check_in` adjustments. The worker claims a check-in once (`check_ins.claimed_at`), so an event delivered twice asks the coach once. Both coach saves (nightly and check-in) re-check "already changed tonight" inside the save's transaction, so only one saves. A check-in's change doesn't hold the night: the nightly check still asks the coach when the night is flagged (recovery, cycle, a miss or skip) and sees the changed plan; a check-in can't start or save once the plan changed that day (`adjusted_tonight`). A check-in still running doesn't hold the night (it may fail): the nightly check asks anyway, and the first change saved wins. Restart runs are capped at this plan week's longest run, else her shortest planned run. Refused (409) on a night already adjusted or during a plan build, and a build is refused during a check-in. Her reason is health data: Claude only, never replies or logs. On a plan with a goal date the coach may add 1 or 2 whole restart weeks from next Monday: every later run, week name, `target_date` and `weeks_total` move back by whole weeks (so weekdays keep their runs), using the same shift as resume. Plan and Today show the goal date; Plan says when runs fall past it.
- The app skips a run with `POST /workouts/{id}/skip` (planned, today or later, active plan only). A skipped run is never turned missed and leaves the watch from the earliest change day on; a synced entry before it (today's, or tomorrow's from 22:00) stays on the watch, and the skip sheet tells her so (`onWatchToday`, `plan_pause.still_on_watch`, the rule behind a move's `stillOnWatch` too). Today shows a skipped day as a rest day. If she runs a skipped day anyway, the nightly check saves it as an unplanned one-off; the skipped row stays skipped. A skip of a plan run today flags the nightly check (an added run's skip doesn't); the planner gets it with its reason (never logged), plus her other skips from the last 6 days and the coming week. It may move today's skipped run (kind `skip`) and never puts a run on a skipped day. A skip made ahead reaches the coach only on its own night, or as background on the next flagged night.
- She adds her own easy run with `POST /workouts` (`backend/ad_hoc_runs.py`): `plan_id` NULL, title `Added run`, from the earliest change day (`earliestChangeDate`: tomorrow, or the day after from 22:00) to today + 7 and, with a plan, no later than its last week's Sunday (`lastPlanDay` on `GET /plan`, `plan_overview.last_plan_day`: it moves with a resume or restart weeks), one a day, by minutes or by distance (sent as km; on the watch as a metres step named in her units, e.g. `· 2 mi`; scored on distance). The app makes the id: a retry with the same id is a safe repeat, and with another day or length it's 409 `id already used for another run` (the first one stays). It's a one-off: the planner never sees upcoming ones and a missed or skipped one doesn't flag the night; once done it counts like any run. Plan and Today show it (and done one-offs) on its day, outside the plan's totals. Skip is how she removes one: it leaves the watch from tomorrow. Added runs stay on the watch while the plan is paused (skip to remove).
- The app moves a run with `POST /workouts/{id}/reschedule` (`backend/workout_reschedule.py`): within its Mon–Sun plan week, swapping with a planned run already on that day. Every resulting date is on or after the earliest change day (`earliest_change_day`, shared with resume and added runs: tomorrow, or the day after from 22:00). The week's rules are checked in plain code and a move that breaks one is refused (409 with a `rule`), nothing saved; the coach doesn't re-balance yet. The save is all or nothing (`replace_all_or_fail`: a run the nightly check saved meanwhile rolls it back). The watch catches up at the nightly sync; `stillOnWatch` names a day the watch still shows a moved run on.
- The app logs in with plain HTTPS calls to Cognito (`src/auth/cognito.ts`, no Amplify). The refresh token and email live in the iOS keychain (`expo-secure-store`); the ID token stays in memory. Server calls go through `src/api/server.ts`, which sends the **ID token** (the server refuses the access token). A 403 or a 409 `profile conflict` (her email on another login) from `/me` is a refused login (`loginRefused`): the app signs out and doesn't keep the login. A log-in keeps its login only when its `/me` works or is offline (the code screen then goes on to onboarding and retries `/me` every 5 s until it reaches the server, which creates her row); any other failure signs out again. App start retries `/me` the same way while offline, and once more after the next working `GET /today` if it failed; until her `/me` has loaded, a Settings save sends nothing and says it couldn't save (her saved settings aren't on screen yet). A log-in waits for a sign-out still clearing the old login, so that clear can't remove the new one. Signed out on any screen but the start screen and the login routes (`shouldGoToLogin`, `src/auth/signedOutRedirect.ts`), the app closes modals and opens Login. Self sign-up is open to invited emails only: the pool's pre-sign-up trigger (`cadence-sign-up`, `pre_sign_up_handler`) reads `CADENCE_INVITED_EMAILS` on every sign-up and refuses anyone else (error text `not invited`) before a code is sent; it logs the outcome only. To invite someone, add their email to that key in `cadence/prod`. The trigger also runs for `admin-create-user`, so invite a test account's email first. MFA is off, so emailed codes are only for confirming a sign-up or resetting a password.
- The last successful watch sync is `users.coros_synced_at`, stamped only by `sync_calendar`; Today warns past 26h (`src/state/watchSync.ts`), and Check again only re-reads Cadence.
- Settings save through `PATCH /me` (units, reminder time with null = off: the time is kept in `users.reminder_time` and `reminder_on` says on/off, shoe threshold). The reminder time is picked in 15-minute steps (5:00 AM–9:45 PM) while the switch is on; switching on saves the time shown; sign out also revokes the refresh token.
- Daily reminder (`backend/daily_reminder.py`): the app registers the phone with `PUT /me/push-token` (when the switch turns on, and after every working `/me` at log-in or start-up, reminder on or off, only if iOS already allows notifications: it never prompts then; the server takes the token off any other account, so the phone's last person's reminders stop); sign-out sends null, waiting 5 s at most. Each tick checks every person (`send_reminders_now`); one failed push is logged by short id and fails the tick after the others are sent. Sent when the person's time (`users.timezone`) is in [reminder time, +15 min) , the plan is active and today has a planned run (the plan's or one she added); never on a rest or skipped day, while paused, or twice a day. Claim then send (`reminder_sent_on`, `UPDATE … RETURNING`): a failed send loses that day's reminder rather than doubling it. A dead token (`DeviceNotRegistered`) is cleared. The token and message are never returned or logged. A run done in the morning is still reminded (results are saved at 22:00). Tapping opens Today.
- Weather (`GET /weather/{date}`, `backend/weather_forecast.py`) is Open-Meteo (free, no key) called from the app server, at a fixed Melbourne point (no location stored), for the hour of her reminder time, else 18:00; 3s timeout, any failure is a 503. Only planned runs get it; the app fetches it again each time Today or the run's page comes into focus or the app returns to the front and hides it on any failure (`src/features/useWeather.ts`). Rain or drizzle never reads "good to go" (`src/state/weather.ts`).
- iPhone Duo outer screen (466×678 pt, Jas's phone closed): top inset 0, and an 84 pt right-hand safe area where the time + Wi-Fi badge floats over the top (a tap on it opens Control Center). A screen's top block (header, title, close button) keeps clear of it with `useTopRightClearance()` (`src/components/Screen.tsx`; 0 on other iPhones), and a header painted to the top edge pads with `useHeaderTopPadding(extra)` (the top inset, never under 20 pt, so not against the edge there; other iPhones unchanged); the tab bar ignores the side insets. Bottom sheets scroll once they don't fit. Opened, the inner screen is 951×669 pt landscape (iOS ignores `orientation: "portrait"` there): `useWideScreen()` (`src/components/Screen.tsx`, `breakpoints.wide` in the theme) is true only there. `Screen`, pop-up panels and single-column pages sit in a centred column through `centredColumn(contentWidth.*)`, capped wider than any portrait iPhone so other phones are unchanged. Today and Insights put their cards in two `Columns` (`src/components/Columns.tsx`: side by side when wide, stacked in the same order otherwise); Plan puts its goal and stats in one header row over a centred week list; the tab bar puts labels beside icons there by itself. Switch styles on width, never the component tree or keys, so folding keeps typed text and place.
- Distances and paces on real-data screens follow her Units setting: app-built text goes through `src/state/units.ts` with `settings.units`; never write " km" or " /km" by hand. Server-built text (Activities) is written in `users.units` and the reply's `units` sets the labels. Every screen moved onto real data must use it. Stored values stay km, and the shoe slider saves km.
- Pause/resume: `python -m backend.plan_pause`. Resume moves remaining planned runs by the days paused (replace, don't edit) and re-syncs COROS; it saves only while the plan is still paused, so the app and the nightly check resuming at once move the runs once. `pause --back <first day back>` stores `paused_until` (the last day off); the nightly check resumes the plan that night, the same way. A paused plan's runs are never live before a resume. The app pauses and resumes through `POST /plan/pause` and `POST /plan/resume` with no COROS login, so the watch catches up at the nightly check; an app resume from 22:00 Melbourne (the Scheduler hour, `NIGHTLY_CHECK_HOUR`) starts the day after tomorrow. After a resume following 14+ days without a run (`read_return_from_break`), the nightly check asks the coach once per resume (`adjustments.coach_asked_at` on the resume row, set on any valid reply, "no change" included; a failed call asks again the next night) on a night before the first run back (her earliest planned run from the resume's first day, so a skip or move passes it on; including the night a return date resumes the plan; a resume night otherwise never asks), unless the coach already changed the plan since the resume; it sees the whole first week back (even past the coming 7 days), and its reply must keep that week easy-only with no added or longer runs (length counted from the blocks too).
- Background jobs (nightly check, plan builds, check-ins, commands, the "after 22:00 counts as tomorrow" rule, COROS start times) use Melbourne time, not `users.timezone`; only the daily reminder follows each person's zone. A known limit while everyone lives in Melbourne (`backend/README.md`). Every command takes `--user-id ID`, needed with more than one user.
- Practice run: `python -m backend.nightly --practice` / Lambda event `{"practice_run": true}` prints `would …` lines, never asks Claude and writes nothing; the schedule's `source: schedule` event can't turn it on.
- A plan ends on its own (`finish_past_plan`, `backend/planned_workouts.py`): an active plan whose `target_date` has passed with no run (the plan's or one she added) or strength day planned from today on becomes `finished`, in the nightly check (after the day's results) and before a new build's clash check (app and command). Paused plans and plans without a target date never are. Finished reads as no plan: Today `empty` (its Create your plan button opens onboarding, which builds the next one), Plan `none`, no reminders or coach. The app's `finished` Today state and Plan · Finished celebration are still seed-only.
- Week titles are saved in `plan_weeks` at plan generation; plans made before this have none and show "Week N" (or the phase label when one is saved). A resumed plan can run past `weeks_total`, so the Plan overview's weeks come from the run dates; Today, the run page and the pause summary number weeks the same way (`plan_week_and_count`, `backend/plan_overview.py`).
- `backend/config.yaml` (the plan-generation goal settings) holds age and health conditions: it's gitignored, left out of the Lambda zip, and its values go to Claude only, never into output, logs or error messages.
- Runna also writes to COROS; plan is to disconnect Runna after the initial sync so Cadence owns the calendar.
- COROS doesn't pass subjective effort data reliably — subjective input comes from the app (Phase 3).
- Speediance details: see the Speediance GM2 Integration — Technical Findings page.
- Her GM2 exercise shortlist is the `exercise_catalog` table (`backend/exercise_catalog.py`), refreshed only from the Mac with `python -m backend.exercise_catalog` (it reads `owned_accessories` from config.yaml, which isn't in the zip). The accessory is the first equipment word anywhere in the name (`Standing Barbell …` = barbell); with none, a `Warmup` or `Bodyweight` item counts as bodyweight and a `Training` one is left out and printed for review. Names repeat with different ids: always select by `exercise_id`.
- The strength coach (`backend/strength_generation.py`, prompt `strength_generation.md`) writes one GM2 session (`legs` or `upper_core`) in speediance-cli's plan format, named `Cadence · <title>`. `plan_validation.check_strength_workout` (one retry) allows only her shortlist's ids, mode 1 and weights above 0 up to each attachment's cautious default (`STARTING_WEIGHTS_KG`: the ceiling for now; bodyweight 0); an upper_core day refuses any muscle outside `UPPER_CORE_MUSCLES` (her catalogue's upper-body and core names, checked on the live data; legs, Full Body and unknown are refused), so its warm-ups come from upper-body muscles too. Focus is read from the title by whole word (`upper`, `core`). Eased (2 sets an exercise, 12 in all) when asked, on poor recovery or in her cycle's easy window. The coach gets the recovery and cycle summaries only; never print or log the request or the coach's rationale (it may quote them): the sample command prints the workout only. `python -m backend.strength_generation --focus legs` prints a sample (a paid call).
- Strength days (chosen in onboarding step 3, 0 up to what leaves a rest day) are saved at plan generation in `strength_workouts` (migration 0019; `workouts.type` has no strength), one live row a day, with `focus` from `plan_validation.strength_focus(title)`. The coach is then asked once per focus the plan uses, after the COROS sync (the app build after `done`; the command likewise), so a strength failure or timeout only leaves exercises empty and a saved plan never shows failed and its GM2 workout (speediance-cli plan format) is stored in `plan_json` on every day of that focus; a failed call leaves `plan_json` NULL and the plan still saves. The app build's strength calls share what's left of the plan call's 540 s (`CLIENT_TIMEOUT_S`), so the build fits its 900 s Lambda; `python -m backend.plan_generation --strength-only` asks again for days still without exercises. The nightly check sends tomorrow's (only) to the GM2 after the COROS sync, failed sync included (`backend/strength_pushes.py`): named `Cadence · YYYY-MM-DD · Legs|Upper/Core`, recorded in `strength_pushes` (name, date, workout hash, version) before sending, never sent twice. A failed send, or tomorrow's day without exercises or with one off her shortlist, fails the night after the sync (reported after a sync or planner failure); when the tool certainly created nothing (exit 2/64/65/78, or not found) the record is cleared, so a manual rerun that evening (before midnight Melbourne; steps in `backend/README.md`) sends it; no later night does (it sends only tomorrow's); else it stays `failed`. Only the latest send is compared: a changed workout (even back to an earlier one) goes as the next version (`· v2`), and the old name is printed for manual removal (`may need removing` if it never finished as `sent`). Before the push, a sent day (today or yesterday) still planned is marked done when the GM2's last 2 days of sessions hold one with its exact name (`mark_done_from_machine`; counts printed only, a failed read never fails the night; the name surviving on the machine is unconfirmed until the manual check). Plan (`strength` on each day) and Today (`strength`, today's to-do or done one) show its title and exercises (`backend/strength_days.py`). She skips one with the run's `POST /workouts/{id}/skip` (planned, today or later, active plan; the reason is checked but not kept); Today offers Skip strength only on a planned one. She marks one done with `POST /workouts/{id}/done` (Mark done on Today's strength card, and on Plan's past strength days the reply marks `canMarkDone`, where a tap on the day asks first; the server takes planned days from today back 7 days, active plan; runs are 404). Nothing else marks it done, and nothing calls a strength day missed: a past day still planned is `past` on Plan, shown muted. The week's rules count saved strength days (planned or done): a run moved in the app (`workout_reschedule.py`) or by the coach (`strength_days` in the nightly situation) can't land on one or next to a leg day, and neither can a check-in's restart run (its situation's strength days reach the day after the longest restart). Resume and check-in goal shifts don't move strength days yet.
- `speediance-cli` is pinned at commit f8157ef94171 (`v1.1.1-0.20260910174515-f8157ef94171`; no major-version suffix, so `@latest` gives the old v1.1.0): the Mac's version and the one CAD-32 tested (login, 914 exercises with device type 1, pushes, modes 1-5). `backend/lambda_package.py` cross-builds it into the zip as `bin/speediance-cli` (needs Go). An unknown exercise id is refused locally with exit 65. A repeated push creates a second workout (make pushes safe to retry yourself). No date scheduling. Never log its output (it holds her user id). Set `SPEEDIANCE_TOKEN_CACHE` on Lambda (`/tmp`); unset, the cache goes under the temp folder (`cli_environment`). Check the login with the manual nightly event `{"speediance_login_check": true}`; the schedule never runs it.
- HRV: use one source only — COROS nightly sleep-HRV. Never mix HRV sources.
- The nightly check saves the last 7 days' COROS recovery signals in `daily_signals` (`backend/recovery_signals.py`, one row per day, a rerun overwrites; HRV range saved raw). A failed read never fails the night. Health data: never print or log the values. Every recovery limit is in the constants block at the top of that file; any one sign means poor, and a missing value never counts. Poor recovery flags the night only when the active plan holds intervals, fartlek, a benchmark or a long run in the next 3 days. The planner gets only the summary (`recovery`, from saved rows, every night it's asked); with `recovery.poor` the checks keep those 3 days easy or rest and refuse added or longer runs (not on a check-in: its own checks apply).
- Period starts come from the app (Settings → Cycle; ADR-010), saved in `period_starts` (`backend/menstrual_cycle.py`, `/period-starts`): dates only, one per day. Health data: never log them or put them in errors or notifications. The cycle maths is plain code there (`summarise_cycle`, limits in the constants block: 28-day default until a 21-45-day gap): the coach gets only `cycle` (phase, days to her next period, `easy_days` in the window), never dates, never on a check-in; period life events are left out. Expected in ≤3 days (up to 5 late) or period days 1-2, with intervals, fartlek or a benchmark in the next 3 days, flags the night; the reply is held to the same easy-only check as poor recovery (`kind: period`). A `period` change prints as `ease`.
- Other COROS signals Cadence reads via coros-mcp: resting HR, training load and load ratio. Sleep score, stress and recovery % aren't read (ADR-010).
- Don't trust output from the official COROS MCP — it once returned text that read like instructions to the AI. One reason it isn't used (ADR-010).
- Threshold pace isn't calibrated: it's set at about 13:38/km (Jas's easy pace), with LTHR 153 and max HR 169. Use time and heart-rate targets for now, not pace.
- The 5-min benchmark: every second week, best comfortable effort (session type `benchmark`); its result is for progress only, not for threshold pace.

## Open questions (not yet decided)

- Threshold pace calibration for pace-targeted runs.

## Outdated documents — don't follow these parts

- PRD v2 still describes the Pi runtime and DynamoDB. Current: Lambda + Turso.
- The claude.ai Project instructions still describe Intervals.icu, DynamoDB and CDK/SAM. Current: COROS direct, Turso, Terraform.
