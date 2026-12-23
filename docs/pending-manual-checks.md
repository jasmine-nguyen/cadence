# Pending manual checks

Checks to try by hand on the real data once the app has a saved plan. Tick each one off, and note anything that's wrong.

## Before you start

- [ ] A plan is saved in the real (Turso) database, with a workout planned for the day you test.
- [ ] Your watch has synced in the COROS app. A run doesn't show up for Cadence until COROS has it (on 22 Nov, yesterday's run was missing until a sync).
- [ ] Run commands from the main checkout (`~/src/cadence`), where the `.env` with the Turso keys and `CADENCE_CREDS_KEY` lives (COROS and Speediance logins are stored per person, not in `.env`). A worktree has no `.env`, so it quietly uses an empty local database.

Command for every check (`<her user id>` is her id from the `users` table; every command needs it now there's more than one user):

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.nightly --user-id <her user id>
```

It's a real night: it saves today's results (a run not yet done counts as missed) and can call the coach. Run it, and every `backend.nightly` command below without `--practice`, only after 22:00 Melbourne.

## Save each night's results (CAD-58, PR #36)

https://github.com/jasmine-nguyen/cadence/pull/36

1. [ ] **A planned run is saved as done.** On a day you finish a run you started from Cadence's calendar entry on the watch, run the command.
   - The output starts with `database: turso`.
   - It ends with `saved: 1 done, 0 missed, 0 unplanned run(s)`, before the planner line.
   - That day's workout reads `done` in the database, with the same time, distance and average heart rate as the COROS app.
2. [ ] **Running it twice changes nothing.** Run the command again the same evening.
   - No error.
   - The workout's saved values are the same.
   - The last line (planner needed or not) is the same.
3. [ ] **A run started from Runna's entry doesn't count.** On a day you start the run from Runna's calendar entry, not Cadence's:
   - Cadence's workout is saved `missed`.
   - The run shows as an `extra` line and is saved as a done one-off workout (no plan).
   - That's expected until Runna is disconnected.

## Login and the app's server (CAD-35)

After the release, follow "App server → First time" in `backend/README.md`.

1. [ ] **Create the account.** `admin-create-user` then `admin-set-user-password --permanent` (README step 3) succeed.
2. [ ] **Log in.** `initiate-auth --auth-flow USER_PASSWORD_AUTH` returns an ID token.
3. [ ] **Your profile.** `curl` the `me` address with the ID token: 200 and your profile (your email, `Australia/Melbourne`, `km`).
4. [ ] **No login.** The same `curl` without the `Authorization` header gives 401.

## Auth screens (CAD-11)

The login uses secure storage (a native add-on), so test on a new TestFlight build, not an old one.

1. [ ] **Wrong password.** Log in with your email and a wrong password: the password field turns red with "Incorrect email or password. Try again."
2. [ ] **Real login.** Log in with your real password: Today opens, and Settings shows your email.
3. [ ] **Stay logged in.** Close the app fully and reopen it: it opens on Today, not Login.
4. [ ] **Offline start.** Turn on airplane mode, close and reopen the app: still on Today, not Login.
5. [ ] **Sign out.** Settings → Sign out: back on Login. Close and reopen: still on Login.
6. ~~**A stranger.**~~ Covered by Open sign-up and usage limits (CAD-150) check 2.
7. ~~**Create account.**~~ Covered by Open sign-up and usage limits (CAD-150) check 2.
8. [ ] **Wrong code.** On Login type your email, tap "Forgot password?", enter six wrong digits and a new password and tap Verify: "That code isn't right. Check the email and try again." in red under the boxes. "Resend now" can't be tapped until the countdown reaches 0:00.
9. ~~**A stranger signs up.**~~ Covered by Open sign-up and usage limits (CAD-150) check 2.
10. [ ] **Unconfirmed account.** With a throwaway email (CAD-150 check 2, same clean-up), sign up, go back without entering the code, then log in with it: a new code is emailed and the code screen opens.
11. [ ] **Forgot password.** On Login type your email, tap "Forgot password?": the code screen shows a "New password" field. Enter the emailed code and a new password: Today opens.

## Pause and resume (CAD-34, PR #43)

https://github.com/jasmine-nguyen/cadence/pull/43

Needs a saved plan with upcoming runs. Commands from the main checkout:

1. [ ] **Pause.** Run `.venv/bin/python -m backend.plan_pause --user-id <her user id> pause`.
   - It prints `database: turso`, then `paused from <today>: week N of M, K runs done`.
   - In COROS every `Cadence · ` entry from tomorrow on is gone; today's is still there.
2. [ ] **The nightly check stays quiet while paused.** On a paused day with a holiday run, after 22:00 Melbourne, run `.venv/bin/python -m backend.nightly --user-id <her user id>`. It ends with `run_nightly: plan paused since <date>, no planner call`.
3. [ ] **Resume.** The next day run `.venv/bin/python -m backend.plan_pause --user-id <her user id> resume`.
   - It prints `resumed from <tomorrow>: N runs moved D days later`.
   - The watch calendar shows the moved `Cadence · …` entries on the new dates, no duplicates.
4. [ ] **Nothing left to sync.** Run `.venv/bin/python -m backend.calendar_sync --user-id <her user id>` straight after. It prints `nothing to change`.

## Resume a pause automatically on a set date (CAD-68)

Needs a saved plan with upcoming runs. Commands from the main checkout:

1. [ ] **Pause with a return date.** Run `.venv/bin/python -m backend.plan_pause --user-id <her user id> pause --back <the day after tomorrow>`.
   - It prints `paused from <today>: week N of M, K runs done, back on <date>`.
2. [ ] **Not yet.** That night the 22:00 nightly run (or, after 22:00 Melbourne, `.venv/bin/python -m backend.nightly --user-id <her user id>`) ends with `run_nightly: plan paused since <date>, no planner call` and nothing else changes on the watch.
3. [ ] **Resumed the night before.** The next night (the night before the return date) the log shows `run_nightly: plan resumed from <tomorrow>: N runs moved D days later`.
   - The watch calendar shows the moved `Cadence · …` entries from the return date, no duplicates.
   - `.venv/bin/python -m backend.calendar_sync --user-id <her user id>` straight after prints `nothing to change`.

## The coming week on the watch every night (CAD-71)

Needs a saved plan with upcoming runs. Commands from the main checkout:

1. [ ] **Synced after the check.** After a nightly run (22:00, or after 22:00 Melbourne `.venv/bin/python -m backend.nightly --user-id <her user id>`), the COROS calendar has Cadence's runs for tomorrow plus 6 days, no duplicates.
2. [ ] **A rerun writes nothing.** Run `.venv/bin/python -m backend.nightly --user-id <her user id>` again (still after 22:00 Melbourne). Its sync prints `nothing to change`.

## Unplanned runs saved as one-off workouts (CAD-65)

Don't need a saved plan.

1. [ ] **An unplanned run is saved once.** On a day you do a run that isn't on the plan, run the command twice.
   - Both runs end with `saved: … 1 unplanned run(s)` and the same planner line.
   - The database has exactly one `workouts` row for that run: `plan_id` empty, `status` done, with the same time, distance and average heart rate as the COROS app.
   - A walk that day isn't saved.

## Indoor runs named properly (CAD-66, PR #40)

https://github.com/jasmine-nguyen/cadence/pull/40

Don't need a saved plan: an unplanned run prints as an `extra` line.

1. [ ] **Indoor run.** After a treadmill run with no workout planned, run the command. It says `extra Indoor run N min`, not `extra Sport 101 N min`.
2. [ ] **Unknown sport.** If you ever log a sport COROS doesn't name (an unusual watch mode), run the command that day. It says `extra Workout N min`, not `Sport <n>` or `None`.

## Failure alert emails (CAD-41, PR #37)

https://github.com/jasmine-nguyen/cadence/pull/37

These run in AWS, not against the database, so they don't need a saved plan. Run from `infra/main`.

1. [ ] **The alert pieces are already there.** With `TF_VAR_alert_email` set, run `terraform plan`.
   - It shows no changes other than the Lambdas' code (a zip built on the Mac always differs from CI's Linux one): the email topic (`cadence-nightly-alerts`), its email subscription, the alarm (`cadence-nightly-errors`) and the budget (`cadence-monthly-cost`, US$5) were applied by earlier releases.
   - `git grep` finds your email address in no committed file.
   - With `alert_email = "notanemail"` it fails with `alert_email must be an email address.`
2. [ ] **Confirm the email.** After `terraform apply`, click the link in the AWS "Subscription Confirmation" email. In the SNS console the subscription shows Confirmed. No alerts arrive until you do this.
3. [ ] **A test alarm emails you.** Run `aws cloudwatch set-alarm-state --region ap-southeast-2 --alarm-name cadence-nightly-errors --state-value ALARM --state-reason test`. An alarm email arrives within a few minutes, naming the `aws logs tail` command.
4. [ ] **A good run logs a clean summary.** Run `AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly --cli-binary-format raw-in-base64-out --payload '{"practice_run": true, "user_id": "<her user id>"}' /tmp/out.json && cat /tmp/out.json` (a practice night: any time, writes nothing; the flags stop the CLI starting a second one), then `aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 10m`. Not a real night (`{"user_id": …}` alone): during the day it saves today's run as missed if it isn't done yet and can make a paid coach call that stops the 22:00 night asking the coach.
   - The last line is `nightly practice run [xxxxxxxx]: ok · N completed, N partial, N missed, N extra; planner …`.
   - No workout titles, minutes or passwords anywhere in the log.
5. [ ] **A real failure emails you.** Not near 22:00 Melbourne, and only briefly: the other person's saves, builds and check-ins fail while the key is out. Break the run on purpose: copy `CADENCE_CREDS_KEY` somewhere safe, remove it from the secret, invoke the practice night as in check 4 (with `"user_id": "<her user id>"`; it fails with `run_nightly: logins key missing` like a real night would), then put it back exactly as it was (a new key makes every stored login unreadable). The COROS password in the secret no longer affects the night: logins come from `account_logins`.
   - The log ends with `error: …` then `nightly practice run [xxxxxxxx]: failed` (`xxxxxxxx`: the first 8 characters of her user id).
   - One alarm email arrives.
6. [ ] **The budget is set.** In Billing → Budgets, `cadence-monthly-cost` shows a US$5 monthly limit that emails you when actual spend goes over 100%.

## Budget counts Cadence only (CAD-105)

The `project` cost allocation tag is already Active, so there's no Billing step.

1. [ ] **The plan only adds the filter.** The PR's plan comment shows `aws_budgets_budget.monthly_cost` updated in place, adding the `TagKeyValue` cost filter, and nothing else changed.
2. [ ] **The budget shows the filter.** After release, Billing → Budgets → `cadence-monthly-cost` shows the filter `Tag: project = cadence`. Next month its actual is near Cadence's expected ~US$0.50, not the account total.

## Review a generated 5K plan (CAD-15)

One paid Claude call (likely under US$1). Run it from the main checkout, where `.env` has `CLAUDE_API_KEY`, after copying `backend/config.example.yaml` to `backend/config.yaml` and filling in your goal, age and health conditions. `--dry-run` saves nothing.

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --dry-run
```

1. [ ] **Three phases.** Weeks 1–4 are walk/run and easy runs only; weeks 5–7 add longer easy runs and strides (at most one fartlek); weeks 8–10 have one simple interval session a week.
2. [ ] **Slow growth.** Each week's running minutes are at most 10% above the week before (15–20% only while under about 60 min).
3. [ ] **A deload week** every 3–5 weeks, with fewer minutes and no hard work.
4. [ ] **5-minute walks.** Every run starts and ends with a 5-minute walk.
5. [ ] **At most one interval or fartlek session a week.**
6. [ ] **4 runs a week**, never more than two days in a row.
7. [ ] **No pace targets**: time and effort only. `--dry-run` reads no database, so the coach has no heart-rate values and writes effort targets (e.g. "easy: you can talk in full sentences"), never a bpm figure.
8. [ ] **WHY TODAY tone.** Each line is 1–2 sentences, supportive but honest, no generic praise.
9. [ ] **5-min benchmarks** (marked ★): ≥2 weeks apart, none in deload/goal weeks, none the day after a hard session; one steady 5-minute step, best comfortable effort.
10. [ ] **Feels right to you.** Not too aggressive for where you are now. If anything is off, note it so the prompt can be tuned and run again.
11. [x] **Saved and on the watch.** Done with her first plan (CAD-15). Don't rerun the real build: with a live plan it's refused (`a plan already exists`), and against another database or user its sync would rewrite that person's watch week. To recheck the watch, run `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.calendar_sync --user-id <her user id> --dry-run` against Turso: it says `nothing to change` (or lists only what tonight's sync will fix), and the `Cadence · …` entries on the COROS calendar have walk and run steps with heart-rate targets.

