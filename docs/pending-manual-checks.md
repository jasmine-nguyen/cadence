# Pending manual checks

Checks to try by hand on the real data once the app has a saved plan. Tick each one off, and note anything that's wrong.

## Before you start

- [ ] A plan is saved in the real (Turso) database, with a workout planned for the day you test. Today the database has no workouts at all, so none of the checks below can run yet.
- [ ] Your watch has synced in the COROS app. A run doesn't show up for Cadence until COROS has it (on 22 Nov, yesterday's run was missing until a sync).
- [ ] Run commands from the main checkout (`~/src/cadence`), where the `.env` with the Turso and COROS keys lives. A worktree has no `.env`, so it quietly uses an empty local database.

Command for every check:

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.nightly
```

## Save each night's results (CAD-58, PR #36)

https://github.com/jasmine-nguyen/cadence/pull/36

1. [ ] **A planned run is saved as done.** On a day you finish a run you started from Cadence's calendar entry on the watch, run the command.
   - The output starts with `database: turso`.
   - It ends with `saved: 1 done, 0 missed`, before the planner line.
   - That day's workout reads `done` in the database, with the same time, distance and average heart rate as the COROS app.
2. [ ] **Running it twice changes nothing.** Run the command again the same evening.
   - No error.
   - The workout's saved values are the same.
   - The last line (planner needed or not) is the same.
3. [ ] **A run started from Runna's entry doesn't count.** On a day you start the run from Runna's calendar entry, not Cadence's:
   - Cadence's workout is saved `missed`.
   - The run shows only as an `extra` line.
   - That's expected until Runna is disconnected.

## Review a generated 5K plan (CAD-15)

One paid Claude call (likely under US$1). Run it from the main checkout, where `.env` has `CLAUDE_API_KEY`. It saves nothing.

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation
```

1. [ ] **Three phases.** Weeks 1–4 are walk/run and easy runs only; weeks 5–7 add longer easy runs and strides (at most one fartlek); weeks 8–10 have one simple interval session a week.
2. [ ] **Slow growth.** Each week's running minutes are at most 10% above the week before (15–20% only while under about 60 min).
3. [ ] **A deload week** every 3–5 weeks, with fewer minutes and no hard work.
4. [ ] **5-minute walks.** Every run starts and ends with a 5-minute walk.
5. [ ] **At most one interval or fartlek session a week.**
6. [ ] **4 runs a week**, never more than two days in a row.
7. [ ] **No pace targets**: time and heart rate only.
8. [ ] **WHY TODAY tone.** Each line is 1–2 sentences, supportive but honest, no generic praise.
9. [ ] **Feels right to you.** Not too aggressive for where you are now. If anything is off, note it so the prompt can be tuned and run again.

## Known gaps (not bugs, so don't fail a check on these)

- A run you start yourself (not from the plan) only prints as `extra` and isn't saved yet. Fixed by https://linear.app/hello-jasmine/issue/CAD-65/save-unplanned-runs-as-one-off-workouts
- Indoor runs print as `Sport 101`. Fixed by https://linear.app/hello-jasmine/issue/CAD-66/indoor-runs-show-as-sport-101-instead-of-indoor-run
- A run finished after the 22:00 check stays `missed`. Only today is checked, so it changes to done only if the check is run again for that day.
