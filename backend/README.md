# backend

The Python nightly job. It runs on AWS Lambda, but all the logic lives in
`run_nightly()` (`nightly.py`), which runs on a Mac with no AWS involved.
`handler.py` is the only file that knows about Lambda: at 22:00
`nightly_starter_handler` starts one `cadence-nightly` invocation per person with an active or
paused plan or a stored COROS login (event `{"source": "schedule", "user_id": …}`), so one
person's failure (e.g. a changed COROS password) never stops another's night.
`handler(event, context)` clears the secret cache (so a warm Lambda re-reads the secret each
night), runs `nightly.main(["--user-id", …])` (without `user_id`: the only user), and turns a
failed run into a failed invocation with the fixed message `nightly run failed`. Logs name a
person only by the first 8 characters of their id. On the Mac, `python -m backend.nightly
--user-id ID` picks the person (default: the only user). Deploy and invoke it: `infra/main/README.md`.
GitHub builds the package and releases it on every merge to `main` that touches
`backend/` (see `infra/main/README.md`).

`reminder_handler` (every 15 minutes) checks every person's daily reminder at their own
time (`users.timezone`), on each of their phones (`push_tokens`): one failed push is logged by short id and
fails the tick, after the others are sent.

**Cost:** Claude cost roughly scales with the number of people: each person's Sunday night
is one or two Opus calls (other nights call none), and each plan build or check-in is its own call.

**Known limit: Melbourne time.** Background jobs (the 22:00 nightly check, plan builds,
check-ins, the commands, the "after 22:00 counts as tomorrow" rule and COROS start times) use
Melbourne time, not each person's `users.timezone`. Fine while everyone lives in Melbourne;
only the daily reminder follows each person's time zone.

## Setup

Use the root `.venv`: `CLAUDE.md` says how to create it.

`backend/requirements.txt` holds the backend's dependencies only. The root
`requirements.txt` is for the build-graph tooling; don't mix them.

## Run