## Review nightly adjustments (CAD-39)

Eleven to twenty-two paid Claude calls (one per example night, two if a reply fails the checks). Run it from the main checkout, where `.env` has `CLAUDE_API_KEY`. It saves nothing.

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_adjustment all
```

1. [ ] **normal:** no change.
2. [ ] **missed_run:** the run is moved forward, dropped or swapped, and later runs aren't all shifted by a day.
3. [ ] **period_soon:** the week goes easier; the intervals become an easy run.
4. [ ] **low_recovery:** a hard session is swapped for an easy run or a rest day.
5. [ ] **sunday_review:** the whole coming week is looked at (a no change is fine if it still works).
6. [ ] **missed_hard_friday:** the missed intervals move to Saturday with the long run kept on Sunday, or are dropped. Never three run days in a row, at most one hard session per Mon–Sun week.
7. [ ] **period_soon_low_hrv:** Friday's intervals become an easy run or a rest day.
8. [ ] **low_sleep_hrv_two_nights:** the intervals within the next 3 days are eased (easy run or rest).
9. [ ] **Every change has a reason** that reads well as a WHY TODAY line.
10. [ ] **No pace targets** and **no mention of sleep**.
11. [ ] **Feels right to you.** If anything is off, note it so the prompt can be tuned and run again.

## Daily reminder (CAD-18)

Notifications are a native add-on: test on a new TestFlight build. Before building it, upload Apple's push key once with `eas credentials` (iOS → Push Notifications → set up a new key), so Expo can reach the phone.

1. [ ] **Turn it on.** Settings → Daily reminder on: iOS asks to allow notifications. Allow.
2. [ ] **It arrives.** On a day with a planned run, at 6 PM (Melbourne) or within 15 minutes after: "Easy run · 30 min" (the run's name and minutes) with "Tap for why today". No WHY TODAY text or anything about your health in it.
3. [ ] **Tapping opens Today**, with the app closed and with it in the background. Reopening the app afterwards doesn't jump to Today again.
4. [ ] **Only once** that day, and **none** on a rest day, a skipped day, or while the plan is paused.
5. [ ] **Switch off or sign out:** no reminder the next run day.
6. [ ] **Notifications off, then sign out.** Signed in as A with the reminder on, turn Cadence's notifications off in iPhone Settings, sign out, and log in as B (B doesn't open Settings). Turn notifications back on in iPhone Settings → on A's next run day, no reminder for A's run shows on this phone.
7. [ ] **Refused prompt.** If you tap Don't Allow, the switch stays on and says to turn on notifications for Cadence in iPhone Settings.
8. [ ] **Pick a time.** Tap Reminder time: a sheet lists 5:00 AM to 9:45 PM in 15-minute steps with the current one ticked. Pick one a little ahead: the row shows it and the reminder arrives then (a time already passed today waits for tomorrow). Switch off and on again: the picked time stays. With the switch off the row is dimmed and doesn't open.

## Speediance reads and dry-run push (CAD-28)

On the Mac, from the main checkout, with the Turso keys and `CADENCE_CREDS_KEY` in its `.env` (or the commands prefixed with `CADENCE_AWS_SECRET_ID=cadence/prod`, as in CAD-111's copy), with the pinned `speediance-cli` on PATH. No cost, and nothing reaches the machine. Put her Cognito user id (`sub`) in place of `<her user id>`: there's more than one user now.

1. [ ] **Catalogue and workouts.** `.venv/bin/python -c "from backend import account_logins, db, secrets, speediance_client as s; c=secrets.get_secrets(); d=db.connect(c); k=account_logins.user_credentials(d, c, '<her user id>'); print(len(s.get_library(k))); print(len(s.get_workouts(k, 7)))"` prints about 914, then the number of strength sessions in the last 7 days. No `library.json` appears in the checkout.
2. [ ] **Dry-run push.** `.venv/bin/python -c "from backend import account_logins, db, secrets, speediance_client as s; c=secrets.get_secrets(); d=db.connect(c); k=account_logins.user_credentials(d, c, '<her user id>'); p={'name':'Cadence · Test','exercises':[{'id':<an id from the catalogue>,'title':'Test','sets':[{'reps':10,'weight':5,'mode':1,'rest':60}]}]}; print(sorted(s.push_plan(k, p, dry_run=True)))"` prints only the payload's keys, and no workout shows up in the Speediance app.
3. [ ] **Real push (only if you want one).** `.venv/bin/python -c "from backend import account_logins, db, secrets, speediance_client as s; c=secrets.get_secrets(); d=db.connect(c); k=account_logins.user_credentials(d, c, '<her user id>'); p={'name':'Cadence · Test','exercises':[{'id':<an id from the catalogue>,'title':'Test','sets':[{'reps':10,'weight':5,'mode':1,'rest':60}]}]}; s.push_plan(k, p); print('sent')"` prints `sent` and adds one workout to the machine (the reply isn't read, so nothing can fail after it's created). Run it once only: a repeat adds a second.

## The 5-min benchmark's result (CAD-73)

From the main checkout, with the web login (never the mobile login). The command only reads COROS. Card CAD-73's first acceptance check (one real benchmark's lap data confirmed) stays open until check 2 passes.

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.benchmark_results --date YYYY-MM-DD --user-id <her user id> --dry-run
```

