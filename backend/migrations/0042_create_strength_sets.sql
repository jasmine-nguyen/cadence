-- What she did on the GM2 in a Cadence strength session, one row per set, read from Speediance's session detail by
-- the nightly check (backend/strength_results.py). Weights and volumes are stored as received, in Speediance's own
-- unit, unconfirmed (lb per the pinned tool's push docstring): converted on read (SPEEDIANCE_WEIGHT_TO_KG). On a
-- two-handle exercise the weight may be per handle (unconfirmed) while the set's volume counts both hands.
-- reps_done NULL = not counted (a bodyweight exercise); 0 = a weighted set she didn't do. Health data: never logged.
CREATE TABLE strength_sets (
  workout_id     TEXT NOT NULL REFERENCES workouts(id),
  user_id        TEXT NOT NULL REFERENCES users(id),
  scheduled_date TEXT NOT NULL,
  exercise_index INTEGER NOT NULL,  -- order in the session, from 0
  set_index      INTEGER NOT NULL,  -- order in the exercise, from 0
  exercise_id    INTEGER NOT NULL,  -- Speediance's actionLibraryGroupId
  exercise_name  TEXT NOT NULL,
  target_reps    INTEGER,
  reps_done      INTEGER,
  weight_raw     REAL NOT NULL,     -- the weight most reps were done at; 0 = bodyweight or not done
  volume_raw     REAL,              -- the set's capacity
  PRIMARY KEY (workout_id, exercise_index, set_index)
);

CREATE INDEX strength_sets_by_exercise ON strength_sets(user_id, exercise_id, scheduled_date);

-- A strength session's total volume as received (Speediance's unit, as above).
ALTER TABLE workouts ADD COLUMN strength_volume_raw REAL;