From the repo root, with the venv's interpreter:

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.nightly --user-id <user id>
```

It needs the person's COROS login stored (see Stored COROS and Speediance logins), and
`--user-id ID` when there's more than one user; otherwise it exits 1 with a fixed message. See "Nightly check" below.
It's a real night: it saves today's results (a run not yet done counts as missed) and can call the coach, so
run it only after 22:00 Melbourne; at any other time add `--practice` (see Practice run).

## Lambda package

From the repo root (needs network, pip and Go: `brew install go`):

```sh
.venv/bin/python -m backend.lambda_package
```

It writes `backend/build/cadence-lambda.zip` (gitignored), the file Terraform
deploys. GitHub builds this zip itself, in a job with no AWS login, and releases
it on merge (see `infra/main/README.md`). Inside: `backend/` (`.py` source, `prompts/`, `migrations/*.sql`,
`*.yaml` except `config.yaml`) plus the deps at the top level. Never `.env`, `.venv`, `.data`, token
caches, `__pycache__` or `config.yaml` (it holds health data; the Lambda doesn't read it).

- Deps are installed as linux/arm64 (`manylinux2014_aarch64`) CPython 3.12
  wheels, not the Mac's. coros-mcp is built from its pin in `requirements.txt`
  and installed without its deps; the ones it needs are pinned in
  `lambda-requirements.txt`. If Lambda reports an ImportError, add the module there.
- boto3 isn't bundled: the Lambda runtime ships it.
- `bin/speediance-cli` (0755) is the Speediance tool, cross-built for linux/arm64
  by `go install` at the pinned `SPEEDIANCE_CLI_VERSION`
  (`v1.1.1-0.20260910174515-f8157ef94171`, commit f8157ef94171). Keep it the same
  as the Mac's (see "Speediance tool"). Without Go the build stops with
  `Go isn't installed (brew install go)`. CI's `setup-go` `1.24` takes the newest
  1.24 patch, so a Go patch release changes the binary and the zip's hash, which
  redeploys the Lambdas with no code change. Harmless; pin `go-version` to an
  exact 1.24.x if that becomes noisy, and bump it with the pinned version.
- The build fails if the zip is over 50 MB (direct upload) or over 250 MB
  unzipped. Then upload via S3 or move deps into a Lambda layer.
- Rebuilding unchanged code gives the same zip, so Terraform doesn't redeploy.
  Identical output requires pip to resolve the same dependency versions; only
  direct deps are pinned, so a new transitive release changes the hash.
- Smoke-check the imports before deploying, so a module missing from
  `lambda-requirements.txt` shows up here, not on the first Lambda run. Compiled
  deps only load on Linux arm64, so run it in Lambda's image; on the Mac it still
  proves the pure-Python modules:

  ```sh
  rm -rf /tmp/cadence-smoke && unzip -q backend/build/cadence-lambda.zip -d /tmp/cadence-smoke
  docker run --rm -v /tmp/cadence-smoke:/var/task -w /var/task \
    -e PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring \
    public.ecr.aws/sam/build-python3.12:latest-arm64 \
    python -c "import backend.coros_client, coros_mcp.coros_api"
  ```
- If pip can't find an arm64 wheel, build inside Lambda's image instead:
  `docker run --rm -v "$PWD":/src -w /src public.ecr.aws/sam/build-python3.12:latest-arm64 python -m backend.lambda_package`.

## Speediance tool

Strength workouts reach the Gym Monster 2 through `speediance-cli` (Go), run by
`backend/speediance_client.py`. Install the pinned version on the Mac:

```sh
go install github.com/stozo04/speediance-cli/cmd/speediance-cli@v1.1.1-0.20260910174515-f8157ef94171
```

Not `@latest`: the module path has no major-version suffix, so that gives the old v1.1.0.
`speediance_client` passes it only her stored Speediance login, `PATH`/`HOME`/`TMPDIR` and
`SPEEDIANCE_TOKEN_CACHE` (on Lambda `/tmp/speediance/token.json`, set by Terraform; unset, a default
under the temp dir), always moved into a folder per Speediance email so two accounts sharing the GM2
never share a token. Device type `1` is the GM2's catalogue.
Never log its output: it holds her user id. Check the login on AWS with the manual
`{"speediance_login_check": true, "user_id": "<user id>"}` event (see `infra/main/README.md`).

`get_library(creds)` (the exercise catalogue), `push_plan(creds, plan, dry_run=False)` and
`get_workouts(creds, days)` run the tool with `--json` in a fresh temp folder (`/tmp` on
Lambda), removed afterwards, so `library`'s forced `library.json` and the plan file never land
in the repo. Plan weights are in kg (the tool converts to lb). Exit 2 raises
`SpeedianceAuthError`, any other failure `SpeedianceCliError`: fixed text and `exit_code` only,
never the tool's output, so on a failure run the tool by hand on the Mac to see why. The tool logs
in only when its cached token (`SPEEDIANCE_TOKEN_CACHE`) is missing or expired, so a wrong
stored password raises `SpeedianceAuthError` only from then on, not straight away. A push is
never retried (a repeat creates a second workout); a timeout or non-zero exit after the tool
started may still have created the workout, so check the Speediance app before pushing again.

### Nightly push to the GM2 (`strength_pushes.py`)

After the calendar sync (even a failed one, or none when reading COROS, asking the coach or saving its change
failed), the nightly check sends **tomorrow's** planned strength
day (active plan) to the GM2 as `Cadence · YYYY-MM-DD · Legs` (or `· Full-Body`, `· Upper-Core`), once. Each send is
recorded in `strength_pushes` (name, date, sha256 of the workout, version, `sending`/`sent`/`failed`)
before the tool runs, and in `strength_push_history` (the same, without the error, in the same batch). Removing a plan
she never trained on deletes its `strength_pushes` rows but never the history, and "already sent" and the next
version are read from the history, so a new plan's day on that date is never sent again as a second v1. A rerun prints `strength: already sent …`; a day without exercises or with an id
off her shortlist sends nothing and fails the night after the sync like a failed send
(`run_nightly: strength push failed (no exercises for tomorrow)` or `(an exercise isn't on the shortlist)`; see
"Strength day without exercises" below). Only the latest send counts: if the coach's workout for that day changed
after it was sent (even back to an earlier one), the new one goes as the next version (`… · v2`, `… · v3`)
and that night's removal step (below) takes the old one off the machine. A failed send fails the night
after the sync (`run_nightly: strength push failed (exit N)`, so the failure email says why). When the tool certainly
created nothing (refused login 2, usage 64, bad plan 65, config 78, or the tool not found, 127) its record
is deleted, so a rerun that evening sends it (see below); no later night does: each night sends only
tomorrow's. Any other failure (exit 1, a timeout, an unreadable reply) may
have created the workout, so it stays `failed` and is never sent again automatically: a later night prints
`strength: not sent again: earlier push failed` (or `sending`, if a night stopped mid-send). To recover,
check the Speediance app first: if the workout is there, leave it.
Only if it isn't, delete that person's unfinished record for that day, in both tables, in the Turso shell (`turso db shell cadence`;
`<user id>` as in step 1 below, `<date>` the workout's date; an earlier `sent` version is kept):
`DELETE FROM strength_pushes WHERE user_id = '<user id>' AND scheduled_date = '<date>' AND status IN ('failed', 'sending');`
`DELETE FROM strength_push_history WHERE user_id = '<user id>' AND scheduled_date = '<date>' AND status IN ('failed', 'sending');`
then rerun the nightly check after 22:00 and before midnight Melbourne, as below. A practice run passes it through the tool's dry run and prints
`would send …`.

#### Removing workouts that no longer belong

Last in the night, after the strength send (even a failed or crashed one), `backend/gym_workout_removals.py` deletes
sent GM2 workouts that no longer belong: for a date from 13 days ago to tomorrow, a send (`sent` or `failed`, never
`sending`) with a newer `sent` version for that date, or one whose date has no strength day still planned or done
(skipped, moved by the week shift, or replaced). Kept: a day still planned after its date, a date whose day was
replaced by another (until a newer version goes), and any workout whose session she did (its day is done or has
saved sets, or the machine has a session with its name; we don't yet know whether deleting a done workout also
removes its session record). When her sessions can't be read for certain, nothing is deleted that night. Older
leftovers, and those from before this step, are removed by hand.

Only a workout whose exact name is in that person's `strength_push_history` is deleted, one id per request
(`DELETE app/customTrainingTemplate?ids=…`), then her workout list is read again (up to 3 times, 3 s apart) to
confirm; then `strength_push_history.removed_at` is set and the night prints `strength: removed <name> from the Gym
Monster`. A name not in her list is recorded as gone, quietly. Anything that fails prints
`strength: <name> needs removing in the Speediance app` (`may need` for a failed send), is tried again the next night
and never fails it (`strength: gym workout removal failed (<Type>)` for an unexpected error). With nothing to remove it
never contacts Speediance; a practice run prints `would remove <name>` and contacts nothing. The step has about 60 s.

Speediance can end the saved sign-in (code 90 `offline`, e.g. after the account was opened elsewhere; 91 expired).
The tool signs in again only on 91 and, on 90, its session list comes back empty with a warning. So every read of her
sessions (mark done from the machine, the results save, this step) goes through `speediance_api.read_machine_sessions`:
on an empty list it reads her workout list once and, only if that says signed out (90, 91 or HTTP 401), drops the
token cache and runs the tool once more, which signs in. The removal step does the same when its first request is
signed out. No extra sign-in otherwise, as each may sign her phone app out.

#### Failed strength send: rerun that evening

The failure email says whether a rerun can still send it: only for exit `2` or `78` (reconnect first) or a day
without exercises (fill them first), on the failed night "rerun after 22:00 and before midnight Melbourne time
tonight", once that day has passed "too late". Exit `64`/`65`/`127` and an exercise off her shortlist say a code
fix is needed instead.

1. Read the logs: `aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 3h`. Look
   for `run_nightly: strength push failed (exit N)`, then the `nightly run [xxxxxxxx]: failed` line in the same
   log stream (each person's night is its own invocation): `xxxxxxxx` is the first 8 characters of whose night
   failed. `<user id>` below is the `users.id` starting with it
   (`SELECT id FROM users WHERE id LIKE 'xxxxxxxx%'`).
2. What the exit code means:
   - `2`: login refused. That person reconnects Speediance in the app (Settings → Connected accounts → Speediance):
     it signs in live and saves only a login that works and no one else uses. Then check the stored login:
     `AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly --cli-binary-format raw-in-base64-out --payload '{"speediance_login_check": true, "user_id": "<user id>"}' /tmp/out.json && cat /tmp/out.json`, then rerun (step 3).
     Only if the app can't be used, see the last resort under Stored COROS and Speediance logins.
   - `78`: config error, e.g. no stored Speediance login (Cadence then passes the tool an empty login; the
     login check below then fails with `no Speediance login stored`).
     Connect it in the app as for `2`, run the login check above, then rerun.
   - `64`/`65`/`127`: a usage error, a refused workout or a missing tool. A rerun fails the same way: it
     needs a code fix and a release. Do the day's workout from Today.
   - Any other code: follow the `failed` advice above (check the Speediance app first).
3. **Only after 22:00 and before midnight Melbourne** (the failed night ran at 22:00), rerun the real night:
   `AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly --cli-binary-format raw-in-base64-out --payload '{"user_id": "<user id>"}' /tmp/out.json && cat /tmp/out.json`
   (`<user id>` from step 1). Expect `{"status": "ok"}`. The night can take up to 15
   minutes: `--cli-read-timeout 0` waits for it and `AWS_MAX_ATTEMPTS=1` stops the CLI retrying, which
   would start a second night. No CLI to hand (phone)? Use the AWS console: Lambda (Sydney) →
   `cadence-nightly` → Test → event JSON `{"user_id": "<user id>"}` → Test.
4. Confirm with `aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 10m`: the log shows
   `sent Cadence · <tomorrow> · <focus>`, and the workout is in the Speediance app.

#### Strength day without exercises

`run_nightly: strength push failed (no exercises for tomorrow)` means the plan build's strength call failed or ran
out of time (or, for days she added in the app, the exercises job did). From the Mac (with the Turso keys and
`CLAUDE_API_KEY`), fill every planned strength day still without exercises, and rewrite upcoming unsent days written
for another session length than the plan's (a focus the plan already has a workout for at its length is copied; one
paid call per other focus; other days are left alone):

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --strength-only --user-id <user id>
```

It exits 1 if a focus still fails (`EmptyShortlistError`: run `python -m backend.exercise_catalog --user-id <user id>` first). Then
rerun that evening's night as above (step 3) to send tomorrow's. `(an exercise isn't on the shortlist)` means the
shortlist changed after the plan was built: a code fix, not a rerun; do the day's workout from Today.

A rerun is safe: rerunning the same day writes the same values, the sync prints `nothing to change`, a
sent day prints `strength: already sent …`, and the planner isn't asked again once it changed the plan that
night (a night it changed nothing asks again). Midnight
matters because after it the check takes the next Melbourne day and sends the day after instead.

Before the push, when a workout was sent for today or yesterday and that strength day is still planned, the
night reads the GM2's last 2 days of sessions (`mark_done_from_machine`) and marks the day `done` only when a
session's title equals the sent name exactly (the tool's session date is ignored: it's UTC on Lambda). It
prints a count only (`strength: 1 marked done from the machine`, never titles); a failed read prints its type
and never fails the night. Nights with nothing sent skip the Speediance login.

Then, still before the push (so the next session can use them), the night saves what she lifted
(`strength_results.py`): for each day sent in the last 7 days that is planned or done (Mark done included) and
has no results yet, it finds the GM2 session with the exact sent name (newest version first) and reads its detail
from Speediance's own API (`app/trainingInfo/cttTrainingInfoDetail/{training_id}`, with the session the tool left
in its token cache, `speediance_api.py`). Saved in one batch: a `strength_sets` row per set (exercise id and name,
target reps, reps done, the weight most reps were done at, the lighter on a tie, and the set's volume) plus the
session's length (`workouts.actual_duration_seconds`) and total volume (`workouts.strength_volume_raw`). Reps done
is NULL on an exercise sent at weight 0 with none counted (bodyweight warm-ups); a weighted set with none is 0.
The same reads also give, saved in the same batch: the session's calories (`workouts.strength_calories`, from the
session list row, kcal assumed), each set's top heart rate (`strength_sets.max_heart_rate`) and each weighted
exercise's three form scores (`force_control_score`, `bilateral_balance_score`, `amplitude_stable_score`: control,
left and right balance, steadiness; scale unconfirmed, so the app shows plain numbers), the same on every set of the
exercise. Balance is missing on rope exercises and all three on bodyweight ones; 0 or missing is stored NULL (not
recorded) and the app hides it. `workouts.strength_extras_saved_at` marks a session whose extras were read, even
when none were recorded (migration 0048). Nothing of these goes to the coach.
Rope speed, power and per-rep lists are left out. Weights are stored as Speediance sends them and converted on read
(`SPEEDIANCE_WEIGHT_TO_KG`, 1.0: they read back in kg, confirmed on her 31 Dec 2026 session, which settles the
"unconfirmed" in migrations 0042 and 0045); on two-handle exercises the weight is per hand (confirmed there too),
while volume may count both (unconfirmed). Saving never marks a day done. A failed read prints
`strength: results read failed …` (counts and error types only) and the next night tries again; the whole step
gets 45 s (`RESULTS_BUDGET_S`, in the night's worst case in `coach_calls.py`) and stops at the first read Speediance
doesn't answer, leaving the rest for a later night (`strength: results left for a later night: N`); a day with
results is never read again, so a rerun adds nothing. `GET /workouts/{id}` returns them as `results`, and the
strength page shows "What you lifted" (calories in the header line, and under each exercise its highest set heart
rate and its scores). Never print or log the weights, heart rates, scores, calories, session ids, names or the reply.

- `python -m backend.strength_results --backfill [--dry-run] --user-id <id>`: the same save for every sent day up
  to 180 days back (once, to start the history). It also fills in the calories, heart rates and scores, once, of
  sessions saved before they were kept (`strength: details filled for N session(s)`): only those columns change,
  and a session whose `strength_extras_saved_at` is set is never read again.
- `python -m backend.strength_results --check --date YYYY-MM-DD --user-id <id>`: read-only; prints that day's
  session's field names, exercise and set counts, short or empty sets, and how the read weights compare with the
  kg Cadence sent (`≈ same`, `≈ ×2.2 (pounds)`, …), never the values.

#### Strength achievements (`strength_achievements.py`)

Right after the results, the night looks for achievements and saves each once in `strength_achievements`
(migration 0045; one row per `achievement_key`, so a rerun adds nothing). Plain code, no Claude; the rules'
numbers are in the constants block at the top of the file:

- **best**: a session's best set (`strength_results.best_set`: the heaviest with reps done, then the most reps at
  it) beats every session she had already done on that exercise (saved before that night, whatever its date,
  or that night and earlier), at a weight above 0. A first time is never a best.
- **gain**: a session's best weight 50% (then 100%) over her first week's on that exercise, once that first week is
  14 days older than the session.
- **sessions**: her done strength days (hand-marked too) reach 1, 5, 10, 25, 50 or 100.
- **streak**: every strength day done in each of the last 4 weeks (then 8, 12, …) that had one, up to the last
  week fully past; a week with none neither continues nor breaks it, and a skip the night shifted and she then did
  counts as done.

Best and gain come only from sessions saved that night, so the backfill never earns one. Rows are ranked rarest
first (`rank`) and weights stay raw (converted only when worded). Every row is saved `quiet`: nothing is sent or
shown yet (CAD-187 sends them). It prints a count only (`strength: achievements saved N`); a failure prints
`strength: achievements check failed (<type>)` and never fails the night. Plan removal keeps them (no foreign key
on `workout_id`).

#### Next strength weights (`strength_progression.py`)

Just before tomorrow's GM2 send (after any earlier failure too), upcoming planned strength days of the active plan
with no `strength_push_history` row for their date get each weighted exercise's next sets from her last saved
session of the same exercise id. Plain code, no Claude; the numbers are in the constants block at the top:

| Last time | Next time |
| -- | -- |
| Finished above the planned weight (any size, up to the cap) | Start there, no step, reps missed or not (`raised`) |
| Finished below it | Start there (`lowered`) |
| Every rep hit at the planned weight | One step harder (`step_weight`; tone: `step_reps`) |
| Missed reps | Same weight and reps (`held_missed`) |
| Missed reps this time and the session before, neither held | One step down (`down`) |
| Never done it | Unchanged (`first_time`) |

- **Step** (`STEP_KG`): 0.5 kg on handles and the rope, 1 kg on the barbell. `running` steps the weight; `tone` adds
  one rep a set up to 15 (`TONE_TOP_REPS`), then steps the weight with reps back to 10. Tone reps carry on from last
  time's planned reps only when that workout was written for the same goal and length; after a goal or length change
  the new workout's reps stand and the weight doesn't step up (`new_reps`). A tone rep rise that makes the session
  longer than her length (`estimate_strength_seconds`) becomes a weight step with reps unchanged, the last exercise
  first, until it fits.
- **Hit**: every counted set reached its target and no fewer sets were done than planned. A 0-rep set is a miss;
  reps not counted (NULL) never are. The weight she finished on is her last set with reps done (a skipped set can be
  saved at weight 0). Within half a step of the planned weight it counts as the planned weight (the machine's unit
  rounding); further off it's her own change, kept exactly as read (never put onto Cadence's step grid).
- **Held**: a day on or before the last day of any of tonight's recovery, cycle or pain windows
  (`plan_easing.ease_windows`) gets no step up (`held_easy`). It's saved as `held` in `workouts.strength_progress_json`
  (migration 0046), and a miss on a held day never counts towards two in a row. A missing or unreadable value, as on
  days from before this, counts as not held. `held` is saved even on a day with no exercise done before, so an eased
  first session's miss never counts.
- **Break**: judged once per focus, from her last saved session (any exercise) to that focus's earliest upcoming
  unsent day: 14 days or more (`BREAK_DAYS`) starts every day of that focus a step lower (`after_break`).
- **Limits**: at least one step, at most what she has lifted (with reps done) plus
  one step, and never above `SAFETY_MAX_KG` (barbell 40, two handles 25, one handle 15, rope 25 kg). The cap is the
  only sanity limit: a reading above it changes nothing (`unreadable`). The coach gets the same limit per exercise
  (`exercise_ceilings_kg`) and `check_strength_workout` holds it to it, so a rewrite never drops back to
  `STARTING_WEIGHTS_KG`, which stays the limit only for exercises she hasn't done.
- Sets, rest, mode and order never change; bodyweight exercises stay at 0. With no saved results nothing changes. A
  rerun changes nothing. It also runs after `write_strength_workouts` stores the coach's workouts and after the app's
  strength change copies one (`strength_schedule`), so neither brings the light weights back.
- It prints counts only (`strength: next weights set on N day(s)`; practice: `would set …`). A real night's failure
  prints `run_nightly: strength next weights failed (<type>)` and never fails the night: tomorrow's workout goes with
  its old weights.
- **Why, in the app**: until a day has results, the strength page shows one line under each exercise from its saved
  reason (`progress_lines`, `progress` on the strength day's reply, left out with none), in kg: e.g. `Up to 5.5 kg:
  you hit every rep last time.`, `Same again: a few reps short last time.`; a held day says only `Same weight: an
  easier few days.` (never why it's easier). `first_time`, `unreadable` and `new_reps` say nothing, and so does
  `at_limit`: a step up or down that the cap or the one-step floor left at the weight she finished on (reps unchanged
  too). Storing another workout on a day clears its saved reason.
- **Unit**: weights are kg per hand (`SPEEDIANCE_WEIGHT_TO_KG`), confirmed on her 31 Dec 2026 session. One look at the
  machine is left, for the weight it starts at (`docs/pending-manual-checks.md`).

A local `python -m backend.nightly --user-id <user id>` now runs the tool too, so her Speediance login must be stored on any
night with a strength day tomorrow; without it the night fails after the sync.

### Exercise catalogue (`exercise_catalog.py`)

The coach picks strength exercises from her shortlist in the `exercise_catalog` table: the
catalogue cut to the accessories in `owned_accessories` (`config.yaml`; bodyweight is always
allowed) and the `Training`, `Bodyweight` and `Warmup` tabs. The catalogue has no equipment
field, so the accessory comes from the first equipment word anywhere in the name
(`NAME_WORD_ACCESSORY`: `Standing Barbell Curl` is barbell; `Bench` isn't named, so owning one
changes nothing yet). With no equipment word, a `Warmup` or `Bodyweight` item counts as bodyweight
and a `Training` one is left out. Zero-width spaces are stripped from names. Names repeat with different ids: always select by `exercise_id`.
`format_catalog_for_prompt` gives the list as prompt text.

Refresh it on the Mac (config.yaml isn't in the Lambda zip) when the catalogue or her
accessories change, not nightly:

```sh
.venv/bin/python -m backend.exercise_catalog --user-id <user id> --dry-run   # counts only, saves nothing
.venv/bin/python -m backend.exercise_catalog --user-id <user id>             # replaces her saved list
```

It prints counts per accessory and tab, then what it left out: other tabs, bad ids and
`Training` items with no equipment word. Review those: add a word to `NAME_WORD_ACCESSORY` or a misleading id to
`EXCLUDED_IDS`, then refresh. A read that keeps nothing is refused and the old list stays.

### Strength coach (`strength_generation.py`)

The coach writes one GM2 session from her saved shortlist: `legs`, `full_body` (legs, a pull, a push
and core), or `upper_core` (no leg or full-body exercises). It sees the shortlist text, each attachment's starting weight
(`STARTING_WEIGHTS_KG`, cautious defaults; the ceiling for an exercise she hasn't done), each done exercise's
ceiling (`exercise_ceilings_kg`: what she lifted plus one step, "Next strength weights" above) and
her recovery and cycle summaries. `plan_validation.check_strength_workout` checks the reply (ids,
weights, 3–10 exercises, 1–3 sets, 30–240 s rest, mode 1, the focus, the set and rep limits in
`docs/strength-research.md` (`strength_limits`, sent to the coach as `limits`), blocked exercise names, at most 2 sets
an exercise and 12 in all on an eased day, and the session length below) and sends a failing one
back once. The session must fit the plan's length (`plans.strength_session_minutes`: 20, 30 or 45,
picked in onboarding; older plans 30), estimated in plain code (`estimate_strength_seconds`: 45 s
set-up per exercise, plus 4 s a rep and each set's rest): at most the length, and at least
three-quarters of it on an `upper_core` day that isn't eased. Each strength day records the length its workout was written for
(`workouts.planned_duration_seconds` on the strength day), and a new day copies only a workout of the plan's length. Her
strength goal (`plans.strength_goal`: `running` or `tone`, migration 0036; older plans `running`) shapes the session:
its reps, rest and what goes first when time is short (prompt only). Both goals train the legs: a new plan is refused
when a week has room for a leg day and none (`_missing_leg_day_problems`). Each workout records
the goal it was written for (`workouts.strength_goal`, migration 0043; NULL counts as the plan's), and copies match it as
they match the length. `POST /plan/strength-goal` (`strength_schedule.change_strength_goal`, plain code) changes
the goal on a plan with strength days: never a day's count, date or length. With `addLegDays` (the same
goal again too) one planned, unsent upper/core day a plan week also becomes a light leg or full-body day (`leg_day_kinds`) where the leg-day rule
leaves room (`plan_leg_day_switches`: a day with no run the next day first, then the earliest; a week that has a leg
day, a skipped one included, is left alone; a week with one strength day gives that one up). It copies the plan's light
leg workout or has its exercises cleared for the fill (asking again retries a fill that never stored them). One save with the goal: a run or strength day changed meanwhile
fails it all (`plan_changed`). Upcoming unsent planned days (from the
earliest change day an hour from now) copy a workout of the new goal when the plan has one, else the fill job
(`plan_generation.fill_strength_days`) asks the coach once per kind (legs, full body, upper body and core), under a `strength_fill` place. A rewrite overwrites the upcoming days, so switching back
is free only while a sent, past or done day still holds a workout for that goal and length. The workout is named
`Cadence · <title>`. A new plan asks it once per kind its strength days use and stores the workout
on those days (the strength day's `workouts.steps_json`, see plan generation); the nightly check sends it to
the machine the night before (see "Nightly push to the GM2"). Print a sample to review (one paid Claude call, two on a retry):

```sh
.venv/bin/python -m backend.strength_generation --user-id <user id> --focus legs
.venv/bin/python -m backend.strength_generation --user-id <user id> --focus upper_core --speediance-dry-run
```

`--minutes 20|30|45` sets the session's length (default 30) and `--goal running|tone` her strength goal (default running). `--ease-off` forces an eased session. `--speediance-dry-run` passes it through
`speediance-cli push --dry-run` (creates nothing) and prints only whether the tool accepted it.

## Import gotcha

Always import modules as `backend.x` and run from the repo root. Never put
`backend/` itself on `sys.path`: `backend/secrets.py` would then shadow the
standard library's `secrets` module.

## Secrets

All credentials come from one function, `backend.secrets.get_secrets()`, which
returns a `dict[str, str]`:

- **In AWS:** when the env var `CADENCE_AWS_PARAMETER_KEYS` is set (comma-separated key names), it
  reads each key's SSM Parameter Store parameter, `CADENCE_AWS_PARAMETER_PREFIX` + key name, in one
  decrypted `GetParameters` call, once, and keeps them in memory. A listed key that isn't there stops the
  read with `secret key missing: <KEY>` (the name only). Call `clear_cache()` at the start of each run,
  because a warm Lambda keeps memory between runs.
- **On the Mac:** otherwise it reads `.env` in the repo root. Copy
  `.env.example`, then `chmod 600 .env`. `.env` is gitignored.

Each key is its own standard-tier SecureString `/cadence/prod/<KEY>` (default `aws/ssm` key), with the same
names as `.env`: `CLAUDE_API_KEY`, `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `CADENCE_INVITED_EMAILS`
(people exempt from the usage limits: comma-separated emails, any case; `,` means nobody, as Parameter
Store can't hold an empty value), `CADENCE_CREDS_KEY` (encrypts the stored logins, below) and
`EXPO_ACCESS_TOKEN` (sent with each reminder push; without it Expo refuses them with `UNAUTHORIZED` while
enhanced push security is on). `SPEEDIANCE_DEVICE_TYPE` (default `1`, the GM2's catalogue) is `.env`
only: no Lambda lists it. No COROS or Speediance login is kept here: sign-ins use the stored logins below.

`parameter_keys` in `infra/main/main.tf` lists which keys each Lambda reads (at most 10, one call). It
sets both env vars on each Lambda and allows `ssm:GetParameters` on those parameters only, so e.g. the
reminder can read Turso and Expo and nothing else. The release's migration step reads the two Turso
parameters. Terraform never creates or reads them (a value would land in state); set each one yourself:

```sh
# Change one key, the others untouched: type or paste the value at the prompt (not shown, not in history)
read -rs value && aws ssm put-parameter --region ap-southeast-2 --name /cadence/prod/CLAUDE_API_KEY --type SecureString --overwrite --value "$value" > /dev/null; unset value
```

A key a Lambda newly needs goes in its `parameter_keys` list in the same change, and its parameter is made
before the release.

**One-off copy from the old all-in-one `/cadence/prod` parameter** (from the Mac, with AWS credentials; prints key
names only, never values):

```sh
old=$(aws ssm get-parameter --region ap-southeast-2 --name /cadence/prod --with-decryption --query Parameter.Value --output text)
jq -r 'keys[]' <<<"$old"   # names only: check nothing a Lambda needs is left out
for key in TURSO_DATABASE_URL TURSO_AUTH_TOKEN CLAUDE_API_KEY CADENCE_CREDS_KEY CADENCE_INVITED_EMAILS EXPO_ACCESS_TOKEN; do
  value=$(jq -r --arg k "$key" '.[$k] // empty' <<<"$old")
  if [ -z "$value" ] && [ "$key" = CADENCE_INVITED_EMAILS ]; then value=","; fi
  if [ -z "$value" ]; then echo "$key: not in /cadence/prod"; continue; fi
  aws ssm put-parameter --region ap-southeast-2 --name "/cadence/prod/$key" --type SecureString --overwrite --value "$value" > /dev/null && echo "$key: copied"
done
unset old value
```

The old `/cadence/prod` parameter stays until the new layout has run a full night; a later change deletes it.

Never log or print the dict. Errors (`SecretsError`) carry no values. Command-line tools read the
secret inside `with cli_failures(...)`, which shows a missing key as `error: secret key missing: <KEY>` and any
other `SecretsError` as `error: could not read secret`. The Lambdas' logs name a missing key the same way.

### Stored COROS and Speediance logins

Sign-ins never use the secret's `COROS_*`/`SPEEDIANCE_*` login keys: each person's logins are stored
encrypted in `account_logins` (`backend/account_logins.py`), and `user_credentials(database, secrets,
user_id)` builds the creds dict every sign-in uses. With no stored login there's no fallback: the night
fails with `COROS credentials missing`.

1. Once: make the key and save it as `CADENCE_CREDS_KEY` in `.env` and in Parameter Store
   (`aws ssm put-parameter --region ap-southeast-2 --name /cadence/prod/CADENCE_CREDS_KEY --type SecureString --value ...`):
   `.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
   Losing it makes every stored login unreadable (connect them again).
2. Each person connects (or fixes) their logins in the app: Settings → Connected accounts, or onboarding
   step 5. The save signs in live and refuses a login that doesn't work or that another person uses.
   COROS is required; Speediance only for strength days (without it a plan is runs only, and the build and
   the strength-days change refuse strength days).
3. Keep `COROS_EMAIL`, `COROS_PASSWORD`, `COROS_REGION`, `SPEEDIANCE_EMAIL`, `SPEEDIANCE_PASSWORD` and
   `SPEEDIANCE_REGION` out of the secret and `.env`.

**Last resort (the app can't be used):** `copy-from-secret` stores every login `.env` holds (the AWS
parameters hold no COROS or Speediance logins) into one person's row, overwriting it, with no live sign-in and no
"account in use" check. So first make sure the source holds only that person's logins for the service you
mean to fix (remove any `COROS_*` keys when fixing Speediance, and the other way round), always pass
`--user-id`, and dry-run first (`would copy` lines only):

```sh
.venv/bin/python -m backend.account_logins copy-from-secret --user-id <user id> --dry-run
.venv/bin/python -m backend.account_logins copy-from-secret --user-id <user id>
```

It prints `coros: copied` / `speediance: copied` / `<service>: not in secret` only. Remove the login keys from
the source again afterwards.

## Database (`db.py`)

`backend.db.connect(get_secrets())` returns the database. It uses Turso whenever
`TURSO_DATABASE_URL` is set, otherwise the local SQLite file
`backend/.data/cadence.db` (gitignored). Both offer the same `execute` and `batch`,
so code written on the Mac runs unchanged on Lambda.

Turso is reached over HTTPS with the standard library (no libsql: it has no arm64
wheel). A `libsql://` URL is rewritten to `https://`; any other non-https URL is
refused. Errors never include the URL or token.

### Turso setup

```sh
turso db create cadence --location syd
turso db show cadence --url             # -> TURSO_DATABASE_URL
turso db tokens create cadence          # -> TURSO_AUTH_TOKEN
```

You can give the token an expiry with `--expiration 90d`; then create a new one
before it runs out and update `.env` and Parameter Store. Put both values in `.env` and
in `/cadence/prod/TURSO_DATABASE_URL` and `/cadence/prod/TURSO_AUTH_TOKEN` (see Secrets above).

### Migrations and the connection check

Schema changes are numbered SQL files in `backend/migrations/` (rules in its
README). **Releases apply them to Turso** before the new code goes live
(`.github/workflows/deploy.yml`, `python -m backend.db --require-turso`); a failed
migration stops the release and the old code keeps running. To apply them
locally, or check the connection, run from the repo root (with prod's Turso keys in the main checkout's `.env`:
only on `main` after `git pull --ff-only`, only once main's tests are green, when
`git fetch origin && test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"` passes (else stop: an unpushed
commit) and `git status --porcelain` prints nothing, as a branch's, unpushed or uncommitted migration would land in
prod):

```sh
.venv/bin/python -m backend.db
```

It prints `database: turso` or `database: local`, then the files it applied or
`up to date`, and exits 1 with a fixed message on error. Turso keys missing from
`.env` are taken from the environment; `--require-turso` exits 1 instead of
falling back to the local file.

With Turso keys in `.env` (the main checkout has them) this applies to **prod**:
run it there only on `main`. A branch's unmerged migration would land in prod,
and the release would then skip the reviewed version. Try a new migration in a
worktree (no `.env`, no `TURSO_*` in the shell), where it goes to the local file.

On Lambda: the package must include `backend/migrations/*.sql`, and the Turso URL
must be in the secret, or the local fallback fails on Lambda's read-only disk.

### Tables

`0001_create_core_tables.sql` creates: `users` → `plans` → `workouts` → `feedback`
(easy / just_right / hard); `plans` → `adjustments` (what changed and the WHY TODAY
`reason`); and `life_events` (sick, period, injury: kind and dates only). Every table
has `user_id`. Allowed values are CHECK constraints, and foreign keys are enforced on
both back ends.

- **Replace, don't edit:** a plan change never edits a workout. The old row becomes
  `replaced` and the new rows carry the `adjustment_id` that made them. Only one live
  (`planned` or `completed`) plan session per user, type and day (`one_live_workout_per_day`); ad-hoc runs
  (`plan_id` NULL) are exempt.
- Workouts keep `coros_name` and `coros_activity_id` so writes can be matched and rerun
  safely.
- Health readings (HRV, resting HR, training load) aren't stored: they're re-read from
  COROS each night.
- `plans.paused_on` (`0003_add_paused_on_to_plans.sql`): the first paused day, NULL when
  not paused. Set and cleared by `plan_pause.py`.
- `plans.paused_until`: the last paused day when a return date was given (`pause --back`),
  NULL when paused until resumed by hand. The plan stays paused until it's resumed; the
  nightly check resumes it on that day.
- `0004_add_plan_reasons.sql`: `workouts.why_today` and `workouts.session_type` (the
  planner's kind of run, finer than `type`), `plans.rationale`. Written by
  `plan_generation.py`; a resume copies them to the moved runs.
- `period_starts` (`0015_create_period_starts.sql`): the days her period started, logged in
  the app or synced from Apple Health (`source`, migration 0039); one row per user per day,
  nothing else about the cycle. Health data: never logged.
- `exercise_catalog` (`0017_create_exercise_catalog.sql`): her GM2 exercise shortlist, one
  row per user per Speediance `exercise_id`. See "Exercise catalogue".
- `strength_pushes` (`0020_create_strength_pushes.sql`): every strength workout sent to the GM2,
  recorded before it's sent; one per day per version. See "Nightly push to the GM2".
- `strength_push_history` (`0032_create_strength_push_history.sql`): the same sends (same ids, no error text) with
  no link to a plan or strength day, so removing a plan never deletes them; the nightly push reads it for "already
  sent" and the next version, as do the strength-day rewrites (`needs_workout_where`). It copied every
  `strength_pushes` row.
- `push_tokens` (`0024_create_push_tokens.sql`): each phone the daily reminder goes to (Expo push token, the key;
  its user). It copied every `users.push_token`; that column stays (additive) but is no longer read or written.
- `ease_offer_dismissals` (`0029_create_ease_offer_dismissals.sql`): her hard-rating count when she last dismissed
  Today's "ease the plan?" card (or held next week, or started a pace change), one row per user. The same migration
  adds `feedback_by_user_felt` on `feedback(user_id, felt, workout_id)` (no longer read since 0040).
- `workouts.effort_rating` (`0040_add_effort_rating_to_workouts.sql`): her rating of a done run on the COROS watch's
  five-step scale (`very_light`, `light`, `moderate`, `hard`, `max_effort`; NULL: not rated), copied from
  `feedback.felt` (easy is light, just right moderate, hard hard), with `workouts_by_user_effort` for the ease offer's
  count. Two bridge triggers copy any old-style `feedback.felt` write across (`backend/migrations/README.md`).

### Weekly split (`weekly_split.py`)

Each plan stores its week: `days_per_week` (run days, despite the name) and
`strength_days_per_week` (0 by default, added by `0002_add_strength_days_to_plans.sql`);
the rest are rest days. `check_weekly_split` is the one rule check: run days 1–4 (more can't
avoid three runs in a row), strength days 0–5, and at least one rest day. The database refuses only weeks over 7 days, so the
nightly job checks the current (active or paused) plan, prints
`weekly split: 4 run, 0 strength, 3 rest` (or `weekly split: no active plan`), and stops
with `run_nightly: weekly split: …` on a bad one, before COROS is read.

The app's picker rules (`src/state/weeklySplit.ts`) must change with `weekly_split.py`.

## Nightly check (`nightly.py`)

`run_nightly(database, creds, user_id, today, client=None)` compares today's live workouts (`planned`,
plus `done`/`missed` saved by an earlier run that day) with the activities COROS
recorded today (its activity list, not its calendar). "Today" is Melbourne's date, not UTC.
Every night ends with the calendar sync (`calendar_sync.py`), paused nights included: COROS gets
tomorrow plus 6 days, sharing the check's sign-in. A rerun prints `nothing to change`.
Every finished real sync (not `--dry-run`, not a failed write) stamps `users.coros_synced_at` (UTC).
A sync failure exits 1 with `COROS write failed` or `COROS sync failed (…)`; today's results
are already saved, so rerun `python -m backend.calendar_sync --user-id <user id>`.
Tomorrow's strength workout then goes to the GM2 (see "Nightly push to the GM2"); a failed send
fails the night after the sync. An error reading COROS, asking the coach or saving its change skips the sync
but still sends the strength workout, then fails the night with that error. When several things fail, the
night reports one, in this order: that error, the watch sync, then the planner, then the strength push. An
unexpected push error after an earlier failure prints `run_nightly: strength push failed (<error type>)`
and the night still reports the earlier one.

- **Saved results** (`workout_results.py`): full and partial workouts become `completed` with
  `coros_activity_id`, `actual_started_at` (Melbourne time with its UTC offset),
  `actual_duration_seconds`, `actual_distance_km` and `actual_avg_hr` (partly done
  = completed with fewer minutes than planned); missed ones become `missed`. Completed never goes back to
  missed; skipped and replaced rows are never touched. A rerun writes the same values, and turns
  missed into completed if the activity has turned up. Replies and the coach still say `done`.
- **Splits:** each done or unplanned run's per-km splits are saved in `actual_splits_json`
  (`[{"km", "seconds"}]`), read from the watch's automatic 1 km laps (COROS sends cm and
  hundredths of a second, pauses left out). A run without them (e.g. a structured workout's
  per-step laps) has its other laps cut into km, assuming even pace inside a lap. A failed lap read prints `splits: not available
  for one run`, saves the run without splits and never fails the night; a rerun fills them
  in, and never clears saved ones.
- **Recovery signals** (`recovery_signals.py`): every night the last 7 days' COROS daily records
  (sleep HRV, its baseline, its normal range as sent, resting HR, training load, load ratio) are
  saved in `daily_signals`, one row per day; a rerun overwrites. A failed read prints
  `daily signals: not available (<error type>)` and the night carries on with the days saved before.
  Health data: the values are never printed. A practice run prints `would save daily signals for N days`.
  `summarise_recovery` turns the last 7 days into a plain-code summary (every limit in the constants
  block at the top of the file): poor on any one sign (sleep HRV under 90% of its baseline on 2 of
  the last 3 nights, resting HR 5+ bpm over the earlier days' average, load ratio 1.5+). A missing
  value is never a sign.
- **Cycle** (`menstrual_cycle.py`): `summarise_cycle` turns her logged period starts into the phase
  (`period`, `follicular`, `luteal`) and the days to her next period, from her own cycle length (the
  mean of her latest gaps of 21-45 days; 28 until she has one), every limit in the constants block at
  the top of the file. Her period expected in 3 days or fewer (up to 5 days late), or its first 2 days,
  adds `easy_days`: the night eases the plan's intervals, fartlek and benchmarks in the next 3 days in plain
  code (**Easing** below). The Sunday coach gets the summary only (never a date; not on a check-in), and its
  reply must keep those days easy or rest. Health data: nothing about the cycle is printed.
- **Matching** (`workout_comparison.py`): an activity already saved on a workout stays with it;
  otherwise by COROS's own link between the calendar entry and the run started from it on the
  watch, never by length or name. Unpaired activities are extras (printed).
  Indoor runs count as runs. A walk or hike (COROS Walking 900, Hiking 104) never pairs, even linked:
  it's always an extra, and a planned run it was linked to stays missed. Until Runna is disconnected, a run started from Runna's entry (or a
  workout never synced) is saved `missed` and stays missed; the run is saved as a one-off, and
  the night lets the missed run go (**Planner** below) rather than move it.
- **Added walks:** a walk she added (`POST /workouts` with `"type": "walk"`) goes to the watch as a run workout
  with one walk step and no target, as COROS can't plan walks. It pairs only with the activity saved on it or
  linked to its entry, a run or a walk sport (she may change the recording's type in COROS), never by day or
  length; it's saved `completed` with actuals and no splits, stays `type = 'walk'`, and its activity is never an
  unplanned run. Unlinked, it's missed and a watch walk or run she did is saved as usual. The comparison reads
  `read_day_comparison_workouts` (the day's runs plus her added walks); the walks come back apart, in `added_walks`, and every other day read stays runs-only.
- **Unplanned runs:** each extra that's a run is saved once as a `completed` one-off `run`
  (`plan_id` NULL, no `coros_name`) with its activity and actuals. The day read leaves these out,
  so a rerun sees the run as an extra again and decides the same. Strength isn't saved.
- **Watch walks:** each walk or hike extra is saved once the same way, as `type = 'walk'` (title from the sport
  name, no splits; a walk-run session is a `run` with `session_type = 'walk_run'`). Activities lists it as a walk; no
  running read counts it (every run read goes through the `run_workouts` view) and it takes no feedback.
  If a run is saved as a one-off and is linked to its calendar entry only later the same day, the
  planned workout stays missed. The one-off keeps the run.
- **Outcomes:** `full` at 80% or more of the planned minutes (or distance, if
  there are no minutes), `partial` below that, `missed` with no activity. Leftover
  activities are listed as `extra`.
- **Easing** (`plan_easing.py`, `nightly_plan_changes.py`; plain code, no Claude): on an active plan (a resume
  night too) poor recovery eases the plan's intervals, fartlek, benchmarks and long runs in the next 3 days, and so
  does "Something hurts" for the 3 days after she said it (by the report's time, so a failed night catches up); her
  cycle's easing window, and today's plan run skipped as not up to it or injured, ease intervals, fartlek and
  benchmarks in the next 3 days; a long break's first week back likewise, and held to a cap (**Back after a long
  break** below). Each stays on its day as an easy run (`Easy run`, run steps renamed with her easy
  band, none without her heart-rate values; walks and repeats kept), never longer than planned nor than its plan
  week's longest easy run (long runs left out when easing one; a week with no easy run caps at the run's own
  length), cut in 15-second trims of its run steps. Nothing is removed, moved or added. All of them are one
  `nightly` adjustment with no AI, all or nothing, before the sync (kind `period` when the cycle is the only
  reason, else `fatigue`), WHY TODAY `Eased to an easy run tonight.` (never the reason). It prints
  `run_nightly: eased N run(s) to easy runs` (`would ease` in a practice run). Today's missed or skipped run is then
  let go (a move never shares a night with an ease or hold, nor happens while something hurts). The Sunday coach still
  sees the eased week; after a skip, pain or a long break's ease it gets `eased_until` and its reply must keep those days easy.
  Last, each planned leg day in those days (not a long break's), not yet sent to the GM2, becomes upper body & core
  (a copy of the plan's upper workout, WHY TODAY `Changed to upper body & core tonight.`) or, with none to copy, is
  taken off (`replaced`), as a resume does (`strength_days.leg_day_off_statement`); sent and done days stay, no
  adjustment row. It prints `run_nightly: N leg day(s) changed to upper body & core` or `… taken off` (`would …` in
  a practice run), never the reason.
- **Why a run was eased (the app only):** each eased copy also saves the reasons that eased it in
  `workouts.ease_reasons` (migration 0041, in the same save): JSON `{from, shortened_only, reasons}`, `from` its old
  session type, each reason `{reason, until}` in the order `cycle` (plus `expected_on`, `on_period`), `recovery`,
  `skip`, `pain`, `break`. `GET /today`'s workout `why` and `GET /workouts/{id}`'s `why` word them
  (`backend/ease_explanations.py`, one sentence each, all of them, while the run is planned or done), e.g. `Your
  period is expected around 20 Nov, so hard runs are easy until 21 Nov.` (on a run past that day, `Your period is due
  any day now, …`), `Your recovery has been low, so hard and
  long runs are easy until 27 Nov.`, `You skipped a run as not up to it or injured, …`, `You said something hurts,
  …`, `You're back after a long break, so this first week back is gentler.` A run eased before this, a run held
  only (no reasons), or an eased run later moved or copied by the coach keeps its WHY TODAY line. Health data: only
  to her own login, never printed, logged, sent to the coach or put in a push.
- **Off-plan runs (plain code, no Claude):** a plan run done only partly changes nothing. After an unplanned run,
  the night weighs the plan week's running (whole running minutes, walks left out): its planned level is
  `week_level`'s running total (every plan run at its planned length, missed and skipped ones too, a moved run
  once); her running is each done or still-planned plan run up to today and each done run she added at its
  **planned** running minutes (never the watch's time, which holds walks and pauses), each done one-off earlier in
  the week at its time, and today's unplanned runs at theirs, plus the runs still to come. Only when that's over the
  level, the plan week's still-planned plan runs from tomorrow are held back to it through the hold week's search
  (`hold_week.hold_to_level`: 15-second trims of run steps, never under a whole running minute, at their shortest
  when even that's over), in the night's one no-AI `fatigue` adjustment (WHY TODAY `Shortened tonight.`), printing
  `run_nightly: an unplanned run took the week over its level, held N run(s) to it`. Today's missed run is then
  let go, as on an eased night.
- **A moved run counts once:** the missed-run rule's move leaves its original missed or skipped and adds a planned
  copy under a `nightly` no-AI `missed`/`skip` adjustment (only a move saves that); the sessions its shift slides a
  day later sit under a second `nightly` no-AI `reschedule` adjustment, so they still count; a week's level
  (`planned_workouts.level_rows`: hold weeks, restart weeks, pace changes, the break cap and the off-plan hold)
  leaves that copy out, and any row on its day that replaced it (an ease or hold keeps the day). Known limit: a copy
  later moved to another day (the app or the coach), and the coach's own moves (`used_ai` 1), still count twice.
- **Planner:** needed on Sundays only (the weekly review), the nightly check's one Claude call.
  A missed plan run, or one she skipped today in the app (the `saved:` line adds `, N skipped`; never the
  reason), never asks it on its own. On a night that doesn't ask, plain code handles it
  (`missed_run_moves.py`): a missed plan run, or a plan run or strength day skipped as too busy, shifts the week
  back a day: it moves to tomorrow and every plan session (runs and strength days) from tomorrow up to the first rest
  day of its plan week moves a day later, using that rest day up (tomorrow a rest day: only it moves). Everything
  after it, next week and the goal date stay. A shifted strength day keeps its GM2 workout, so the nightly push sends
  it on its new day, once. Nothing shifts and it's let go with no rest day left, a done, missed or skipped session or
  a run or walk she added on the way, a week rule the shifted week breaks (the app's move rules, strength days
  included), or a hard session landing in poor recovery's or her cycle's easy days (`plan_easing.ease_rule`: an easy
  run still shifts into them); there's no other move. Any other skip is let go, and so is a strength day that just
  passes without Mark done, a session after a hold-back skip in the 6 days before, and any run on a day she ran
  outside the plan (she may have run it anyway, without starting the entry: it's never moved to be run twice). It
  prints one line, never the reason or why it was let go:
  `run_nightly: missed session let go, no planner call`, `run_nightly: missed session moved <from> → <to>, N after it a
  day later, no planner call`, `run_nightly: missed session can't shift this week, let go, no planner call`
  (a shifted strength day already sent to the GM2 for today is removed by that night's removal step) or
  `run_nightly: the plan changed meanwhile (another change saved first); nothing saved` (`skipped` for a skip; `would …` in a practice run).
  With nothing to handle it prints `run_nightly: everything matches, no planner call`; a rerun after a move prints
  `run_nightly: already adjusted tonight, no planner call`.
  The coach's save is all or nothing: a run she skipped or moved in the app while it answered (or moved onto a day it uses) wins,
  nothing is saved (`run_nightly: the plan changed while the coach answered; nothing saved`, or
  `run_nightly: the plan was paused while the coach answered; nothing saved`) and the watch still syncs.
  A save its own reply broke (a run onto a day it already saw holding one) isn't her edit: it fails the night like any failed save.
  When it's needed and a plan is active, `adjust_tonight` (`plan_adjustment.py`) sends Claude
  today's outcomes, this plan week so far (and yesterday), the coming 7 days, the rest of that plan
  week plus at least the 2 days after them (`later_in_plan_week`), her strength days, the recovery summary of the saved
  last 7 days (never the raw days; with poor recovery the checks keep the next 3 days easy or rest,
  nothing added or made longer),
  today's life events, today's unplanned runs (date, sport, minutes only) and her skips with
  their reasons: today's as a movable outcome, the last 6 days' and coming week's as
  `skipped_runs`. Only this nightly coach may move today's skipped or missed run (a check-in gets today's skip in
  `skipped_runs`): a move leaves that row skipped or missed, and the night saves once, so it's never made up twice. Each reason gets its own prompt rule (too busy: move it; not up to it: go
  easier; injury: hold back), and no change may land on a skipped date. A missed run with
  an unplanned run of about the same length counts as done ("ran anyway": a prompt rule, so a
  run started from Runna's entry isn't reshuffled). The checked changes are saved in one
  transaction (old rows `replaced`, one `nightly` adjustment per change with its kind and reason,
  the reason becoming the new row's WHY TODAY), then the sync puts them on COROS. It prints one
  `adjusted: <action> <kind> <from> → <date>` line per change, or `run_nightly: no change`;
  reasons never go to the logs. Once a night: after the coach's saved nightly adjustment the same
  (Melbourne) day, a rerun prints `run_nightly: already adjusted tonight, no planner call`
  (a no-change night asks again; tonight's plain-code ease doesn't count, a plain-code move of today's run does). A failed planner call saves
  nothing, prints `run_nightly: planner failed (status=…)` at once (so a later sync or push failure can't
  hide it), still syncs the unchanged week, then exits 1 with it so the failure email says why.
- **Paused:** while the plan is paused (`plan_pause.py`, or `status = 'paused'` set by hand)
  the planner is never asked: it prints `run_nightly: plan paused since …, no planner call`.
  Holiday runs are listed as extras. On the pause's last day off (`paused_until`, or later
  after a failed night) it resumes the plan from tomorrow, exactly like `plan_pause resume`,
  prints `run_nightly: plan resumed from …: N runs moved D days later` and syncs COROS
  (a failure leaves the database resumed). A paused night that doesn't resume still syncs,
  which takes the paused plan's runs off COROS from tomorrow (a practice run prints
  `would remove`): the app's server pauses and resumes (`POST /plan/pause`, `POST /plan/resume`)
  without a COROS login, so the watch catches up here. An app resume from 22:00 Melbourne
  starts the day after tomorrow (`resume_first_day`), since tonight's sync has already run.
  If the app resumed the plan first, the night prints `run_nightly: plan already resumed in the app`
  and goes on as normal.
- **Back after a long break:** after a resume that follows 14+ days without a run
  (`plan_pause.read_return_from_break`), a night before the first run back prints
  `run_nightly: back after a long break, the first week back eased` once it's saved (or nothing needed
  changing; `would ease the first week back` in a practice run) and eases it in plain code
  (`nightly_plan_changes`, no coach): every planned plan run from the first run back to 6 days
  later is held to the longest run (total and running whole minutes) of the plan week before the
  one the break started in (the day after her last done run; with no done run, or a break in week 1,
  `read_week_level`'s fallback: her shortest planned run). Intervals, fartlek and benchmarks
  there become easy runs; easy and long runs over the cap keep their session type and are only
  shortened (run steps trimmed, else fewer rounds), titled `Walk-run` or `Easy run`, WHY TODAY
  `Shortened tonight.` Walks outside repeats never shorten, so a run whose walks alone pass the cap
  stays over it at its shortest (a known limit).
  Saved in the night's one no-AI adjustment before the sync, so a week back past tomorrow + 6
  reaches the watch on a later night's sync. Once per resume: `coach_asked_at` on the resume's
  adjustment row is set once saved, or when nothing needs changing (a conflict tries again the
  next night). A Sunday coach that night gets `eased_until` (the week back's last day) and
  can't put a hard session back.
- **Daytime results check** (`run_results_check`, `--results-only`): hourly from 06:00 to 21:00, the same starter and
  Lambda with `{"results_only": true}` mark today's planned runs and added walks done once COROS has them, and
  yesterday's late ones (below). Done only: never missed, no plan change, coach, COROS write or GM2 send. Runs outside
  a Cadence entry wait for 22:00. COROS is contacted only while such a run sent to the watch isn't done yet, else it
  prints `results check: nothing to look for`. From 22:00 it does nothing. A failure only logs (`results check
  [ab12cd34]: failed`), with no email: the next hour tries again and a failed night emails.
- **22:00 cut-off:** an activity that reaches COROS after the 22:00 run (finished late, or the watch synced
  late) counts as missed that night: the night lets the run go or moves it in plain code, never adding running time.
- **Late results** (`late_results.py`): the next morning's results check, or else the next night first, compares
  yesterday's still-missed runs and added walks with COROS again (only when there is one; the entry's link only,
  never day or length) and saves any found as done
  with its actuals, splits and benchmark distance. The copy the missed-run rule moved to today is replaced in the same
  save, unless she ran it too or skipped it for a reason other than too busy, so it's never run twice; the sessions
  that shift slid a day stay. A copy she or the coach changed since stays. It prints
  `late result: saved 1 done yesterday, 1 moved copy dropped` (`would save` in a practice run). A failed read prints
  `late results: not available (<error type>)` and never fails the night. Yesterday only: later than that it stays
  missed, and a late run she did outside its entry isn't picked up.

### Failure email (`nightly_failure_reasons.py`)

A failed real night (not a practice run) emails why through the alarm's SNS topic
(`CADENCE_SNS_ALERT_TOPIC_ARN`, set on the Lambda only): `Cadence nightly check failed for user ab12cd34: <reason>.
<reason>.`, every reason in the order it happened, then the logs command. Reasons come only from the fixed list in
`Reason` (secret, database, no COROS login stored, no single user, weekly split, stopped before the watch sync,
Sunday coach, COROS sync, COROS write, a strength send that reached nothing (rerun after reconnecting, or a code
fix) or may have reached the GM2, no
exercises for tomorrow, an exercise off her shortlist, unexpected error), with at most an error's type name, a stage
name or the planner's status code: never health data, logins, emails, the coach's reply or error text. A person is
named by the first 8 characters of their id. A strength send that can be rerun says until when (see "Failed
strength send: rerun that evening"). `run_nightly` and `main` only collect the reasons (`FailureReport`);
`handler.handler` sends the email, then ends the invocation without an error so the alarm doesn't email too. If the
email can't go out (`nightly run [ab12cd34]: alert not sent (TypeName)`), the invocation fails and the
`cadence-nightly-errors` alarm emails instead, as it does for a crash or a time-out.

### Practice run

A practice run reads COROS and the database and decides like a real run, then prints
what a real run would change and changes nothing: no rows saved, nothing added to or
removed from COROS. Its first line is `PRACTICE RUN: nothing is saved and COROS isn't changed`.

```sh
# On the Mac
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.nightly --user-id <user id> --practice
# On AWS (an on-demand run; the 10pm schedule's event can't turn it on)
AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly \
  --cli-binary-format raw-in-base64-out \
  --payload '{"practice_run": true, "user_id": "<user id>"}' /tmp/out.json && cat /tmp/out.json
```

- `would save: N done, M missed, K unplanned run(s), W walk(s)` replaces `saved: …` (no splits are read).
- A plan past its target date with nothing left planned prints `run_nightly: would mark the plan finished …`.
- Claude is never asked: a Sunday prints `would ask the planner …` (or the same skip
  line a real run would print), and the calendar preview after it is the week before any change.
  To see Claude's decisions, use the plan adjustment preview below.
- The calendar preview is `would add …` / `would remove …` lines, as `calendar_sync --dry-run`.
- Tomorrow's strength workout runs through speediance-cli's dry run: `would send Cadence · <date> · <focus>`.
- A resume night prints `would resume the plan from <tomorrow>` and skips the calendar preview
  (the runs would move first).
- On AWS the log's last line is `nightly practice run: ok · …`. A failed practice run still
  fails the invocation, so the failure alarm emails.

## App server (`app_api.py`)

The app calls one HTTP API (API Gateway). Its JWT authorizer checks the Cognito
login and refuses anything else with 401 before any code runs. Every request then
goes to the `cadence-api` Lambda (same zip as the nightly job):
`handler.api_handler` reads the login's claims, `db.connect(get_secrets())` opens
the same database, and `app_api.handle_request` runs the route.

- **The user is the login.** `user_id` is always the login's `sub`; a `user_id` in
  the request is ignored.
- **Open sign-up.** Any login with a verified email is served; an unverified one gets 403 and
  nothing is written. The `cadence-sign-up` trigger is a pass-through. Each person gets their own
  nightly check and reminders; the command-line tools need `--user-id` once there's more than one user.
- **First `GET /me`** creates the `users` row from the login, for each person. If a row already has
  that email under another id (a hand-made test user), it returns 409 and changes nothing.
- **`PATCH /me`** saves only `units` ('km'/'mi'), `reminderTime` ('HH:MM' turns the reminder on; null turns it off and keeps the time, shown as `dailyReminder: false`) and
  `shoeThresholdKm` (300–800, steps of 10) and replies like `GET /me`. Any other key or
  value gets 400 `{"error": "bad settings"}` and nothing changes; no row yet gets 404.
- **`PUT /me/push-token`** (`{"token": "ExponentPushToken[...]"}`) registers this phone for her daily
  reminder (table `push_tokens`, one row per phone, so two phones each get it). The token is the key, so
  registering a phone takes it off any other account. `{"token": null}` (older apps' sign-out) forgets all
  her phones. **`POST /me/push-token/forget`** (`{"token": "ExponentPushToken[...]"}`) forgets that phone only,
  and only if it's hers. Both reply 204; anything else gets a fixed 400. The token is never echoed,
  returned by `GET /me` or logged.
- **Period starts** (`menstrual_cycle.py`, table `period_starts`: one row per user per day,
  nothing else about the cycle): `GET /period-starts` returns her latest 12 `{id, date}`,
  newest first; `POST` (`{"date"?}`, her today by default) logs one; `PUT /period-starts/{id}`
  (`{"date"}`) fixes a date and keeps the id; `DELETE` removes one. All three reply 204. Dates must be from a year
  back to her today (else 400); a day already logged is 409; another user's or an unknown id
  is 404. Errors are fixed text and never echo a date. Health data: never log it.
  Each start has a `source` (`app`: by hand, `health`: from Apple Health) and `users.period_source`
  (migration 0039) says whether Health is connected, for all her phones; `GET` adds `source`.
  `PUT /period-starts/source` (`{"source": "app"|"health"}`) connects or disconnects, keeping every
  saved start. While connected, hand `POST`, `PUT` and `DELETE` are 409 `health connected`.
  `PUT /period-starts/health` (`{"dates": [...]}`, at most 60, each in the same year-back range, else
  400 with nothing saved; 409 `health not connected` when not connected) is the app's sync, one
  batch that saves nothing if Health was disconnected meanwhile: a hand start within 7 days of a
  Health date is replaced by it (8 or more apart, both stay); a Health start from a year back on that
  isn't in the list is deleted (changed or deleted in Health); each date is saved once, so a resend
  adds nothing. An empty list changes nothing: it may only mean permission was turned off.
- **Shoes** (`running_shoes.py`, table `shoes`: one current pair per user, retired pairs kept):
  `GET /shoes/current` returns `{"shoe": {id, name, startingKm, startDate, km} | null}`; `POST /shoes`
  (`{"name", "startingKm"?}`: name trimmed, 1–40 printable characters; km 0–2000, default 0) retires the
  current pair (`retired_on` = her today) and starts a new one from her today, replying like `GET`. Anything
  else gets 400 `{"error": "bad shoe"}`; no profile row gets 404. `km` = starting km + her `done` runs
  (plan runs and one-offs) from the start day, so a run counts once the nightly check saves it. The name is
  her own text: never logged or echoed in errors.
- **Connected accounts** (`account_logins.py`): `GET /me/accounts` returns
  `{coros|speediance: {connected, connectedAt}}`, never a login. `PUT /me/accounts/{coros|speediance}`
  (`{"email", "password", "region"}`: non-empty, ≤254 / ≤128 characters; region `us|eu|asia|cn` for COROS,
  `Global|EU` for Speediance, else 400 `bad login`) signs in with it first, through the checker
  `handler.api_handler` passes (`_check_login`, 12 s; Speediance with an empty token cache). It saves and replies
  like `GET` only when that works; otherwise 422 `login refused`, `wrong region` (COROS signs in on any region but refuses every read outside the account's own, so the check also makes one read), `login timed out` or `service unavailable`, and
  nothing is saved. An account another person already stored (either service) is 409 `account in use`, nothing
  saved. Logs carry the service and the failure kind only.
- **Activities** (`activity_history.py`): `GET /activities` returns totals (runs, km,
  moving h:mm) and the user's `completed` runs and walks grouped by month, newest first;
  `GET /activities/{id}` returns one with her feedback's `note` and `hurts` (to reopen it), or 404 for another user's, a not-done or an unknown id.
  Both read saved workouts only, never COROS: a run shows the morning after the nightly
  check saved it, and runs it never saved (after 22:00, failed nights, walks outside the
  plan) don't show. Older runs saved before start times show the date alone. "Moving time"
  is COROS's total duration, pauses included. Only a run's page has splits: each bar is that
  km's pace, as wide as its pace over the slowest one; a last split under 1 km is labelled
  by its distance (".04") and drawn cyan. Runs without saved splits show no splits card.
- **Errors:** a database or secret failure gives 503 `{"error": "server unavailable"}`.
  It logs the error's type only (e.g. `api: server unavailable (TursoError)`) and forgets the saved
  secret, so the next request reads it again (a rotated Turso token is picked up without a cold start).
  The event (which holds the token) is never logged.
- **Exempting someone from the limits:** add their email to the list and save the whole list with
  `aws ssm put-parameter --region ap-southeast-2 --name /cadence/prod/CADENCE_INVITED_EMAILS --type SecureString --overwrite --value '<emails, comma-separated>'`
  (`,` for nobody).
  The server reads the secret on a cold start and after an outage, so an edit applies within about an hour in
  practice (a warm server keeps the old list until then).

#### Usage limits (`coach_limits.py`)

Every coach job is a paid Claude call, so people not on `CADENCE_INVITED_EMAILS` are held to limits (numbers in
the constants block at the top of `coach_limits.py` only; a refusal carries them to the app):

- 2 plan builds, and 4 other coach jobs (check-ins, pace changes, strength-day changes that need the coach to
  write exercises), per person in any 30 Melbourne days (today and the 29 before).
- 30 coach jobs a Melbourne calendar month for everyone not exempt together, their Sunday reviews included.

Each start claims its place in `coach_usage` (migration 0033) in the same batch that starts the job, after
every other refusal; the claim's write checks the limits, so two starts can't share the last place. A refusal
is a 409 with `code` (`plan_build_limit`, `coach_job_limit`, `monthly_limit`) and `availableFrom` (the
Melbourne day it lifts), plus `limit` and `windowDays` for her own limits; nothing is saved. A job that failed
still counts; one whose Lambda never started gives its place back. A Sunday review takes its place just before
the coach is asked (once a night); with the month full it's skipped and the night stays normal (`run_nightly:
weekly review skipped (monthly limit reached)`). Exempt people get no rows and are never refused.
`coach_usage` has no link to plans, so replacing or cleaning up a plan never resets a count.

#### Removing someone

Their rows stay (runs, plans, period starts, `coach_usage`), in `workouts` and in the old tables' safety copy
(`legacy_workouts`, `legacy_strength_workouts`, migration 0038) alike; the later card that removes the copy clears
them there. This stops their logins and everything that runs for them. The exempt list no longer keeps anyone out: take them off it too if they were on it.

1. Sign them out everywhere and disable their Cognito user:

   ```sh
   POOL_ID=$(terraform -chdir=infra/main output -raw user_pool_id)
   aws cognito-idp admin-user-global-sign-out --region ap-southeast-2 --user-pool-id "$POOL_ID" --username '<their email>'
   aws cognito-idp admin-disable-user --region ap-southeast-2 --user-pool-id "$POOL_ID" --username '<their email>'
   ```

   Sign-out revokes their refresh tokens, and Cognito refuses a disabled user's refresh anyway, so the app can't
   get new tokens. An ID token already issued stays valid up to an hour, so for up to an hour their app can still
   save (reconnect COROS, build a plan). Wait an hour before step 2, or do steps 2 and 3 now and step 3 again
   after an hour (redo step 2 if it prints `True`).
2. Stop their nights and reminders. `list_users_for_nightly` lists anyone with an active or paused plan **or** a
   stored COROS login, so both must go. In the Turso shell (`turso db shell cadence`), with their `users.id`
   (`SELECT id FROM users WHERE lower(email) = lower('<their email>');`):

   ```sql
   UPDATE plans SET status = 'replaced' WHERE user_id = '<their user id>' AND status IN ('active', 'paused');
   UPDATE users SET reminder_on = 0 WHERE id = '<their user id>';
   DELETE FROM push_tokens WHERE user_id = '<their user id>';
   DELETE FROM account_logins WHERE user_id = '<their user id>';
   ```

   Their watch keeps the `Cadence · ` entries already synced (up to 7 days); nothing removes them now.
3. Check the nightly starter skips them, reading prod's secret (from the repo root, with AWS credentials; your
   `.env` isn't read; must print `turso False`):

   ```sh
   CADENCE_AWS_PARAMETER_PREFIX=/cadence/prod/ CADENCE_AWS_PARAMETER_KEYS=TURSO_DATABASE_URL,TURSO_AUTH_TOKEN AWS_DEFAULT_REGION=ap-southeast-2 .venv/bin/python -c "from backend.db import backend_name, connect; from backend.secrets import get_secrets; from backend.planned_workouts import list_users_for_nightly; d = connect(get_secrets()); print(backend_name(d), '<their user id>' in list_users_for_nightly(d))"
   ```

4. Don't delete their `users` or `coach_usage` rows: their usage stays counted. The same email can't start over
   either: the disabled Cognito user holds it, and if you delete that user (optional,
   `aws cognito-idp admin-delete-user --region ap-southeast-2 --user-pool-id "$POOL_ID" --username '<their email>'`),
   the kept `users` row makes a new login with that email a 409 `profile conflict`.

Sign-up is open, so they could sign up again with another email and get a fresh allowance. Nothing stops that.

**Adding an address:** write one function `def get_thing(database, request) -> Response`
in `app_api.py`, add one line to `ROUTES` (`"GET /workouts/{id}": get_workout`; the
`{id}` segment arrives in `request.path_params`), and test it in `tests/test_app_api.py`.
The API has one `$default` route, so there's no Terraform change.

### First time

1. Save `CADENCE_INVITED_EMAILS` (Jas's login email, so she's exempt from the usage limits) as the
   `/cadence/prod/CADENCE_INVITED_EMAILS` parameter (see Secrets).
2. Remove any hand-made test user (like a `'jas'` row from the old calendar-sync check). First check it has no
   plans:

   ```sql
   SELECT COUNT(*) FROM plans WHERE user_id = 'jas';
   ```

   If that isn't 0, stop and ask: foreign keys are on, so the delete fails while
   the user has plans. If it is 0:

   ```sql
   DELETE FROM users WHERE id = 'jas';
   ```

3. Create the account (sign up in the app, or as an admin as below), log in and call the server:

   ```sh
   POOL_ID=$(terraform -chdir=infra/main output -raw user_pool_id)
   CLIENT_ID=$(terraform -chdir=infra/main output -raw user_pool_client_id)
   API_URL=$(terraform -chdir=infra/main output -raw api_url)
   aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username "$EMAIL" \
     --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true --message-action SUPPRESS
   aws cognito-idp admin-set-user-password --user-pool-id "$POOL_ID" --username "$EMAIL" --password "$PASSWORD" --permanent
   ID_TOKEN=$(aws cognito-idp initiate-auth --client-id "$CLIENT_ID" --auth-flow USER_PASSWORD_AUTH \
     --auth-parameters USERNAME="$EMAIL",PASSWORD="$PASSWORD" --query AuthenticationResult.IdToken --output text)
   curl -H "Authorization: Bearer $ID_TOKEN" "${API_URL%/}/me"
   ```

   `--permanent` matters: without it the account must change its password at first
   login, and the app treats that request as a failed login.

   Send the **ID token**, not the access token: the authorizer checks its audience
   (the client id), and only the ID token carries the email.

### Addresses the screens need

Each screen card builds its own; the shapes are in `src/state/types.ts`.

| Address | Shape (`types.ts`) | Card |
| --- | --- | --- |
| `GET /me` | `OnboardingState.profile`, `SettingsState` units / reminder / shoe / `corosSyncedAt` | CAD-35 (built) |
| `POST /plan/generate` (`{profile: {age, weightKg, heightCm, sex}, background: {ability, runsPerWeekNow, injuries}, goal: {type, runDays, strengthDays, progression, maxRunMin, targetDate}}` → 202 `{id, status, step}`; 409 `plan exists` / `already building`), `POST /plan/estimate` (same body, `profile` optional → 200 `{startDate, latestTargetDate, readyBy, fits, weeksLate, faster}`), `GET /plan/generate` (`{id, status: running \| done \| failed, step}` or `{status: none}`) | `OnboardingState` | CAD-36 (server built) |
| `GET /today` | `TodayReply` (`src/api/server.ts`), non-empty replies add `corosSyncedAt` | CAD-37 (built) |
| `GET /workouts/{id}`, `POST /workouts/{id}/skip` | `WorkoutDetailReply` (`src/api/server.ts`), `SkipReason` | CAD-42 (built) |
| `POST /workouts/{id}/done` (strength days only) | `StrengthDay` (`src/api/server.ts`) | CAD-31 (built) |
| `GET /workouts/{id}`, `POST /workouts/{id}/skip` | `Workout`, `SkipReason` | CAD-42 |
| `GET /plan` | `PlanReply` (`src/api/server.ts`) | CAD-7 (built) |
| `POST /workouts/{id}/reschedule` (`{"date": "YYYY-MM-DD"}`) | `RescheduleReply` (`src/api/server.ts`) | CAD-43 (built) |
| `POST /plan/pause` (`{"duration": "1week" \| "2weeks" \| "until-resume"}`), `POST /plan/resume` | `PauseReply` / `ResumeReply` (`src/api/server.ts`); `PauseDuration` | CAD-82 (built) |
| `GET /activities`, `GET /activities/{id}` | `ActivityHistory` (with `units`, `summary.totalDistance`), `ActivityDetail` (`Activity` + `units`) | CAD-8 (built) |
| `GET /insights` | `InsightsData` | CAD-9 |
| `POST /workouts/{id}/feedback` | `FeedbackReply` (`src/api/server.ts`) | CAD-38 (built) |
| `GET /check-in`, `POST /check-in` (`{"reason": "busy" \| "low-energy" \| "injury"}`), `POST /check-in/dismiss` | `CheckInReply`, `CheckInState` (`src/api/server.ts`), `CheckinReason` | CAD-44 (built) |
| `POST /today/ease-offer/dismiss` (no body → 200 `{easeOffer: false}`) | `dismissEaseOffer`, `TodayReply.easeOffer` (`src/api/server.ts`) | CAD-135 (built) |
| `POST /plan/pace` (`{"progression", "maxRunMin"}`), `GET /plan/pace`, `POST /plan/pace/estimate` (see Pace change below) | `PaceChangeReply` (`src/api/server.ts`) | CAD-134 (built) |
| `POST /workouts` (`{"id": uuid, "date": ISO}` + `"minutes": n` or `"distanceKm": n`) | `AddedRun` (`src/api/server.ts`) | CAD-2 (built) |
| `PUT /me/push-token` (`{"token": "ExponentPushToken[...]" \| null}` → 204), `POST /me/push-token/forget` (`{"token": "ExponentPushToken[...]"}` → 204) | `savePushToken` (`src/api/server.ts`) | CAD-18 (built) |
| `PATCH /me` | `SettingsState` units / reminder / shoe (`src/state/settings.ts`) | CAD-10 (built) |
| `GET /weather/{date}` | `WeatherReply` (`src/api/server.ts`) | CAD-12 (built) |
| `GET /shoes/current`, `POST /shoes` (`{"name", "startingKm"?}`) | `ShoeReply` (`src/api/server.ts`) | CAD-45 (built) |
| `GET /me/accounts`, `PUT /me/accounts/{service}` (`{"email", "password", "region"}`) | `AccountsReply` (`src/api/server.ts`) | CAD-111 (built) |

The app's login screens are CAD-11.

**`GET /today`** (`backend/today_summary.py`) reads only; it writes nothing, not even the
user row. "Today" is her date in `users.timezone` (Melbourne when unset or unknown).

- No user row, or no active or paused plan: `{"state": "empty"}`.
- Otherwise `{"state", "week", "strip", "workout"}` (`state` is `planned` unless below), for the Monday-to-Sunday
  week holding today. `week` = `{number, total}` (the plan week, clamped to the plan) plus
  `workoutsDone/workoutsTotal` and `minutesDone/minutesPlanned` over that week's runs that
  aren't replaced (missed and skipped count in the totals). Done minutes are the actuals.
- `strip`: 7 × `{date, isToday, dot, dotFor}`; `dot` is `done`, `today`, `scheduled` (a run or
  strength day planned after today) or null. `today` only when today has a run or a strength
  day (null on a rest or skipped day), and one done today shows `done`, so mark today by
  `isToday`. On a day with both, the run decides the dot. `dotFor` is what the dot stands for (`run`, `strength`,
  null without a dot): the app shows done green, a run to do cyan and strength to do gold.
- `workout`: today's run as `{id, title, sessionType, date, minutes, why, status}`: the plan's
  done or planned one, else a done run outside the plan (added, or a stray run saved done) with
  `adHoc: true` (so a run she did without starting the plan's watch entry shows done, not that
  entry saved missed), else the plan's missed one, else an added run still planned (`adHoc`).
  `why` is `why_today`, else the linked adjustment's reason. Null on a rest day. Strip dots count runs outside the plan; `week`'s totals don't.
- Today's run done: `state` is `completed` and `result` = `{distanceKm, durationS,
  avgPaceSPerKm, effortRating, felt, coachMessage}` from what COROS recorded (no pace without a distance).
  `effortRating` is her five-step rating and `felt` its nearest old one (for older apps), both left out until she
  gives one; once there, Today hides "How did it feel?".
  `coachMessage` is the "Nice work" line (`backend/post_run_message.py`): two plain-code
  sentences in `users.units`, from her actuals vs planned minutes, her rating (never the note)
  and the next planned session. Built on each load, nothing stored, no Claude.
- A paused plan: `state` is `paused`, `workout` null, no strip dots, and `paused` =
  `{pausedOn, week, weeksTotal, planWorkoutsDone, planWorkoutsTotal, streak}`. The week is
  the one she paused in; the counts cover the whole plan (done as the pause command counts
  it), unlike `week`'s this-week counts. `streak` = runs done in a row before today; a missed
  or skipped run ends it.
- An active plan's reply also has `checkIn` = `{due, missedInARow}` (see the check-in below).
- Planned and paused replies carry `targetDate` (the goal date, ISO; null without one).

**Missed-runs check-in** (`backend/check_in.py`, `check_ins` table). Misses are counted from the nightly
check's saved results before today, newest first: a done run ends the count, skipped runs and past runs still
planned are passed over, and only misses after the last check-in (dismissed, running or done) count. At 2 in a
row (`CHECK_IN_THRESHOLD`) Today's bell gets a badge; paused plans never trigger it.

- `GET /check-in`: `{checkIn: {due, missedInARow} | null, latest: {status, before?, after?, goalShiftDays?,
  newTargetDate?} | null}`. `latest`
  is her newest re-plan; `before`/`after` are the planned `{runs, easyRuns}` from tomorrow to 7 days out (the dates the coach may change), from the
  saved rows. Never her reason.
- `POST /check-in/dismiss` ("I'm fine" or ✕): saves a dismissal, so these misses stop counting. 200 `{checkIn}`.
- `POST /check-in` with her reason: 202 `{id, status: running}` and starts the `cadence-plan-generation` Lambda
  with `{"check_in_id": ...}` only. 400 on a bad reason; 409 `{error, code}` with `code` `not_due`,
  `adjusted_tonight` (a nightly, check-in or pace change saved since Melbourne midnight), `plan_building`,
  `pace_change_running` or `running`;
  503 if the Lambda can't be started. `POST /plan/generate` is refused with 409 while a check-in runs.
- The worker (`run_check_in`) re-checks that the plan wasn't changed tonight and is still the same plan, asks
  Claude once (`backend/prompts/check_in.md` after the nightly rules; one retry), checks the reply
  (`check_check_in`: after an injury no added run, no longer run, no `intervals`, `fartlek` or `benchmark`
  left), saves it as `check_in` adjustments (kind `missed`) and syncs COROS. Today's own run is never movable
  here: a skip of it is in `skipped_runs`, left for that night's coach. A failed check-in saves nothing and
  doesn't use up the misses, so she can try again.
- **Goal date shift.** On a plan with a `target_date` the coach may pick `goal_shift_days` 7 or 14: one or two
  restart weeks from the next plan week's Monday (`restart_from`), filled with its `restart_workouts` (easy runs,
  1 to her run days a week, none longer than this week's longest or the plan's run cap, each week's total within
  10% of this week's planned total (20% under 60 min; habit plans 5%, 10% under 60), never on a skipped date). A check-in never adds running time, the nightly
  coach's rule: the plan weeks a shift touches (the rest of this one, each restart week) hold no more after it
  (restart runs in, the runs from `restart_from` moved out, changes applied) than those same dates had planned
  before, a minute allowed for rounding (`runs_from_restart` carries each moved run's kind, `duration_min` and `run_min`;
  each cap above holds in running minutes too: `restart_rules` `longest_run_run_min`, `week_total_run_min`). This
  week and each restart week count whole minutes per run, then add them up (`planned_workouts.week_level`, shared with
  the hold week and the pace change). A shift doesn't move strength days, so one whose
  moved runs would land on a strength day or next to a leg day is refused (the coach retries with another shift,
  or 0). Its `changes` then
  stay before `restart_from`. One transaction: every planned run from `restart_from` moves that many days later
  (replace + copy, the shared `shift_planned_workouts_statements` resume uses), a `check_in`/`reschedule`
  adjustment, later `plan_weeks` renumbered (names stay with their weeks), "Restart week" rows inserted, and
  `plans.target_date` and `weeks_total` moved, and the weeks added at the plan's end get her strength days a week
  (`strength_schedule.added_weeks_strength_statements`, shared with the pace change: `plan_strength_change`'s
  placement around the save's own runs, after the save's clash guards, each day copying the plan's newest workout
  of its focus at her length). A day still without a workout starts the exercise-writing job on its own run after
  the sync (`{"strength_fill_plan_id": ...}` through the worker's `start_strength_fill`, as the app's strength-day
  change does: its own 15 minutes, not what's left of the coach call's); one that can't start prints one line, still
  done, and `--strength-only` fills it. Whole weeks only, so every weekday keeps its runs and rest days;
  a run that would land on a day she already skipped is dropped (check-ins only: resume moves every run). After an injury, runs from
  `restart_from` aren't held to the injury rules: they move behind the easy restart weeks. It doesn't hold the night: the nightly check still
  asks the coach on a Sunday and sees the changed plan.
- Her reason is health data: it's sent to Claude only, never in a reply or a log.
- **Cost:** one paid Opus call per check-in, two if the first reply fails the checks.

**Pace change** (`backend/pace_change.py`, `pace_changes` table, migration 0028). She changes her active plan's
pace (`progression`) and run cap (`max_run_min`) from Plan; the coach re-plans the weeks from next Monday.

- `POST /plan/pace` (`{"progression": "habit" | "balanced" | "goal_date", "maxRunMin": 20-180 | null}`, both
  keys needed): 202 `{id, status: running}` and starts the `cadence-plan-generation` Lambda with
  `{"pace_change_id": ...}` only. 400 `bad pace` (never echoed); 409 `{error: "can't change pace", code}` with
  `code` `pace_change_running`, `no_active_plan` (none or paused), `unchanged`, `adjusted_tonight` (a nightly,
  check-in or pace change saved since Melbourne midnight), `plan_building`, `check_in_running` or `no_weeks_ahead`;
  503 if the Lambda can't be started.
- `GET /plan/pace`: her newest `{id, status: running | done | failed, progression, maxRunMin, fromDate?,
  before?: {weekRunMin}, after?: {weekRunMin}, goalShiftDays?, newTargetDate?}` (this week's and the first
  re-planned week's planned running minutes), or `{status: none}`.
- `POST /plan/pace/estimate` (`{"progression"}`): the pace sheet's guide, whether that pace from next Monday still
  makes the goal date. 200 `{hasGoalDate: false}`, or `{hasGoalDate: true, fits, weeksLate, readyBy}` (a Sunday,
  null past 26 weeks); 400 `bad pace`; 409 `no_active_plan`. `pace_change.estimate_pace` runs
  `goal_date_estimate.estimate_pace_change`: `weeks_to_goal` from the re-planned week's plan week number, rising from
  this week's planned running minutes and longest run (`read_week_baseline`). Plain code, read-only, no Claude. The worker gives the
  coach the same `{fits, weeks_late}` as `goal_date_estimate`, a hint for `goal_shift_days` only, never checked.
- While one runs, `POST /check-in` and `POST /plan/strength-days` are refused with code `pace_change_running` and
  `POST /plan/generate` with `pace change running`. Pausing isn't: the worker then saves nothing.
- The worker (`run_pace_change`) claims the row once, asks Claude once (`plan_generation.md`, `strength_plan.md` then
  `pace_change.md`; one retry), and checks the reply (`check_pace_change`): runs only, from next Monday to the goal
  date (or the plan's last Sunday), the plan's own week numbers, the split, her strength, skipped and added-run days
  left alone, the new cap, and the new progression's weekly rise from this plan week's planned running minutes (no
  deload rebound), its single-run limit from this week's longest run, and deload weeks, so speeding up never jumps. Every week's running
  minutes, new plans' included, count whole minutes per run, then add up, as this week's do. On a plan with a
  goal date the coach may move it 7 or 14 days when the slower pace can't reach it; the added weeks get her
  strength days (below).
- One transaction: the day's guard (`not_adjusted_tonight_guard`), every planned run from next Monday replaced
  under one `app_edit`/`reschedule` adjustment (AI used; `replace_all_or_fail`, so a run she skipped or moved
  meanwhile rolls it back), the new runs, `plan_weeks` upserted with the coach's names, `plans.progression` /
  `max_run_min` (and `target_date` / `weeks_total` when moved), `pace_changes.adjustment_id` (that link is how
  "already changed today" sees a pace change: the source can only be `app_edit`), a strength-day
  clash guard, and an added-run guard (a run she added meanwhile on or next to a new run's day; added runs are
  outside the one-run-a-day index), then, with a moved goal date, the added weeks' strength days
  (`added_weeks_strength_statements`, as a check-in's restart weeks). A plan that hasn't started yet is re-planned
  from its first day, with its first week as planned as her level.
  Then COROS is synced (a failure still ends done), and any added strength day still without a workout starts the
  exercise-writing job on its own run, as a check-in's does. Strength days already saved stay on their dates. Like a check-in, it
  doesn't stop that night's coach.
- Shared with check-ins: the start check (`plan_overview.read_coach_state`, one read of the active plan and every
  coach job's running flag; `coach_job_refusal` picks the refusal, the plan build's start uses it too) and the worker
  steps (`plan_generation_runs.run_coach_job`: claim, re-check the plan, ask, re-check, save all or nothing, sync,
  finish; each job passes its own prepare, ask, save and conflict steps in `CoachJobSteps`).
- **Cost:** one paid Opus call per pace change, two if the first reply fails the checks.

**`GET /workouts/{id}`** (`backend/workout_detail.py`) reads only. One of her plan's (or her added) planned,
done, missed or skipped runs as `{id, title, date, sessionType, status, skipReason, minutes, distanceKm,
week: {number, total} (null for an added run), canSkip, blocks}`; a replaced, unknown or other user's run, or a
stray run's done one-off, is 404. `blocks` are rebuilt from
`steps_json`, the steps sent to COROS (`step_blocks` in `workout_steps.py`): one per top-level step or repeat
group, an opening and closing single walk as `warmup` / `cooldown`. `canSkip` = planned, today or later, active
plan (or an added run). `why` is its WHY TODAY line, or why the nightly check eased it (**Why a run was eased**).
A strength day's id replies with that day instead: the strength day as on `GET /plan`, plus
`{date, week, minutes, why, canSkip, canMarkDone}` (`minutes` the session's length, `why` its WHY TODAY line,
`canMarkDone` today and the last 7 days).

**`GET /weather/{date}`** (`backend/weather_forecast.py`) is the forecast for her run on that day:
`{date, time, tempC, rainChance, condition}`, `condition` one of `clear`, `partly-cloudy`, `cloudy`, `fog`,
`drizzle`, `rain`, `snow`, `storm`. The hour is her reminder time (`users.reminder_time`, minutes dropped), else
18:00 (the app's default reminder), since runs have no set time. 400 `bad date`; 404 `no forecast` before her
today, from today + 7, or with no user row; 503 `weather unavailable` on any weather-service failure (3s
timeout). The app hides the weather on any non-200.

- **Open-Meteo**: free for non-commercial use (about 10k calls a day), no API key (nothing for the secret),
  hourly rain chance. Only `weather_forecast.py` knows it, so switching services changes one file.
- A fixed Melbourne CBD point (-37.81, 144.96): her location is never asked for, sent or stored. Nothing is
  cached; each screen load calls Open-Meteo once. Temperatures are °C whatever her Units.

**`POST /workouts`** (`backend/ad_hoc_runs.py`) adds her own easy run `{"id", "date", "minutes"}` (`plan_id`
NULL, title `Added run`, one easy heart-rate step), or with `"type": "walk"` a walk (title `Added walk`, one
`Easy walk` step with no heart-rate target, no session type; `type` other than `run` or `walk` is 400). The app
makes the id (a UUID), so a retry is a safe 200 with the same reply `{id, date, title, minutes, distanceKm, type}`;
the same id with another day, length or kind is 409 `id already used for another run`. Minutes 10–120 in steps of
5, else 400. The day runs from `earliestChangeDate` (on `GET /plan`: tomorrow, or the day after from 22:00
Melbourne) to today + 7, and with a plan (active or paused) within its weeks (`firstPlanDay` to `lastPlanDay`),
one live added session a day (a run or a walk), else 409.
Another user's id is 409. A run added before a plan's first day (before this rule) isn't on Plan, but Today
still shows it on its day and it can still be skipped.

**`POST /workouts/{id}/skip`** with `{"reason": "not-up-to-it" | "too-busy" | "injury"}` marks a run `canSkip`
allows as `skipped` with that `skip_reason` and replies with the refreshed `GET /workouts/{id}` body. The same
reason again is a safe 200 that writes nothing. A bad reason or a body that isn't a JSON object is 400; another
user's or an unknown run 404; anything else (done, missed, a past day, a paused or finished plan, a different
reason, or the nightly job saving the run at the same moment) 409 `{"error": "can't skip this run"}`.
A strength day's id skips that day the same way (planned, today or later, active plan; the reason is checked but
not kept) and replies with the refreshed strength day (as on `GET /plan`); otherwise 409
`{"error": "can't skip this strength day"}`.

**`POST /workouts/{id}/done`** (no body) marks her strength day `done`: planned, today or up to 7 days back, active
plan. It replies with the refreshed strength day (as on `GET /plan`); a day already done is a safe 200. A future,
older, skipped day or a paused or finished plan is 409 `{"error": "can't mark this strength day done"}`; a run
(the nightly check saves runs), another user's or an unknown id is 404. The app offers it on Today's strength card and the strength page.

**`GET /insights`** (`backend/insights_summary.py`) reads only, for the Mon–Sun week around today in her time
zone. `{today, consistency, weeklyVolume, easyEffort, recovery, benchmark, shoe}`; a metric without enough data is
`{"dataReady": false}`. `consistency` (needs an active or paused plan): `{done, total, streak, doneInPlan}`, this
week's plan runs with skipped ones left out, planned runs done in a row (skipped and still-planned passed over, a
missed run ends it), and plan runs done so far (1 = her first). `weeklyVolume` (needs a done run before this Monday): `{km, lastWeekKm, deltaPct, weeks}` in km
over every done run, one-offs included; `deltaPct` is null when either week has none. `easyEffort` (needs a run
this week and her heart-rate values; locked, it says why: `{"dataReady": false, "reason": "no_heart_rate"}` without
her values, checked first, else `"no_runs"`): `{pct}`, the share of this week's running time with an average heart rate at
or under her easy band's top (`heart_rate_bands`), over easy-intent runs only (intervals, fartlek, benchmark and runs without a heart rate left
out). `recovery` (needs 3 days with resting HR or HRV in the last 7 of `daily_signals`): `{restHr, hrv, readiness}`,
the latest saved values (HRV is COROS sleep-HRV, rounded; no sleep figure, ADR-010) and `good_to_go` /
`take_it_easy` from `summarise_recovery`, the coach's own rule; `readiness` is null with no data today or
yesterday. `benchmark` (needs a saved
result): `{metres, previousMetres}`, her latest 5-min distance and the one before it (null with one); the app
writes them in metres or yards. `shoe` (needs a current pair, see Shoes):
`{name, km, startDate}`; the app compares `km` with her Settings limit (gold from 85%). `strength`
(`backend/strength_progress.py`; needs a saved GM2 session, locked `"reason": "no_sessions"`): `{sessionsThisWeek,
volumeKgThisWeek, weeks, months, gains, sessionsNeeded, readyExercises}`, kg through `SPEEDIANCE_WEIGHT_TO_KG` only
(never her Units). `weeks` (8 Mon–Sun) and `months` (6) carry `volumeKg` and `sessions` of days with saved sets.
A gain compares an exercise's first session with her best set since (`strength_results.best_set`: heavier, then
more reps), same exercise id only, once it has 3 sessions with counted reps; `sessionsNeeded` is how many more the
closest exercise needs. Top 3 by weight rise share, then reps rise share (bodyweight: reps only).

**`GET /strength/exercises/{id}`** (`strength_progress.read_exercise_history`, read-only): one exercise's history
from her own saved sets, `{id, title, best, points, recent, sessionsNeeded}` (each counted session's best oldest
first; her last 5 sessions newest first, `reps` null when not counted), in kg. An id that isn't a positive whole
number, or one she has never done, is 404 `not found`, never echoed.

**`GET /plan`** (`backend/plan_overview.py`) reads only, for today in her time zone like `GET /today`.

- No active or paused plan: `{"state": "none"}`.
- Otherwise `{goalType, status, pausedOn, today, earliestChangeDate, targetDate, pastTarget, currentWeek,
  firstPlanDay, lastPlanDay, totals, weeks}` (`earliestChangeDate`: the first day a run can be moved to or added on,
  `earliest_change_day`; pause and resume replies carry it too; `firstPlanDay`: the start date, the first day she
  can add a run; `lastPlanDay`: the last week's Sunday,
  `last_plan_day`, the last day she can add a run). `targetDate` is the goal date (null without one); `pastTarget` is true when
  a run that isn't skipped falls after it (e.g. after a resume, which leaves the date alone). `weeks` are
  Mon–Sun from the start date up to the latest run that isn't replaced, so a resumed plan can
  have more weeks than `weeks_total`. Each is `{number, title, phase, deload, days, workoutsDone, workoutsTotal}`; `title` is
  the saved week name (`plan_weeks`), else a label of its phase, else null (and null past `weeks_total`).
- `days`: 7 × `{id, date, kind, title, minutes, distanceKm, status}` (`id`: the workout's, null on a rest day). `kind` is the run's type or
  `rest`. `status`: `done`, else `onhold` (paused, from `pausedOn` on), else `skipped` (missed
  or skipped), else `today` or `upcoming`. `distanceKm` is the recorded one, only when done.
  Each day also has `strength`: null, or her strength day `{id, title, status, exercises}` (same
  statuses, plus `past` for a past day still planned; `exercises` is the coach's speediance-cli list, empty
  until written; on Plan, `canMarkDone` is true on a `past` day from the last 7 days of an active plan).
  `GET /today` has today's
  (to do or done; null once skipped and while paused). The totals stay runs only.
  `extras`: runs outside the plan that day (added ones still planned or done, stray runs saved done) as
  `{id, title, minutes, distanceKm, status: done | today | upcoming}`; skipped and missed ones are left out.
  `dot` (with `dotFor`) is the day's dot on Today's week strip by `GET /today`'s rule (`plan_overview.day_dot`: `done`, `today`,
  `scheduled` or null; null on every day while paused); a mid-week week 1 has dots only on the days it lists
  (from `firstPlanDay`). Each week also has `workoutsDone/workoutsTotal`, its plan runs done and planned that
  Mon–Sun (`week_run_counts`, as `GET /today`'s `week`; two runs on one date count twice, `extras` never).
- `totals` cover the whole plan, never `extras`: `weeksDone/weeksTotal`, `sessionsDone/sessionsTotal` and
  `minutesDone/minutesPlanned` over runs that aren't replaced (done minutes are the actuals).

**`POST /workouts/{id}/reschedule`** (`backend/workout_reschedule.py`) with `{"date": "YYYY-MM-DD"}` moves one of
her planned runs to another day of its Mon–Sun plan week; a planned run already there swaps days with it. No AI.

- Every resulting date must be on or after the earliest change day (`earliest_change_day` in `plan_pause.py`, shared
  with resume and added runs): tomorrow, or the day after from 22:00 Melbourne, because the watch catches up at the nightly sync.
- 409 `{"error": "can't move this run"}`: a done, missed or skipped run, one dated before today, a paused plan, a
  target before the earliest change day or in another week, a target holding a done, missed or skipped run, or a
  swap that would put a run before the earliest change day. 400 for a bad body or date (never echoed), 404 for an
  unknown, other user's or replaced run (so a retry after a move is 404).
- The week's rules are checked in plain code (`check_reschedule`: one session a date, one hard session a week,
  never three run days in a row (across the week's edges too), "the leg-day rule" in AGENTS.md, the weekly
  split).
  A move that newly breaks one is 409 `{"error": "breaks the week's rules", "rule": code}` and saves nothing.
- Saved like every plan change: old rows `replaced`, copies on the new dates under one `app_edit` / `reschedule`
  adjustment, all or nothing (`replace_all_or_fail`): if the nightly check saved a run meanwhile, the batch rolls
  back and the reply is 409 `{"error": "run changed"}`.
- 200: `watchUpdate` (`tonight`, or `tomorrow_night` from 22:00 Melbourne) and
  `stillOnWatch` (the day the watch still shows a moved run on, when it was synced and that day is before the
  earliest change day; else null).

**`POST /workouts/{id}/feedback`** (`backend/workout_feedback.py`) saves how one of her done runs felt.

- Body: `{"effortRating": "very_light" | "light" | "moderate" | "hard" | "max_effort", "note"?: text or null,
  "hurts"?: true or false}` (the COROS watch's five steps, saved as `workouts.effort_rating`). Older apps send
  `{"felt": "easy" | "just_right" | "hard", …}` instead: Light, Moderate, Hard, except that a saved rating with that
  nearest old one is kept (Max Effort stays when an older app re-saves `hard` with a note). `feedback.felt` gets the
  nearest old rating (Very Light and Light: easy; Moderate: just right; Hard and Max Effort: hard) until a later card
  removes it. The note is trimmed (blank is stored as null) and holds at most 500 characters.
- 200 `{effortRating, felt, note, nextUp}` (`felt` the nearest old rating). `nextUp` = `{date, title, minutes}` for her first live planned run
  of the active plan after today, or null. Saving again overwrites the rating and note (one row per run).
- `hurts` true ("Something hurts") saves when she said it (`feedback.hurts_at`, migration 0035; said again: the later
  time), false clears it, left out keeps it (older apps). The nightly check eases the next 3 days (**Easing** above):
  a report before 22:00 that same night, a later one the next night, a day later.
- 400 `bad request body` (not an object, no rating, an unknown `effortRating` or `felt`, a `hurts` that isn't true or false, a note that isn't text or is too
  long), 404 `not found` (unknown or someone else's run), 409 `workout not done`. No error writes a row
  or echoes the note.
- The nightly coach's input carries the last 7 days of ratings, notes and `hurts` (`recent_feedback`, one-offs
  included; `effort_rating`). Hard or Max Effort is a reason to hold back; Very Light or Light alone never makes the
  plan harder. Activities (the list and a run's page) carry `effortRating` and `felt` the same way.

## Plan generation

Asks Claude for a new multi-week plan for the goal in `backend/config.yaml`
and prints it week by week. Copy `config.example.yaml` to `config.yaml` first:
it's gitignored and never ships in the Lambda zip, because it holds age and
health conditions. Those go to Claude only, and are never printed. Bad settings
are refused before the paid call. The plan starts on `start_date` (the app: onboarding's `goal.startDate`), from the
earliest change day an hour from now (tomorrow, or the day after from 21:00 Melbourne) up to 27 days after it; a day
that's become too early moves up to the earliest, one past that is refused. Without one it starts on the first Monday
from the earliest day (the Monday after next when built from 21:00 on a Sunday). Weeks stay Monday to Sunday:
`plans.start_date` is week 1's Monday and `plans.first_day` her first day (migration 0031; null: the Monday). A
mid-week start makes week 1 short, with its share of the split (`weekly_split.first_week_split`: runs scaled to its
days, at least one, a rest day left, strength trimmed first), and week 2 rises from week 1 as a full week (its runs
plus each missing run at its shortest run's whole running minutes). Plan lists only her days of week 1; added and
moved runs, the coach and new strength days never land before the first day (a strength-days change gives week 1
only its share); a pause before it shifts runs from it; a pace change before a mid-week start or in its week 1
re-plans from week 2, rising from week 1 as a full week (`full_week_minutes`). The goal-date estimate counts a short week 1 as a full
week (a guide only). `check_new_plan` works week 1's share out from the goal's first day (its stored
`first_week_split` is for the prompt only); run moves (`week_rules`, app and nightly) hold week 1 to that share; a
hold week and a check-in's restart weeks count a short week 1's total as a full week (`is_short_week_1`), their
longest-run caps as planned.
With no `target_date` it runs 10 weeks (5K), 12 (10K) or 8 (habit) from week 1's Monday, at most 26.
`progression` (`habit`, `balanced`, the default, or `goal_date`) sets how fast it ramps: how much a week and a single
run may grow, and how often a deload comes (limits and why: `docs/running-plan-research.md`), and `max_run_min` caps every run (blank: no
cap; whole 20–180). Both are checked in code (`check_new_plan`) and saved on `plans` (migration 0025; older plans
read as balanced with no cap). The app sends them from onboarding step 3.
`--dry-run` writes nothing (no database, no COROS) and needs only
the new-plan coach's key (`CLAUDE_API_KEY`). It can try another coach for that run only, the task table untouched:
`--provider <name> --model <model>`, or `--model <model>` alone for the table's provider (see "The coach's AI
provider").

Without `--dry-run` it saves the checked plan and its runs in one transaction
(`plans.rationale`; each run's `why_today`, `session_type` and watch steps from
`workout_steps.py`, with her own heart-rate bands: see "Heart-rate values"), then the calendar sync puts tomorrow plus 6 days
on COROS; the nightly check adds the rest night by night. Strength days are saved
in the same transaction as `workouts` rows of type `strength`, each with its
focus in `session_type` (`plan_validation.strength_focus`: `upper_core` when the title says upper or
core, else `legs`; a full-body day is `legs` with a title that says so, `strength_kind`). Then the strength coach is
asked once per kind the plan uses
(one paid call each, two on a retry) and its GM2 workout, in speediance-cli's plan
format, goes in `steps_json` on every day of that kind. In the app's build the
strength calls get what's left of the plan call's 540 s (`CLIENT_TIMEOUT_S`; none
starts with under 90 s left), so the build stays inside its 900 s Lambda. A failed
strength call leaves those days with `steps_json` NULL and doesn't fail the plan (the
nightly check fails the night before such a day; refill with `--strength-only`, see
"Strength day without exercises"); it needs her exercise shortlist
(`python -m backend.exercise_catalog --user-id <user id>`). Plan and Today show them, and the nightly
check sends tomorrow's to the GM2 (see "Nightly push to the GM2"). It refuses before the paid call when a plan already
exists (active or paused) or an old plan still has planned runs or strength days
from the start date on. First, an active plan that's over (its target date passed and no run (the plan's or one she added), added walk or strength day
planned from today on; `finish_past_plan`) is marked `finished`, so it doesn't block the next goal; the nightly
check does the same each night after saving the day's results. A paused plan is never finished. The plan's strength workouts ignore that day's recovery and
cycle, so a build on a bad day doesn't ease every strength day. If the sync fails the plan stays saved: rerun `python -m backend.calendar_sync --user-id <user id>`.
The app's build syncs from the plan's first day when it finished past it (asked late Sunday, built after midnight).

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --dry-run
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --user-id <user id>
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --strength-only --user-id <user id>
```

### Heart-rate values (`workout_steps.py`)

Each person's watch bands and the coach's bpm targets come from her own `users.lthr_bpm` and `users.max_hr_bpm`
(migration 0023 saved Jas's: 153 and 169). Bands (`heart_rate_bands`): walk 59–78.5% of LTHR, easy run
65.5–88%, steady 88–97%, hard 97% of LTHR to 96% of max HR (at least 3 bpm above its low, for a max HR barely
above LTHR; every band's low stays under its high, and under her max HR); Jas's are walk 90–120, easy run 100–135, steady
135–148, hard 148–162. The coach gets them as `heart_rate` (plan build, nightly, check-in). Without both values
her watch steps carry no heart-rate target (time or distance only, COROS intensity type 0), the coach writes
effort targets ("easy, conversational") and Insights' Easy effort card stays locked. Runs already saved keep their
steps: new values reach runs built after (a new plan, the coach's changes, added runs).

She sets them in the app: onboarding step 1 (two optional boxes, sent with the build's `profile` as `lthrBpm` and
`maxHrBpm` only when both are filled and valid; left out, saved values stay) or Settings → Heart rate (`PATCH /me`,
both null clears them back to effort targets). The server takes them only as a pair: whole bpm, LTHR 100–220, max HR
120–230, max above LTHR (`workout_steps.valid_heart_rate_pair`, the database's own rules; the app's hints use the
same numbers in `src/state/heartRate.ts`); anything else is a 400 with fixed text, never echoing the values, and
nothing logs them. A change doesn't rewrite runs already on her plan.

As a fallback, to set or change someone's values by hand, in the Turso shell (`turso db shell cadence`), with their
`users.id` (`SELECT id FROM users WHERE lower(email) = lower('<their email>');`). One row only, never without the
`WHERE`; the database refuses an LTHR outside 100–220, a max HR outside 120–230, or a max HR not above LTHR:

```sql
UPDATE users SET lthr_bpm = <lthr>, max_hr_bpm = <max hr> WHERE id = '<their user id>';
```

**Cost:** one paid Claude Opus call per run, likely under US$1; two if the
first reply fails the checks below.

Code counts the weeks (`weeks_between`); Claude follows
`prompts/coaching_rules.md` (shared by every Claude call) plus
`prompts/plan_generation.md` (the running plan) and
`prompts/strength_plan.md` (where strength days go), both in the one call so the days fit together, and replies in the shape `NEW_PLAN_JSON_SCHEMA`
(`workout_planner.py`) sets. Days not listed are rest days. About every 4 weeks
one run is a `benchmark` ("5-min benchmark": one steady 5-minute step), marked ★ in the preview.

### App plan generation

The app starts a plan with `POST /plan/generate`. Claude takes minutes and the
HTTP API answers within 30 seconds, so the API saves her answers on her
profile (age, weight, height, sex, `running_background`, `runs_per_week_now`,
`injuries_json`), records a `plan_generation_runs` row and starts the
`cadence-plan-generation` Lambda (same zip, `backend.handler.plan_generation_handler`)
without waiting, sending only the run id. That Lambda runs the command's steps
(`run_generation`), saving each on the row for `GET /plan/generate`: `analysing`
(refuse a clash), `paces` (Claude), `scheduling` (save), then `done` as soon as
the plan is saved, so the app opens Today without waiting for COROS. After `done`
it syncs COROS (a failure prints its type only and the build stays `done`: the
nightly check adds the week), then asks the strength coach for every focus at the same time (each
call waits at most what's left of the plan call's 540 s), so neither step can fail
the build. The sync's result is marked on the row (`watch_synced` 1 or 0, NULL
while still to come); until then, at most 16 minutes from the build's start,
`GET /today` and `/me` say `watchSyncPending`, and Today and Settings show
"Your runs are on their way to your COROS watch…" in place of the never-synced and stale warnings.
The command (`main`) keeps its
order: save, sync, then strength. Her goal date (`goal.targetDate`) is optional: from the plan's
start up to 26 weeks on, else the goal's default length. The app sends no health conditions.

Each step prints a timing line, `<label>: <step> <whole seconds> s<detail>`:
`checks and COROS read`, `plan call`, `save`, `done after` (from the claim),
`COROS sync`, `<focus> strength call` and `total` (the command prints the plan
call, save and sync lines too). A coach call names who answered and its tokens, e.g.
`plan call 95 s (claude claude-opus-5-5, tokens in/out 4200/1900)` (a missing key: `(missing CLAUDE_API_KEY)`), and
one that didn't pass on its first try adds its tries, e.g.
`plan call 310 s (claude claude-opus-5-5, tokens in/out 8400/3800) (tries: 170 s invalid: run_cap, weekly_volume; 140 s ok)`:
outcomes (`ok`, `malformed`, `invalid`, or the call's failed status) and rule labels
(`plan_validation.new_plan_problems_by_rule`) only, never the request, the reply, a
problem's text, the goal or any health data. To see where a build's time went, read
the `/aws/lambda/cadence-plan-generation` log group in CloudWatch around the build
(`aws logs tail /aws/lambda/cadence-plan-generation --since 1h`).

#### Replacing her plan (`plan_cleanup.py`)

A build is refused (409 `plan exists`) while she has an active or paused plan,
unless the request says `goal.replacePlan: true` (exactly true: older apps never
replace by accident). Then the API stores that plan's id and status in the run's
`goal_json` (never sent to Claude) and the old plan runs on until the new one is
saved. The save is one batch: a guard that fails it if the old plan is no longer
current with that status (paused, resumed, finished, replaced meanwhile), then
`retire_or_remove_statements`, then the new plan's rows. Each statement checks for
a done session inside the transaction:

- **A done session** (a done run with its `plan_id`, or a done strength day): kept,
  retired. The plan and its planned runs and strength days become `replaced`, and so do
  its skipped ones from the new plan's first day (a missed or skipped day holds a day
  only while its plan is active or paused); done, missed and earlier skipped rows,
  ratings, notes, week names and adjustments stay.
- **None**: removed with every row that belongs to it (feedback, strength pushes,
  strength days, pace changes, workouts of any status, check-ins, adjustments, week
  names, its builds, the plan). Added runs (`plan_id` NULL) are never touched. Its GM2
  sends stay in `strength_push_history`, so a new plan's day on a date it sent goes as
  the next version (or `already sent`), never a second v1.

A run done today isn't a done session until the hourly results check or the 22:00 check saves it: a replace
before that can remove the old plan, and that night's check saves today's run
as a run outside the plan. If the old plan changed meanwhile, nothing is saved, the
run ends `failed` (the app's usual "Nothing was changed" screen) and only the log
says `failed (the current plan changed while building)`. A plan `finish_past_plan`
ends at the build's check is left finished and the build goes on as a normal one.
The build's own sync after the save takes the old runs off the watch; a GM2 workout
already sent stays on the machine. The command (`python -m backend.plan_generation`)
still refuses with a current plan.

Old plans she never trained on, from before this or left finished, are removed with
the same statements:

```sh
python -m backend.plan_cleanup --user-id <id>          # lists her replaced/finished plans with nothing done
python -m backend.plan_cleanup --user-id <id> --apply  # removes them (one batch each; safe to rerun)
```

It prints dates, statuses and counts only.

#### Goal-date estimate (`goal_date_estimate.py`)

`POST /plan/estimate` takes the build's body (`profile` optional) and replies
`{startDate, latestTargetDate, readyBy, fits, weeksLate, faster}`, so onboarding can say "at this pace you'd be
ready around …" before the build. Plain code, no Claude, nothing written, no plan or logins needed. A guide only:
week by week from her starting weekly running minutes to the goal's, at the pace's weekly rise
(`plan_validation.weekly_rise_limit_s`), with a deload every `DELOAD_EVERY` weeks adding nothing, and until the goal run is within the single-run limit; the week after a deload rebounds (`rebound_baselines`). The goal week counts as one more.
`readyBy` is that week's Sunday, null past 26 weeks; `faster` is the next quicker pace that's ready sooner. The
starting and goal minutes are guesses in the constants block at the top of the file (`START_RUN_MIN`,
`START_RUN_MIN_PER_CURRENT_RUN`); the goal's come from her own easy pace (`goal_run.py`): tune them against a real build. The run cap isn't modelled.

- **One at a time, never retried:** a unique index allows one running build per
  user, the API refuses (409) when a plan exists, and Lambda's async retries are
  off. A start Lambda can't deliver within 60 seconds is dropped.
- **Stale rule:** a build still running after 16 minutes (the Lambda stops at 15)
  shows `failed`, and the worker asks nothing for one. The SDK's own retries
  are off (`max_retries=0`), so a build makes at most two 540s calls, which can
  still use up the 900s limit; `save_plan`'s single batch means
  nothing is half-saved. A saved plan never shows `failed`: the strength calls
  come after the COROS sync and `done`, so a timeout there only leaves strength
  days without exercises.
- **Near 22:00:** a build finishing then can sync COROS at the same time as the
  nightly check.
- **Cost:** one paid Opus call per build, two if the first reply fails the checks,
  plus one strength call per kind the plan's strength days use (two on a retry).
- The goal (age, injuries) is kept in the run row for the worker only: never in
  a reply, a log or the async payload.

### Reply checks

`plan_validation.py` checks every new plan and adjustment before anything can
use it: the shape first (status `malformed`, like bad JSON), then the coaching
rules (status `invalid`). New plan: dates inside the plan and in the right week,
every run has watch steps (blocks repeated at least once, steps over 0 seconds),
one workout a date, exactly `run_days` runs a week (at most, in a part week at
the end) and at most `strength_days` strength days, never three runs in a row,
at most one interval or fartlek a week, "the leg-day rule" in
AGENTS.md (a strength title without upper or core, or with full body, is a leg day; every leg workout is written
light), leg days a day apart, at most 2 a week and one wherever a week has room, no back-to-back runs on up to 3 runs a week, and the progression's limits on each
week, each run and deload weeks (`docs/running-plan-research.md`; the week after a deload may climb back). Adjustment:
dates from tomorrow to today + 7, each change fits its action and the coming
week, every added or changed run has watch steps (as a new plan), only today's missed or skipped workouts can be moved
from today, no strength adds,
and the week after the changes (counting this plan week so far, today's
moved run, and the planned runs past the changes' last day through the end of
that day's plan week) causes no new break of one workout a date, the interval/fartlek
limit, the weekly split, three runs in a row or leg strength next to a run, and never adds running
time (a minute allowed for rounding: the plan already rises at its progression's rate, so a change on top could take a
week past it); an added or changed run stays within the plan's run cap and, on a habit plan, no longer than its
plan week's longest run (total and running minutes): Per plan week, a change never makes the week's planned running time larger than it was planned, except that today's missed or skipped run may move to another day in its own plan week (its minutes were already that week's). Moving it into a later plan week counts as added time for that week. Running minutes = minutes of run steps only (walks excluded), measured from saved steps for planned runs (`run_min`) and from blocks for the coach's runs, exactly as the new plan's progression rule does. Every coach-change rule that limits time limits running minutes as well as total minutes. Each problem names its break (a
leg day and the run beside it, a date and its count, a week and its count of hard
sessions, three run dates), so a break the week already had never hides another of the
same kind (common after a resume: runs shift, strength days don't); the app's run move
(`check_reschedule`) compares them the same way. Every cross-day rule
sees `RULE_REACH_DAYS` (2, for three runs in a row, and for a leg day with a run two days
apart either side) either side
of the days a reply may change, on both edges: the 2 days before tomorrow (today
and yesterday; on a check-in, which runs during the day, today's planned or done
runs and today's COROS runs from outside a Cadence entry, which the 22:00 check
hasn't saved yet), the 2 days after the last changeable day even when it ends a plan week (a
Sunday review, a Sunday check-in, tonight's eased days past the coming 7), the runs and
leg days either side of a check-in's restart weeks, and for a new plan her done
runs, added runs and done leg day just before its first day
(`held_before_start`, read at build time, plus today's COROS runs when today is
one of those days). A failed read of today's COROS runs goes on without them and
prints one line: a COROS blip doesn't block a check-in or a build. A failing reply is
sent back to Claude once with its problems; if it fails again the result is
`ok: False` with `problems` and no plan: the preview prints them, and the
nightly check fails the night (see Nightly check). The nightly adjustment and
check-in calls wait at most 240 s each, a call and its retry share 300 s, and the SDK never retries, so the calls
plus the COROS sync and GM2 push fit in the 900s Lambda. A timeout, 429, 5xx or
connection error is an `api_error` (no retry): the night still syncs the
unchanged week and fails, so the failure email says why.

## The coach's AI provider

Every coach task (new plan, nightly review, check-in, pace change, strength workout) is asked through
`coach_calls.py`: it builds the prompts, fences her data as untrusted, checks the reply against our own format and
rules, sends one retry, and owns the time limits (`CLIENT_TIMEOUT_S`, `COACH_CALL_TIMEOUT_S`, `COACH_CALLS_BUDGET_S`,
`MIN_RETRY_S`) and each try's timing. A provider only sends the request and returns the text, token counts and a
status. Which provider and model answer each task is one line each in `COACH_TASKS`
(`workout_planners/__init__.py`): change a line to move that task; the others stay. All start on Claude Opus 5.5 at
medium effort. Logs name the provider, model and token counts, never the prompt, the reply or health data. A missing
key fails only the tasks on that provider, as `api_error` naming the key (`missing <KEY>`).

### Adding a provider

1. One file, `workout_planners/<name>.py`, with `make_provider(model, api_key, client=None)` returning an object
   whose `send(request)` sends a neutral request (`system`, `messages`, `schema`, `max_tokens`, `timeout` when
   set) and returns `(status, text, usage, error_type)`: status `None` with the text, else `refusal` or
   `max_tokens`; usage `{input_tokens, output_tokens}`. Let an SDK error raise: the shared code reports it as an
   `api_error`. Import its SDK inside the function (the app server's
   start stays quick), turn SDK retries off, and keep its own settings there. It may adapt the format it sends
   (a provider may refuse a large schema); our checks still judge the reply against the full one.
2. One `PROVIDERS` line in `workout_planners/__init__.py`: name → (module, key name).
3. Its key (`<SERVICE>_API_KEY`) in `.env.example` and the SSM secret; its package in `requirements.txt` here (the
   Lambda zip installs it from there, as it does `anthropic`).
4. Try it with a dry run (`plan_generation --dry-run --provider <name> --model <model>`) before moving a task.

## Plan adjustment preview

Asks Claude whether tonight's plan needs changing for eleven fixed example nights
(`normal`, `missed_run`, `period_soon`, `low_recovery`, `sunday_review`,
`skipped_too_busy`, `skipped_not_up_to_it`, `skipped_injury`,
`missed_hard_friday`, `period_soon_low_hrv`,
`low_sleep_hrv_two_nights`) and
prints each decision: no change, or each change with its WHY TODAY reason.
**Read-only:** no database, no COROS. Needs only `CLAUDE_API_KEY`. The nightly
check asks the same prompt with real data on Sundays only (see Nightly check);
most example nights fall on other days, each testing one prompt rule a Sunday review
can meet, not a night the check would ask. The example nights' cycle data is made up: the real nightly check sends her summary from
logged period starts (`cycle`, never dates).

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_adjustment all
```

Give one night's name instead of `all` to run just that one; with no name it
lists them and calls nothing. **Cost:** one paid Claude Opus call per night,
two if the first reply fails the checks, so `all` is eleven to twenty-two.

Claude follows `prompts/coaching_rules.md` plus `prompts/nightly_adjustment.md`
and replies in the shape `ADJUSTMENT_JSON_SCHEMA` (`workout_planner.py`) sets;
the reply passes the same checks (see Reply checks). Add a night as one entry in `example_situations` (`plan_adjustment.py`).

## COROS official server: not used

COROS's official MCP server (`mcp.coros.com`) answers in prose, not data, so
Cadence doesn't use it and its sign-in code was removed. All COROS reads and
writes go through coros-mcp. See ADR-010 (decision records live in Jas's Obsidian vault, `projects/cadence/adr/`).

## Add and remove runs (`coros_client.py`)

Writes go through coros-mcp's web login (never the mobile one). `CorosSession(creds)`
(her stored login, from `user_credentials`) signs in once for all its calls; the calendar
sync uses one per run (the nightly check passes it its own, so both share one sign-in):

- `schedule_run(day, name, steps)` adds a run (a heart-rate run when its steps carry heart-rate targets,
  else one with no target) named `Cadence · <name>` on `day` and returns `{date, name, planned_min}`. If that
  name is already on that day, it returns it without writing, so a rerun never
  adds a second copy. Two copies after one add raise `CorosWriteError`.
- `remove_scheduled_workout(day, name)` removes every `Cadence · <name>` on
  `day` and returns how many; `list_cadence_workouts(first_day, last_day)` lists
  Cadence's entries. Both match by name whatever the entry's type, so strength
  workouts put on COROS before strength moved to the GM2 are still found and
  removed. Workouts without the `Cadence · ` prefix (Runna's, her own) are
  never matched.

On Lambda, coros-mcp keeps its tokens under `/tmp`.

**Manual check (Mac, once):** schedule a test run 14+ days ahead twice, check
COROS shows one entry, remove it, and check the calendar is clean.

## Sync the plan to COROS (`calendar_sync.py`)

`sync_calendar(database, creds, user_id, today, dry_run=False, *, coros=None, now=None)` makes COROS's
`Cadence · ` entries for tomorrow plus 6 days (Melbourne) match the `workouts` rows
with status `planned` (of an active plan, or ad-hoc runs; a paused plan's runs only
after it's resumed). Runna's and her own entries are never listed or removed.

- **Last sync:** a finished real sync, even one with nothing to change, saves `now` (default: the current
  UTC time) in `users.coros_synced_at`, stamped last. Each entry's `coros_name` is saved as soon as it's on the watch
  (kept ones before any write, added ones right after each add), so a sync that fails part-way keeps the names it
  already wrote. A dry run or a failed COROS write leaves `coros_synced_at` alone. The app warns once it's over 26 hours old.
- **Names:** `Cadence · <title> · <N> min`, N = total step minutes rounded to whole minutes, e.g.
  `Cadence · Easy run · 30 min`. Saved in `workouts.coros_name` once synced, and
  matched by (date, name).
- **Changed steps under the same name** (new heart-rate targets, a cut under 30 s, a step swapped for one of the
  same length): each add records the fingerprint of the steps it sent in `watch_entries` (date, name, hash). An
  entry whose planned steps hash differently, or that has no record, is removed and added again. A sync prunes
  records before tomorrow.
- **Order:** removals first, then adds. Copies of a planned run are all removed and
  one is added back. A second run right after writes nothing.
- **`steps_json`** holds the coros-mcp step list
  `[{"name", "duration_minutes", "intensity_low", "intensity_high"}]` (heart rate,
  bpm, from her own values; with no heart-rate values saved, steps have neither `intensity_low` nor
  `intensity_high`), plus repeat groups `{"repeat": n, "steps": [...]}` for walk-runs and
  intervals (counted n times in the name's minutes). The planner card must write it. A planned run with no usable steps is
  skipped, and its entry (if already synced) stays.
- **Errors** stop the run; the writes already done are correct, and a rerun finishes.

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.calendar_sync --user-id <user id> --dry-run
```

`--user-id` picks the user (default: the only one; needed with more than one). The first line says which
database it used (`local` or `turso`). **Check it in the dry run:** if it's `local`
while you meant Turso (Turso keys missing), it stops with `COROS credentials missing` (the local
database holds no stored login) before reading COROS.

**Manual check:** done once (CAD-15) with a made-up user and run; don't repeat it: a real sync for a test user
would remove that person's real Cadence entries from the watch (each sync owns every `Cadence · ` entry). To check a
person's sync now, run the dry run above with their `--user-id` against Turso and compare the `would add` /
`would remove` lines (or `nothing to change`) with their Plan screen's next 7 days.

## Fill in older runs' start times and splits (`activity_details_backfill.py`)

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.activity_details_backfill --user-id <user id> [--dry-run]
```

A one-off for runs saved before the nightly check saved start times and splits. For every `completed`
run with a COROS activity id it reads COROS (web login, reads only) and fills an empty
`actual_started_at`, and `actual_splits_json` where COROS has lap data. Saved values are never
overwritten, so it's safe to rerun: a second run writes nothing. A run COROS doesn't list on its
saved date stays empty and is counted. It prints counts only; `--dry-run` prints them and saves nothing.

## The 5-min benchmark's result (`benchmark_results.py`)

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.benchmark_results --date YYYY-MM-DD --user-id <user id> [--dry-run]
```

The nightly check saves a completed benchmark's 5-minute distance in `workouts.benchmark_distance_metres`
(whole metres) when its laps match the planned steps exactly; otherwise nothing is saved, and a
value saved before is kept. This command does the same for one date: for every `completed` run with a
COROS activity id it prints the lap layout (each lap group's type, lap count, field names, and
which laps last 5 minutes; never distances, heart rates or paces), then saves a benchmark's result
(`--dry-run`: prints only). Other runs end with `not a benchmark: nothing saved`. COROS is only
read, through the web login. Use it to check a real benchmark's lap layout, and to save a day again
after the rule is fixed.

## Watch effort ratings (`watch_effort_ratings.py`)

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.watch_effort_ratings --check --date YYYY-MM-DD [--days N] --user-id <user id>
```

The nightly check (after the day's results, before the coach) and the hourly results check (for the runs it just
marked done) save the watch's effort rating (`sportFeelInfo.feelType` in COROS's activity detail) in
`workouts.effort_rating`, on done runs of the last 3 days (today included, so a late watch sync is caught). Numbers,
lightest first: 1 `very_light`, 2 `light`, 3 `moderate`, 4 `hard`, 5 `max_effort`. 2 and 3 are confirmed on her runs;
1, 4 and 5 follow from the order (manual check open). 0 is not rated (seen on an unrated walk), and 0, a missing or
an unknown number saves nothing. It fills an empty rating only: her own is never overwritten, and the note and
Something hurts are never touched. Walks get none. A failed read is counted and never fails the night; lines hold
counts only. The command is by hand on the Mac only and reads COROS only: each done run's date, name, minutes and raw
`feelType`, never a rating word (the one place the raw number is shown).

## Pause and resume (`plan_pause.py`)

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_pause --user-id <user id> pause [--back YYYY-MM-DD]
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_pause --user-id <user id> resume [--from YYYY-MM-DD]
```

`--user-id ID` goes before `pause`/`resume` (default: the only user). No AI is called.

- **Pause** (from today, Melbourne): the active plan becomes `paused` with `paused_on` =
  today. It prints the week (counted from `start_date`, so earlier pauses count too) and
  the runs done, then syncs COROS: Cadence entries from tomorrow on are removed. Today's
  entry stays, and today's run isn't checked tonight (even if done): it moves with the
  rest on resume.
- **Return date** (`--back`, the first day back, tomorrow or later): stored as
  `paused_until` = the day before, and printed as `, back on <date>`. The nightly check
  resumes the plan on the night before the return date, the same way as `resume --from`
  that date. If you pause after 22:00 with tomorrow as the return date, it resumes a day
  later. Without `--back` the plan stays paused until you run `resume`, which also clears
  a return date.
- **Resume** (`--from` defaults to tomorrow; today or earlier is refused, as the run would
  be missed tonight without being on the watch): every `planned` run of the plan dated on
  or after `paused_on` moves later by the plan days paused (resume day − the later of `paused_on`
  and her first day): days off before the plan starts don't count, and a pause that ends before
  it starts moves nothing (the plan is active again with its `pause` row). A mid-week start
  (`first_day` after `start_date`) paused before its first day moves `first_day` to the resume
  day and `start_date` to that day's Monday, in the same save, so week 1 (its short share,
  `firstPlanDay`, the added-run limits) is the week the moved runs are in. Keeping `start_date`
  would leave week 1 empty and hold it to the short share while the runs' real week got the full
  split. A Monday start keeps both.
  Replace, don't edit: old rows become `replaced`, new rows carry one `pause` adjustment
  (`used_ai` 0). Weekdays shift with the move; rounding up to whole weeks would keep them
  but could start on a rest day. The plan is `active` again, and COROS is synced. All or
  nothing: it saves only while the plan is still paused from the day it read, so the app and the
  nightly check resuming at once move the runs once (the second saves nothing). Done,
  skipped and missed rows never move. If the last run now falls after the plan's
  `target_date`, it prints `warning: the plan now ends after its target date`.
- **COROS write failed** after a pause or resume: the database is already right; rerun
  `python -m backend.calendar_sync --user-id <user id>`.
- The streak isn't stored here: completed runs stay as `completed` rows for the app to count.