1. [ ] **A recent ordinary run (before merging).** Use the date of a recent run. The output lists each lap group as `type=… lapDistance=… laps=… keys=…` with a `5 min: yes/no` line, ends with `not a benchmark: nothing saved`, and holds no distances, heart rates or paces. Paste it into the PR.
2. [ ] **Her first real benchmark.** Use that run's date. Expect one group with `lapDistance=0` (or `other`) and as many laps as `planned steps`, with `5 min: yes` at the `5-min steady step` (warm-up and cool-down walks are 5 minutes too). If so, the line ends with `benchmark: would save`; check the nightly check saved it (`benchmark: saved` that night). If not (`benchmark: no 5-minute lap`), fix the rule and the test sample in `tests/support/fake_coros_api.py`, then rerun without `--dry-run`. Then Insights shows the benchmark card (metres; yards with Units = Miles).

## GM2 exercise shortlist (CAD-29)

On the Mac, from the main checkout, with the pinned `speediance-cli` on PATH and `owned_accessories: [barbell, dual_handles, single_handle, tricep_rope, bench]` in `backend/config.yaml`. No cost.

1. [ ] **Dry run.** `.venv/bin/python -m backend.exercise_catalog --user-id <her user id> --dry-run` prints counts per accessory and tab, then what it left out. Nothing is saved.
2. [ ] **Review what was left out.** Each `no equipment word` line (and any other tab) is something you might be able to do: add its equipment word to `NAME_WORD_ACCESSORY`, or a misleading exercise's id to `EXCLUDED_IDS`, in `backend/exercise_catalog.py`, and run the dry run again until the list looks right.
3. [ ] **Save it.** Run it without `--dry-run` (keep `--user-id <her user id>`): it prints `database: turso` and `saved <n> exercises`.

## Known gaps (not bugs, so don't fail a check on these)

- If a run is saved as a one-off and is linked to its calendar entry only later the same day, the planned workout stays missed. The one-off keeps the run.
- A night the job never starts (e.g. the schedule is switched off) sends no email. Only a failed run does.
- A run finished after the 22:00 check stays `missed`. Only today is checked, so it changes to done only if the check is run again for that day.

## Strength coach sample (CAD-30)

Each command is one paid Claude call (two on a retry). Needs her shortlist saved (`.venv/bin/python -m backend.exercise_catalog --user-id <her user id>`).

