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

## Login and the app's server (CAD-35)

After the release, follow "App server → First time" in `backend/README.md`.

1. [ ] **Sign up.** `sign-up` with the AWS CLI sends an email code; `confirm-sign-up` with it succeeds.
2. [ ] **Log in.** `initiate-auth --auth-flow USER_PASSWORD_AUTH` returns an ID token.
3. [ ] **Your profile.** `curl` the `me` address with the ID token: 200 and your profile (your email, `Australia/Melbourne`, `km`).
4. [ ] **No login.** The same `curl` without the `Authorization` header gives 401.
5. [ ] **A stranger.** Sign up a second test account and call it with that token: 403, and `users` still holds one row. Delete that account afterwards (`aws cognito-idp admin-delete-user`).
6. [ ] **The nightly job still runs** (exactly one user).

## Known gaps (not bugs, so don't fail a check on these)

- A run you start yourself (not from the plan) only prints as `extra` and isn't saved yet. Fixed by https://linear.app/hello-jasmine/issue/CAD-65/save-unplanned-runs-as-one-off-workouts
- Indoor runs print as `Sport 101`. Fixed by https://linear.app/hello-jasmine/issue/CAD-66/indoor-runs-show-as-sport-101-instead-of-indoor-run
- A run finished after the 22:00 check stays `missed`. Only today is checked, so it changes to done only if the check is run again for that day.
