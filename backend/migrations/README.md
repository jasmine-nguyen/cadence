# Migrations

Numbered SQL files that build the database layout. Each release (merge to `main`)
applies pending ones to Turso before the new code goes live; locally, run
`python -m backend.db` from the repo root. With Turso keys in `.env` (the main
checkout) that's prod: run it there only on `main` after `git pull --ff-only`, only once main's tests are green, when
`git fetch origin && test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"`
passes (else stop) and `git status --porcelain` prints nothing, or a branch's
unmerged (or an unpushed or uncommitted) migration lands in prod and the release
skips the reviewed version. Try a new
migration in a worktree (no `.env`, no `TURSO_*` in the shell), where it goes to
the local file.

- Each file must work with the code already live (additive changes only): the old
  code runs on the new database for a moment, and longer if the release fails after
  the migration.
- Name each file `NNNN_what_it_does.sql`, e.g. `0001_create_runs.sql`: four digits,
  then lowercase letters, digits and `_`. Numbers are unique.
- One file per change. Files are applied in number order, once each, and each file
  is all-or-nothing: if any statement fails, nothing in that file is kept.
  The runner adds the transaction, so files never contain `BEGIN`, `COMMIT`,
  `ROLLBACK` or `SAVEPOINT` (the runner refuses them).
- Never edit a file that has been applied anywhere (your Mac or Turso). Add a new
  one instead.
- The `schema_migrations` table records which files have been applied; the runner
  creates it, so it needs no file here.

## 0038: every session in one `workouts` table (the one deliberate break)

`0038_move_sessions_into_one_workouts_table.sql` moves runs, watch walks and strength days into one `workouts` table
(types from `workout_types`, `completed` for `done`, renamed duration and benchmark columns) and adds the
`run_workouts` view. It breaks the additive rule on purpose: the old code can't read the new layout, so between the
migration and the new Lambdas going live (a few minutes of the release) the app may show errors and the server can
fail. It was done once, while there were few sessions, so every kind of session lives in one place.

The old tables are kept, renamed, as a read-only safety copy: `legacy_workouts` and `legacy_strength_workouts`
(nothing writes them; removing a plan deletes its rows there too; a later card drops them). `feedback` and
`strength_pushes` are rebuilt in place to point at the new table, so they have no copy: the backup covers them.

Before merging (Jas, from a worktree with no `.env`; both copies hold health data, delete them afterwards):

1. Take a fresh Turso backup and check it opens.
2. Rehearse on a local export: `turso db shell cadence .dump > copy.sql && sqlite3 copy.db < copy.sql`, then
   `python -m backend.workouts_move_check rehearse --database copy.db` must end `all counts match` (add
   `--counts-only` to leave the km and seconds out). It moves a temp copy; `copy.db` itself stays as it was.
3. Rehearse on Turso itself (its own ALTER TABLE): `turso db create cadence-rehearsal --from-db cadence`, then with
   `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` for that copy (`turso db show cadence-rehearsal --url`,
   `turso db tokens create cadence-rehearsal`) set in the shell: `python -m backend.db --require-turso`, then
   `python -m backend.workouts_move_check check`. Check the CLI's flags with `turso db create --help` first.
4. Delete `copy.sql`, `copy.db` and the Turso copy (`turso db destroy cadence-rehearsal`).

Release: merge in the daytime, well before the 22:00 check. Right after it (main checkout, prod `.env`):
`python -m backend.workouts_move_check check` must end `all counts match` (run it before any session changes: a run
saved or skipped since shows as a difference). Then open Today, Plan, Activities and Insights, and watch that night's
check.

Roll back: the runner only goes forward, so restore the backup taken just before the merge and revert the PR (a
release of the revert brings back the old code). Anything saved since the backup is lost.

## 0040: the five-step effort rating and its bridge triggers

`workouts.effort_rating` holds her rating on the COROS watch's five steps; 0040 copies `feedback.felt` across (easy is
light, just right moderate, hard hard). The old code keeps running for a while after the migration and writes only
`feedback.felt`, so two triggers on `feedback` (`feedback_felt_sets_effort_rating_on_insert` and `…_on_update`) copy
each old-style write into `effort_rating`, leaving a saved rating whose nearest old one already matches (Max Effort
for `hard`). The new code still writes the nearest old rating to `feedback.felt` (it can't be empty). The later card
that removes `feedback.felt` must drop both triggers (and `feedback_by_user_felt`) in the same migration.

Rehearse it on a Turso copy before merging, as for 0038: its `ALTER TABLE` and `CREATE TRIGGER` must apply there.