1. [ ] **A leg day.** `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.strength_generation --user-id <her user id> --focus legs`. Review the exercises, sets, weights and rest: would you do this session? Only the workout prints: no reason line.
2. [ ] **An upper-body/core day.** The same with `--focus upper_core`: no leg or full-body exercises, warm-ups included.
3. [ ] **The Speediance format.** One run with `--speediance-dry-run` ends with `accepted by speediance-cli dry run`, so bodyweight exercises at weight 0 are accepted, and nothing new shows in the Speediance app. If it's refused (exit 65), leave bodyweight items out of the coach's shortlist until fixed.

## Strength days in new plans (CAD-30)

1. [ ] **Setup step 3.** Strength days / week offers 0–2 with 4 run days and 0–5 with 1; raising run days lowers a strength choice that would leave no rest day.
2. [ ] **A plan with strength days** (paid: the plan call plus one strength call per focus). After the build, `SELECT scheduled_date, focus, title, plan_json IS NOT NULL FROM strength_workouts WHERE user_id = '<her user id>'` lists each strength day with its focus, and every day has its workout.
3. [ ] **Plan and Today.** Plan shows each strength day (dumbbell icon) with its exercise names; on a strength day Today shows the strength card with each exercise's sets instead of the rest note.
4. [ ] **Skip a strength day.** On Today, Skip strength → pick a reason → Skip workout: the card goes and Plan shows the day skipped. A done strength day shows no Skip strength.
5. [ ] **Runs stay off leg days.** On Plan, dragging a run onto a strength day isn't offered; dropping it the day before or after a leg day says "That would put leg strength next to a run".

## Tomorrow's strength workout on the GM2 (CAD-31)

Needs a plan with a strength day tomorrow whose exercises are saved, and her Speediance login stored (`account_logins`: connect or reconnect it in the app, Settings → Connected accounts → Speediance).

1. [ ] **Practice.** The `{"practice_run": true, "user_id": "<her user id>"}` nightly event prints `would send Cadence · <tomorrow> · <focus>`, and nothing new shows in the Speediance app.
2. [ ] **The first real night** puts one `Cadence · <tomorrow> · Legs` (or `Upper/Core`) workout on the GM2, and `SELECT name, status FROM strength_pushes WHERE user_id = '<her user id>'` shows it `sent`.
3. [ ] **A rerun** of the nightly event (`{"user_id": "<her user id>"}`, only after 22:00 Melbourne) prints `strength: already sent …` and adds no second workout.
4. [ ] **Mark done.** On a strength day, Today's strength card shows Mark done above Skip strength. Tapping it dims both rows while it saves, then leaves the card with neither row, and Plan shows that day done. On Plan, a past strength day from the last 7 days shows Mark done; tapping that day asks first, then shows it done. An older strength day not marked stays greyed out, with no Mark done.
5. [ ] **Done from the machine.** Do a sent `Cadence · <date> · <focus>` workout on the GM2 without tapping Mark done; that night prints `strength: 1 marked done from the machine` and Plan shows the day done (confirms the session keeps the name we sent). If it prints 0, check the session's name in the Speediance app.

## Email already linked to another login (CAD-92)

https://github.com/jasmine-nguyen/cadence/pull/99

1. [ ] **Clear message, signed out.** Only testable with a users row holding your email under a different login. Log in (or finish sign-up on Verify) → "This email is already linked to another Cadence login." and you stay signed out. Kill and reopen the app → the login screen, not an empty account.
2. [ ] **Verify again.** After that message, tap Verify again → you're sent to Log in; the screen doesn't sit dead.

## Screens refresh when the app comes back (CAD-93)

https://github.com/jasmine-nguyen/cadence/pull/101

1. [ ] **Back from Home.** Open Today, press Home, wait, reopen Cadence → Today reloads (a changed server value shows up).
2. [ ] **Next day.** Leave Today open past midnight, tap the daily reminder → today's run, strip and weather show; Skip is for today's run.
3. [ ] **Control Center.** On Today, pull down Control Center and close it → no reload, no spinner flash.
4. [ ] **Other tabs.** On Plan, Insights, Activities and Settings: background and come back → each reloads, keeping old data on screen until the new reply arrives.
5. [ ] **No network.** Come back from the background offline → Today keeps the last reply, no blank screen.

## 10% check counts the real run length (CAD-90)

https://github.com/jasmine-nguyen/cadence/pull/104

1. [ ] **Next coach night.** On the next night the coach changes the plan, read the run log → the night isn't failed by a new "a change never adds running time" refusal (before round 14: "over the 10% rule") for a run with walk recoveries. If it is, check that run really would have added minutes to its plan week.

## Coach calls capped at 5 minutes (CAD-91)

https://github.com/jasmine-nguyen/cadence/pull/103

1. [ ] **Nightly timing.** On the first flagged night after release, open CloudWatch logs for the nightly Lambda → the adjustment call's `duration_ms` is well under 240000 (one call's cap; the call and its retry share 300 s) and the night's REPORT duration is under 900 s. If calls get near 240 s, revisit `COACH_CALL_TIMEOUT_S` and `COACH_CALLS_BUDGET_S` (`backend/workout_planners/claude.py`).
2. [ ] **Check-in.** Run "Adjust my plan" in the app → it finishes (changed, or a clear failure) within 15 minutes, and the watch shows the synced week next morning.

## Today's week ring shows the real fill (CAD-104)

https://github.com/jasmine-nguyen/cadence/pull/108

1. [ ] **Full week.** On a finished day with every run this week done (e.g. 4 of 4) → the header ring is full and green.
2. [ ] **Part week.** On a finished day with 1 of 4 done → the ring is a quarter full, not half.
3. [ ] **Planned day.** The cyan ring shows runs done ÷ planned. Paused and finished-plan headers look as before.

## Failed strength send: rerun that evening (CAD-96)

https://github.com/jasmine-nguyen/cadence/pull/110

1. [ ] **Next failed send.** When the alarm reports `strength push failed (exit 2)` or `78`, follow backend/README.md "Failed strength send: rerun that evening" after 22:00 and before midnight Melbourne → the rerun returns `{"status": "ok"}`, the log shows `sent Cadence · <tomorrow> · <focus>`, and the workout is in the Speediance app.
2. [ ] **Console rerun.** Only after 22:00 and before midnight Melbourne: Lambda (Sydney) → cadence-nightly → Test → event `{"user_id": "<her user id>"}` → a real night; a second rerun prints `strength: already sent …`.

## Skipping an added run doesn't call the coach (CAD-94)

https://github.com/jasmine-nguyen/cadence/pull/111

1. [ ] **Added run skipped.** Add a run in the app, then skip it on its day (before 22:00). If nothing else flags that night, the cadence-nightly log shows `everything matches, no planner call` (with `1 skipped`) and no Claude call.

