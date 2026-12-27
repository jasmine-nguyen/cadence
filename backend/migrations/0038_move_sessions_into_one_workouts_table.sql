-- Every session in one `workouts` table, one row each: type `run`, `walk` (a normal walk from the watch, never a
-- walk-run) or `strength`, the kind in `session_type`, `completed` for a done session. The one deliberate break of
-- the additive rule (README.md): the old code can't read this layout.
--
-- Order matters with foreign keys on: renaming a table repoints the links to it, and index names are database-wide.
-- So: drop the old indexes, rename the old tables (kept as the safety copy, never written again), build the new
-- table, copy, then rebuild feedback and strength_pushes so they point at the new table.

-- The allowed session types: a new kind of session is one added row, not a table rebuild.
CREATE TABLE workout_types (type TEXT PRIMARY KEY);
INSERT INTO workout_types (type) VALUES ('run'), ('walk'), ('strength');

DROP INDEX one_live_workout_per_day;
DROP INDEX workouts_by_plan;
DROP INDEX one_live_strength_workout_per_day;

ALTER TABLE workouts RENAME TO legacy_workouts;
ALTER TABLE strength_workouts RENAME TO legacy_strength_workouts;

CREATE TABLE workouts (
  id                        TEXT PRIMARY KEY,
  user_id                   TEXT NOT NULL REFERENCES users(id),
  plan_id                   TEXT REFERENCES plans(id),        -- null = a one-off (added in the app or from the watch)
  adjustment_id             TEXT REFERENCES adjustments(id),  -- null = from the original plan
  created_at                TEXT NOT NULL,
  type                      TEXT NOT NULL REFERENCES workout_types(type),
  session_type              TEXT,                             -- easy_run, walk_run, … for runs; legs or upper_core
  scheduled_date            TEXT NOT NULL,
  title                     TEXT NOT NULL,
  why_today                 TEXT,
  status                    TEXT NOT NULL CHECK (status IN ('planned','completed','skipped','missed','replaced')),
  skip_reason               TEXT CHECK (skip_reason IN ('not-up-to-it','too-busy','injury')),
  steps_json                TEXT,                             -- run steps, or the GM2 workout for strength
  planned_duration_seconds  INTEGER,
  planned_distance_km       REAL,
  actual_started_at         TEXT,
  actual_duration_seconds   INTEGER,
  actual_distance_km        REAL,
  actual_avg_hr             INTEGER,
  actual_splits_json        TEXT,
  benchmark_distance_metres INTEGER,
  coros_name                TEXT,
  coros_activity_id         TEXT UNIQUE,
  CHECK (type <> 'strength' OR session_type IN ('legs','upper_core'))
);

INSERT INTO workouts (id, user_id, plan_id, adjustment_id, created_at, type, session_type, scheduled_date, title,
                      why_today, status, skip_reason, steps_json, planned_duration_seconds, planned_distance_km,
                      actual_started_at, actual_duration_seconds, actual_distance_km, actual_avg_hr,
                      actual_splits_json, benchmark_distance_metres, coros_name, coros_activity_id)
  SELECT id, user_id, plan_id, adjustment_id, created_at,
         CASE WHEN watch_walk = 1 THEN 'walk' ELSE 'run' END,
         CASE WHEN watch_walk = 1 THEN session_type
              ELSE COALESCE(session_type, CASE type WHEN 'walk' THEN 'walk_run' WHEN 'long' THEN 'long_easy_run' END)
         END,
         scheduled_date, title, why_today,
         CASE status WHEN 'done' THEN 'completed' ELSE status END,
         skip_reason, steps_json, planned_duration_s, planned_distance_km,
         actual_started_at, actual_duration_s, actual_distance_km, actual_avg_hr,
         actual_splits_json, benchmark_distance_m, coros_name, coros_activity_id
  FROM legacy_workouts;

INSERT INTO workouts (id, user_id, plan_id, adjustment_id, created_at, type, session_type, scheduled_date, title,
                      why_today, status, steps_json, planned_duration_seconds)
  SELECT id, user_id, plan_id, NULL, created_at, 'strength', focus, scheduled_date, title,
         why_today, CASE status WHEN 'done' THEN 'completed' ELSE status END, plan_json, session_minutes * 60
  FROM legacy_strength_workouts;

-- Not kept as a copy: rebuilt in place (the backup covers them).
CREATE TABLE feedback_new (
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id),
  workout_id TEXT NOT NULL UNIQUE REFERENCES workouts(id),
  felt       TEXT NOT NULL CHECK (felt IN ('easy','just_right','hard')),
  note       TEXT,
  created_at TEXT NOT NULL,
  hurts_at   TEXT
);
INSERT INTO feedback_new (id, user_id, workout_id, felt, note, created_at, hurts_at)
  SELECT id, user_id, workout_id, felt, note, created_at, hurts_at FROM feedback;
DROP TABLE feedback;
ALTER TABLE feedback_new RENAME TO feedback;
CREATE INDEX feedback_by_user_felt ON feedback(user_id, felt, workout_id);

CREATE TABLE strength_pushes_new (
  id             TEXT PRIMARY KEY,
  user_id        TEXT NOT NULL REFERENCES users(id),
  workout_id     TEXT NOT NULL REFERENCES workouts(id),
  scheduled_date TEXT NOT NULL,
  name           TEXT NOT NULL,
  plan_hash      TEXT NOT NULL,
  version        INTEGER NOT NULL,
  status         TEXT NOT NULL CHECK (status IN ('sending','sent','failed')),
  created_at     TEXT NOT NULL,
  error          TEXT
);
INSERT INTO strength_pushes_new (id, user_id, workout_id, scheduled_date, name, plan_hash, version, status,
                                 created_at, error)
  SELECT id, user_id, strength_workout_id, scheduled_date, name, plan_hash, version, status, created_at, error
  FROM strength_pushes;
DROP TABLE strength_pushes;
ALTER TABLE strength_pushes_new RENAME TO strength_pushes;
CREATE UNIQUE INDEX one_push_per_day_and_version ON strength_pushes(user_id, scheduled_date, version);

-- One live plan session per type a day (one-offs exempt); the week rules keep runs and strength days apart.
CREATE UNIQUE INDEX one_live_workout_per_day
  ON workouts(user_id, scheduled_date, type)
  WHERE plan_id IS NOT NULL AND status IN ('planned','completed');
CREATE INDEX workouts_by_plan ON workouts(plan_id, scheduled_date);

-- Runs only: every running number reads this, so walks and strength days never count as running.
CREATE VIEW run_workouts AS SELECT * FROM workouts WHERE type = 'run';