## Plan tells missed from skipped (CAD-101)

https://github.com/jasmine-nguyen/cadence/pull/114

1. [ ] **Skipped.** Skip a run (Too busy). After its day passes, Plan shows it "skipped", muted, and a long-press doesn't pick it up.
2. [ ] **Missed.** A run the nightly check saved as missed shows "missed", muted; dragging another run onto that day is refused.
3. [ ] **Paused.** Pause in a week with a missed and a skipped run: neither is in the on-hold list; later runs show "on hold".

## Reminder alarm emails at most once a day (CAD-97)

https://github.com/jasmine-nguyen/cadence/pull/115

1. [ ] **After release.** CloudWatch → Alarms → cadence-reminder-errors shows a 1-day period; cadence-nightly-errors still 5 minutes.

## Server outages are logged and survive a key change (CAD-99)

https://github.com/jasmine-nguyen/cadence/pull/117

1. [ ] **Logged.** In a real outage (or with Turso access briefly broken), open any app screen → cadence-api logs show one `api: server unavailable (TursoError)` line (or SecretsError / OperationalError), with no SQL, URL or token.
2. [ ] **Token change.** After a new Turso token is saved in `cadence/prod`, open the app → at most the first request fails; the next loads normally with no redeploy.

## Copied code and dead buttons removed (CAD-108)

https://github.com/jasmine-nguyen/cadence/pull/121

1. [ ] **Summary.** On a done day, tap Summary on the Nice work card → that run's Activity page opens (same date and distance).
2. [ ] **How did it feel.** Save a rating and note → no error; reopening shows it.
3. [ ] **Skip.** Skip a run from its Workout page → saves; Today shows a rest day.
4. [ ] **Title bars.** Today with no plan, and with the server unreachable → "Today" title bar with the profile icon, like the other tabs.
5. [ ] **No Share.** A run's Workout page and an Activity page have no Share icon; Back and the week label sit normally.

## Releases wait for the backend tests (CAD-106)

https://github.com/jasmine-nguyen/cadence/pull/123

- [x] **Order on main.** The first release after merge started with "Backend tests / pytest" before the build (checked 5 Dec).
1. [ ] **Red test blocks.** Next time a backend test fails on main, the "Release backend" run shows Backend tests failed and Release to AWS skipped.

## CI runs once per push, drafts skip every job

1. [ ] **Draft.** Open a backend PR as a draft → its runs appear in the Actions tab with every job skipped (0 minutes).
2. [ ] **Ready.** Mark it ready → Python tests runs once; Release backend runs Build and Preview (Backend tests skipped), and the preview comment is posted or updated.
3. [ ] **Merge.** After the merge, Release backend runs Backend tests and Build side by side, then Release to AWS; no separate Python tests run appears.

## Settings shows a failed Cycle load (CAD-103)

1. [ ] **Offline.** Airplane mode, open Settings → the "Couldn't reach Cadence" banner shows above Cycle.
2. [ ] **Try again.** Network back on, tap Try again → "Last period start" and the Shoes row fill in, and the banner goes.

## Plan-building screen tells the truth (CAD-102)

https://github.com/jasmine-nguyen/cadence/pull/126

1. [ ] **Build ends at the save.** Build a plan → Today opens as soon as the plan is saved (last checklist line "Your runs are on their way to your COROS watch"); on a watch that never synced, Today and Settings show "Your runs are on their way to your COROS watch…" instead of the red banner until the build's sync ends (Today then updates within 30 s). The runs reach the watch in the build's sync right after (or the 10pm check if it fails).
2. [ ] **Wording.** While building: "Shaping your plan around your goal and background." and "Setting your heart-rate zones".

## The coach never overwrites her own edits (CAD-89)

https://github.com/jasmine-nguyen/cadence/pull/106

1. [ ] **Practice night.** On a flagged night after release, `.venv/bin/python -m backend.nightly --user-id <her user id> --practice` prints `would ask the planner…` and writes nothing.
2. [ ] **Pause during the coach.** Pause the plan in the app around 22:00:30 on a coach night → the log says the plan was paused while the coach answered and nothing was saved; the sync and GM2 push lines still follow and the night ends ok.

## Dead code removed (CAD-107)

https://github.com/jasmine-nguyen/cadence/pull/130

1. [ ] **Plan drag.** Hold an upcoming run, drag to another day, let go → the move saves as before.
2. [ ] **Plan taps.** Tap a past strength day you can mark done → the question appears; tap a run you added → its page opens.
3. [ ] **Screens.** Today, Plan, Activities, Insights, Settings offline then online → loading, error and banners as before.

## A morning check-in no longer blocks that night's coach (CAD-95)

https://github.com/jasmine-nguyen/cadence/pull/131

1. [ ] **Check-in day.** On a night after a morning check-in that changed the plan, the nightly log shows the normal planner line (or no flag), never `already adjusted tonight, no planner call`.
2. [ ] **Practice.** `.venv/bin/python -m backend.nightly --user-id <her user id> --practice` on a day with a morning check-in change and today's run missed → prints `would ask the planner …`, no Claude call.

## Two resumes can't double the plan (CAD-100)

https://github.com/jasmine-nguyen/cadence/pull/134

1. [ ] **Optional race.** Pause with a return date; just after 22:00 on the last day off, tap Resume → the app either resumes or says it can't; next morning every run shows once on Plan and on the watch, and the night ends normally (log may say `run_nightly: plan already resumed in the app`, no alarm email).

## Each person's COROS and Speediance logins (CAD-111)

1. [ ] **Before release.** Make a key (`backend/README.md` → Stored COROS and Speediance logins) and add it to `cadence/prod` as `CADENCE_CREDS_KEY`, and to `.env`.
2. [ ] **Right after release, before 10 pm.** `CADENCE_AWS_SECRET_ID=cadence/prod .venv/bin/python -m backend.account_logins copy-from-secret --user-id <her user id>` (only while the secret holds only her logins; see the warnings in `backend/README.md` → Stored COROS and Speediance logins) → prints `coros: copied` and `speediance: copied`, nothing else. Without it that night fails with `COROS credentials missing` and the alarm email.
3. [ ] **Next morning.** The night ran normally (log ends `nightly run [xxxxxxxx]: ok · …`, `xxxxxxxx` the first 8 characters of her user id), runs on the watch and tomorrow's strength workout on the GM2 as usual.
4. [ ] **Then.** Remove `COROS_EMAIL`, `COROS_PASSWORD`, `COROS_REGION`, `SPEEDIANCE_EMAIL`, `SPEEDIANCE_PASSWORD`, `SPEEDIANCE_REGION` from `cadence/prod`; the next night still runs. The manual `{"speediance_login_check": true, "user_id": "<her user id>"}` event signs in once (her own token cache, so expect a fresh login).
5. [ ] **COROS wrong-password code.** Once, on the Mac, try your COROS email with a wrong password: `PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -c "from backend.coros_client import check_login; check_login('<your email>', 'wrong-password', 'us')"` → it should end `CorosLoginError: COROS login refused`. If it says `unavailable`, COROS uses another code for a real account: add it to `_WRONG_LOGIN_CODES` in `backend/coros_client.py` (only `1030`, an unknown account, is confirmed).
6. [ ] **Settings → Connected accounts (Simulator, after release).** Both rows say `Connected` after the copy. Open COROS and type a wrong password → "That email or password didn't work." within about 15 s, the sheet stays open and the row still says `Connected`. Type the right one → the sheet closes and the next night still runs. Same for Speediance.
7. [ ] **Onboarding → Connect your accounts (Simulator, a test account with no logins).** Step 3 says Continue and opens "Step 4 of 4 · Connect your accounts"; Build my plan stays greyed until both rows say `Connected`, then opens Generating. With Jas's account (both connected) the step shows both connected and goes straight on.

## One nightly check per person (CAD-112)

1. [ ] **After release, the next morning.** CloudWatch logs for `cadence-nightly-starter` show one `nightly starter: started [xxxxxxxx]` per person, and `cadence-nightly`'s one `nightly run [xxxxxxxx]: ok · …` per person, with the same codes.
2. [ ] **Manual runs with two people.** A manual nightly invoke needs `"user_id": "<id>"` in the payload (practice runs and `{"speediance_login_check": true}` too); without it the log says `expected exactly one user`.
3. [ ] **Commands with two people.** Every command in this file (`backend.nightly`, `backend.calendar_sync`, `backend.plan_pause`, `backend.benchmark_results`, `backend.activity_details_backfill`, `backend.account_logins`, …) needs `--user-id <id>` once there's more than one user (for `plan_pause`, before `pause`/`resume`); without it they exit with `expected exactly one user`.
4. [ ] **Reminders for two people.** With two people's reminders on at different times on a run day, each phone gets its own run's reminder at its own time, once; the `cadence-reminder` log shows `reminder: sent 1` at each.

## The keyboard never hides a field or the main button (CAD-113)

In the Simulator on an iPhone SE and a large iPhone (e.g. 16 Pro Max), screenshot each with the keyboard open, for the PR. Each time the focused field and the main button are both visible, nothing overlaps, and the gap between the button and the keyboard is small (about 24pt or less).

1. [ ] **Verify (reset).** Forgot password → Verify → tap New password → the page scrolls it up so it and Verify both show above the keyboard.
2. [ ] **Login.** Tap Password → Continue is visible too. If not, scroll the body to the end when it is focused.
3. [ ] **About you (onboarding step 1).** Tap Height → the page scrolls it up so it and Continue (just above the keyboard) both show. Steps 2 and 3 look as before with the keyboard closed.
4. [ ] **How did it feel?** Tap the note → Save feedback sits above the keyboard.
5. [ ] **Shoes.** Settings → shoes → tap Already run → the save button sits above the keyboard.

## Open sign-up and usage limits (CAD-150)

Sign up in the app, or with `aws cognito-idp sign-up --client-id <user_pool_client_id> --username <email> --password <password> --user-attributes Name=email,Value=<email>` (then `confirm-sign-up` with the emailed code). `CADENCE_INVITED_EMAILS` keeps its value: it now lists who is exempt from the limits (Jas).

1. [ ] **Jas is untouched.** After the release, log in to the app as Jas → Today and Plan show her data as before, and no `coach_usage` row has her id.
2. [ ] **A stranger gets in.** Sign up with a throwaway email on no list → the code arrives; after the code and a login, `/me` returns an empty profile and onboarding opens. While the throwaway `users` row exists, by-hand commands need `--user-id`.
3. [ ] **Unverified is refused.** Create a user with `admin-create-user` and `Name=email_verified,Value=false`, set a permanent password, log in and call `/me` with its ID token → 403 `not allowed`, no `users` row.
4. [ ] **The third build is refused.** With the throwaway (its own COROS login; Jas's is refused as `account in use`), start two plan builds; the third shows "You've built 2 plans in the last 30 days. You can build another from …" with a date 30 days after the first, and no new `plan_generation_runs` row. Cheaper: insert two `plan_build` rows for it in `coach_usage` by hand, then tap build.
5. [ ] **A disabled user can't refresh.** Disable the throwaway (`admin-disable-user`), then close and reopen the app (or call `initiate-auth` with `REFRESH_TOKEN_AUTH` and its refresh token) → refused, and the app goes to Login.
6. [ ] **Cold sign-up is fast.** The `cadence-sign-up` logs show only `sign-up: allowed`, and a cold sign-up is well under 5 s (Cognito's limit).
7. [ ] **Already registered.** Sign up with Jas's email → Cognito answers `UsernameExistsException` (not a pretend success).
7b. [ ] **Password rules** (from CAD-110). `aws cognito-idp describe-user-pool --user-pool-id <user_pool_id>` → the password policy is at least 10 characters with no other required character types (or note what else it demands, for the app's rules line).
7c. [ ] **Old key** (from CAD-110). Remove the old `CADENCE_API_ALLOWED_EMAIL` key from `cadence/prod` if it's still there.
8. [ ] **Clean up right after, before 22:00:** delete the throwaway Cognito user (`admin-delete-user`). Then choose on purpose: delete its `coach_usage` rows, then its `users` row (that order: usage rows point at the user; it starts fresh if signed up again) or keep them (its usage stays counted; the README's "Removing someone").
9. [ ] **Decision records (outside the repo):** in Jas's Obsidian vault (`projects/cadence/adr/`), note that sign-up is open, `CADENCE_INVITED_EMAILS` now means exempt from the usage limits, and removing someone means disabling their Cognito user.

## iPhone Duo outer screen (CAD-115)

On Jas's iPhone Duo, closed (the outer screen). The Simulator's outer screen may not match the real phone.

1. [ ] **Every screen fits.** Today, Plan (with her real plan: its header and Pause), Insights, Activities, a run's page, Settings: nothing cut off, nothing under the time + Wi-Fi badge at the top right. (The Simulator's test login has no plan or runs, so the real Plan screen and a run's page weren't screenshotted.)
2. [ ] **Sheets.** Shoes, Connected accounts, Add run (Plan screen; not screenshotted, needs a plan), Skip, Pause and How did it feel: with the keyboard open the save button shows (scroll the sheet if needed). Also on an iPhone SE if one is handy: the SE and 17 Pro Max Simulators use the Mac's keyboard, so their keyboard-open shots are missing.
3. [ ] **Check-in.** Both the questions and the "Plan reshaped" result scroll, and their buttons never cover a reason or card. With the "Couldn't save that" banner showing on the questions, Adjust my plan still shows below it. (The Simulator's test login has no missed runs, so these weren't screenshotted.)
4. [ ] **Top-right buttons work.** In the Simulator a tap on the badge (top right, about 85 pt wide and down to ~155 pt) opens Control Center, so headers, titles and close buttons now keep left of it. Tap the check-in's ✕, the ✕ on "You did it" and Plan's Pause: each works and Control Center stays shut. If the real badge is smaller, the 84 pt gap on the right of those headers can be trimmed.

## Per-person heart rate

1. [ ] **Jas's values landed.** After the release, in the Turso shell: `SELECT lthr_bpm, max_hr_bpm FROM users WHERE id = 'd95e34e8-9031-707a-8147-2f934cfad0f0';` → `153 | 169`. Her next synced run on the watch shows the same heart-rate bands as before (easy run 100–135).
2. [ ] **A run with no heart-rate target.** For someone with no values saved, add a run in the app; after the nightly sync the watch shows it with a time (or distance) and no heart-rate target or alerts (sent as COROS intensity type 0, built only from coros-mcp's code: never tried on a real watch).

## Settings says when this phone can't show the reminder

Test on a new TestFlight build, with the reminder on and two phones signed in to the same account.

1. [ ] **Reinstall.** On phone 2, delete Cadence and install it again from TestFlight: it opens signed in, with no iOS prompt. Settings shows "Notifications are off on this phone. Tap to turn them on." under Daily reminder.
2. [ ] **Tap asks iOS.** Tap the note: iOS asks to allow notifications. Allow: the note goes, and the next run day's reminder reaches both phones.
3. [ ] **Refused.** On phone 2, turn Cadence's notifications off in iPhone Settings, come back: the note says to open Settings, and a tap opens iPhone Settings on Cadence. Turn them on, come back: the note goes and the reminder reaches phone 2 again.
4. [ ] **Reminder off.** Switch the reminder off: no note, whatever iOS allows.

## Strength session length

1. [ ] **The time estimate holds.** Do the first real 20-min GM2 session with a stopwatch, from the first exercise's set-up to the last set's rest. If it's well off 20 min, tune `STRENGTH_SECONDS_PER_REP` and `STRENGTH_SETUP_S_PER_EXERCISE` in `backend/plan_validation.py` (the coach gets the same figures).
2. [ ] **Changing it on Plan.** On an iPhone and the Duo outer screen, the `Strength · N · M min` pill fits beside Pause without squeezing the goal title. Open it, pick another length, Save: Plan's note says `Sessions are M min from <day>.`, and a few minutes later `SELECT scheduled_date, session_minutes FROM strength_workouts WHERE user_id = '<her user id>' AND status = 'planned' ORDER BY scheduled_date` shows the new length from that day on (tomorrow's day stays as it was once it was sent at 22:00).

## Plan pace, goal date and strength length in onboarding (CAD-130, CAD-131, CAD-133)

1. [ ] **Pace choice.** Onboarding step 3's "What matters most right now?" offers Go gently, Balanced and Goal date, plus a longest-run cap. Build a plan on Go gently: no week rises faster than its gentler limit, and no run is longer than the cap.
2. [ ] **Goal date.** Pick a Sunday that's too soon: the note says "ready around …" with Move the date, Go faster and Keep the date. Each does what it says. A reachable date shows no warning.
3. [ ] **Strength length.** Pick 20, 30 or 45 min: the plan's GM2 workouts fit that length (time the first one, see "Strength session length").

## Changing the plan midway (CAD-132, CAD-134, CAD-135, CAD-137, CAD-138)

1. [ ] **This is too much.** Plan → "This is too much" → confirm: next week's runs get shorter (longest runs first), none removed, and the week is at or under this week's level. Press it again: it says the week is already held.
2. [ ] **Benchmark kept.** Hold a week that has a benchmark: its run page still shows exactly one 5:00 steady step.
3. [ ] **Pace sheet.** Plan → Pace → pick another pace: on a goal-date plan it says whether you'll still make it. Start it: "Your coach is adjusting your plan…", then a note with the new pace.
4. [ ] **Ease card.** Rate 2 of 3 runs "hard": Today shows "Runs have felt tough lately. Ease the plan?". Hold next week, Slow the pace and Not now each work; the card comes back after 2 more hard ratings.
5. [ ] **Still start normally.** The Strength pill saves, Today's "Adjust my plan" check-in starts, and the Pace sheet starts, each with the same note as before.

## The watch picks up changed steps (CAD-136)

1. [ ] **First night after the release.** The 22:00 run replaces the coming week's runs on the watch once (they had no saved fingerprint).
2. [ ] **Second night.** Nothing changes on the watch ("nothing to change").
3. [ ] **A held week.** After "This is too much", the next 22:00 sync shows the shorter runs on the watch.

## Missed and skipped runs without the coach (PR #215)

1. [ ] **Missed key run moves.** Miss a long run, intervals, fartlek or benchmark on an otherwise quiet night: the log says `missed key run moved <from> → <to>, no planner call`, and the next morning the watch shows it on its new day.
2. [ ] **Missed easy run let go.** Miss an easy run: nothing moves.
3. [ ] **Too busy.** Skip a key run with "Too busy": it moves the same way.
4. [ ] **Injury or not up to it.** Skip with "Injury" or "Not up to it": the log says `skipped run let go` and never shows the reason.
5. [ ] **Later.** The moved run's WHY TODAY on Plan reads sensibly; a practice night (`--practice`) prints `would move`.

## Plain-code easing at night (PR #216)

1. [ ] **Poor recovery.** On a night with poor recovery and a hard or long run in the next 3 days, first run a practice night (`--practice`), then wait for the real 22:00 run. Today, Plan and the watch show that session as an Easy run, never longer, and the logs hold no health values.
2. [ ] **Not up to it.** Skip a run with "Not up to it": the next 3 days' hard sessions become easy runs.
3. [ ] **Back from a break.** After the first real resume following 14+ days off, the first week back is easy-only, with no run longer than the longest run of the week before the break.
4. [ ] **Unplanned run.** A weekday run outside the plan that takes the week over its level holds the rest of that week.
5. [ ] **Sunday.** One Sunday log shows the plain-code lines, then a single coach call. Before the first real Sunday, a paid `sunday_review` preview is worth running.

## Heart-rate values in the app (CAD-142, PR #217)

1. [ ] **Settings.** Settings → Heart rate: save a pair, clear both, and try saving while offline. The sheet keeps clear of the keyboard on a small iPhone and on the Duo outer screen.
2. [ ] **Onboarding.** Step 1 shows the two optional boxes with the hint on where to find the numbers.
3. [ ] **A new person.** An invited person who enters values gets heart-rate targets on their watch with their first plan.

## Cadence without a Gym Monster (CAD-143, PR #218)

1. [ ] **Onboarding, COROS only.** Step 4 with only COROS connected lets her continue and says the plan will be runs only; step 3 shows the Gym Monster line. The plan builds with no strength days.
2. [ ] **Onboarding, both.** With COROS and Speediance connected, the build still has strength days as before.
3. [ ] **Strength pill.** With no Speediance login, adding strength days says the gym isn't connected. Connect Speediance in Settings, then the same change works.
4. [ ] **Duo outer screen.** Steps 3 and 4 and the Strength sheet lay out on the iPhone Duo outer screen.
5. [ ] **CloudWatch.** A runs-only person's night exits 0 (no alarm email).

## Heart-rate sheet fixes (PR #219)

1. [ ] **Before your profile loads.** Settings → Heart rate shows blank and can't be tapped until your profile has loaded.
2. [ ] **Keyboard.** The boxes and Save stay clear of the keyboard on the Duo outer screen and a regular iPhone.
3. [ ] **Red borders.** A wrong value turns its box red with a hint, in Settings and onboarding step 1.
4. [ ] **Note wording.** The note reads right with and without saved values.
5. [ ] **Typing kept.** Type a value, send the app to the background, come back: the typing is still there.

## The alarm email says why (PR #220)

1. [ ] **Terraform plan.** The PR's plan comment shows one new permission (send to the alarm's topic) and one new setting on the nightly Lambda, nothing else.
2. [ ] **A real failed night.** After a night that fails (after 22:00), you get exactly one email, it says why, and it holds no private data (no health values, logins or emails; the person is a short id).
3. [ ] **Practice run.** A failed practice run sends no "why" email.
4. [ ] **iPhone Mail.** The email reads well on your phone.

## Faster plan builds (PR #221)

1. [ ] **Build a plan in the app** after the release: Today opens straight away with a grey "Sending to your COROS watch…" line, the runs reach the watch within minutes, and the strength days get their exercises.
2. [ ] **Timings.** Read the timing lines in the `cadence-plan-generation` CloudWatch log (seconds per step, retries by rule name only). Bring them back to choose the plan-call speedups.

## Fewer GitHub Actions minutes (PR #223)

1. [ ] **Draft PR.** A draft PR shows every job skipped.
2. [ ] **Ready.** Marking it ready runs pytest once and posts the AWS preview comment.
3. [ ] **After a merge.** Tests and the zip build run side by side, then the release; no separate pytest run.
4. [ ] **Red test on main.** A failing test skips Release to AWS.

## Dragging a run on Plan always ends

On the Duo outer screen and another iPhone, Plan's week view with runs still to come (not checked in the Simulator: Metro wasn't running from the build's checkout).

1. [ ] **Drag from the title.** Long-press a run on its title text, drag it to a rest day and lift: the run moves, and the floating card, dimming and "Release to reschedule" bar all go.
2. [ ] **Long-press and lift.** Long-press a run and lift without moving: drag mode ends and nothing moves.
3. [ ] **Safety nets.** Mid-drag, with a second finger tap the header; then, in another drag, switch tab; then, in another, swipe home: each time drag mode is gone (on return) and nothing moved.
4. [ ] **Still works after.** After each of those, a fresh long-press, drag and lift still moves a run, and a tap on a run you added still opens it.
5. [ ] **Swipes and taps.** A swipe on the week list scrolls; a tap on a past strength day asks Mark done.

## Choose the plan's start day (PR #228)

After the release, before building with a mid-week start.

1. [ ] **Migration.** `python -m backend.db` on a worktree copy adds `plans.first_day`; your current plan still starts on the 28th.
2. [ ] **Start row.** Onboarding step 3 shows the earliest day with its note (`Week 1 is Tue–Sun`); the sheet lists 28 days from the earliest and scrolls on the Duo outer screen. A Monday shows no note; a Sunday says `Week 1 is just Sunday`.
3. [ ] **Mid-week plan.** Build one: Today, Plan (week 1 only its days, week 2 all 7) and the watch all begin that day.
4. [ ] **22:00 edges.** Pick tomorrow before 22:00 and build after: it starts the day after tomorrow, no failure. A build before 21:00 for tomorrow: the 22:00 check adds tomorrow's run and sends its strength day to the GM2.
5. [ ] **Goal date.** A start 2+ weeks ahead moves the goal-date sheet's first Sunday and the estimate with it.

## Tapping a run on Plan opens its steps

In the Simulator and on the Duo outer screen (466×678 pt), Plan's week view on an active plan.

1. [ ] **Each run opens.** A tap on a planned, a missed and a skipped run opens its run page; a tap on a done run opens its activity page (a done extra run on a rest day too); a tap on an empty rest day does nothing. A run you added and a past strength day's Mark done work as before.
2. [ ] **Drag and scroll.** A long-press drag still moves a run, and a swipe still scrolls, without opening anything.
3. [ ] **Skip and back.** Skip a run from a page opened on Plan: you're back on Plan, on the same week, and the run shows skipped. Back from a run page also returns to the same week.
4. [ ] **Steps read clearly.** The run page shows the total time under the title, then Steps: numbered, each with a name (`Easy walk`), its length and heart-rate band (no band without heart-rate values), repeats under "Repeat N times". On the Duo outer screen the first steps show with little or no scrolling.

## Replacing a plan from the app

On Jas's phone (not checked in the Simulator: Metro wasn't running from the build's checkout).

1. [ ] **The pill fits.** On the Duo outer screen and another iPhone, Plan (active, then paused) shows a grey New plan pill last among the header pills, the same size as Pace, clear of the time badge.
2. [ ] **Replace an active plan.** New plan → the confirm says the plan stays in her history or is deleted → Start a new plan opens onboarding with her answers filled in → the build ends on Today with the new plan; Plan shows only the new plan's weeks.
3. [ ] **Replace a paused plan.** The same from a paused plan: the new plan is active, the paused one gone or retired.
4. [ ] **Old plans pile-up.** On main, against prod: `python -m backend.plan_cleanup --user-id <her id>` lists only replaced or finished plans she never trained on (dates, statuses and counts only); `--apply` removes them, and a second `--apply` says `0 old plans removed`.
5. [ ] **The watch follows.** After a replace, the build's sync leaves only the new plan's `Cadence · ` runs on the watch for tomorrow plus 6 days.
6. [ ] **Send history copied.** Right after the release (before any plan is deleted), `SELECT COUNT(*)` on `strength_pushes` and `strength_push_history` match.

## Other to-dos

- [ ] **Alarm emails.** Find why `cadence-nightly-errors` keeps emailing: `aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 7d` (and `cadence-nightly-starter`), then hand the cause to a build session.
- [ ] **ADR-009** in the vault: a missed or skipped run is handled in plain code; the nightly coach is asked only for the Sunday review once plain-code easing lands.
- [ ] **Linear.** Archive the Done cards (Done filter, ⌘A, Archive) so new cards can be filed; optionally turn on auto-archive.
- [ ] **Spare branch.** Delete `claude/CAD-133-goal-date-estimate` on GitHub's Branches page.
