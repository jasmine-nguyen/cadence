-- Her strength achievements, found by the nightly check in her saved GM2 results (backend/strength_achievements.py):
-- a new best on an exercise, a sessions milestone, a streak of fully done strength weeks, or a big gain since her first
-- week. One row per achievement (achievement_key), so a rerun adds nothing. Weights are raw Speediance values (its own
-- unit, unconfirmed), converted only when worded (SPEEDIANCE_WEIGHT_TO_KG). Health data: never logged.
-- workout_id has no foreign key on purpose: removing a plan (backend/plan_cleanup.py) deletes its workouts, and the
-- achievement stays with its own date and exercise.
CREATE TABLE strength_achievements (
  id                  TEXT PRIMARY KEY,
  user_id             TEXT NOT NULL REFERENCES users(id),
  kind                TEXT NOT NULL CHECK (kind IN ('best','sessions','streak','gain')),
  achievement_key     TEXT NOT NULL,   -- e.g. best:<exercise id>:<workout id>, sessions:10, streak:<Monday>:<weeks>
  workout_id          TEXT,            -- the session that earned it; NULL for a streak
  achieved_on         TEXT NOT NULL,   -- the session's date, or a streak's last Sunday
  found_on            TEXT NOT NULL,   -- the Melbourne night it was found
  exercise_id         INTEGER,
  exercise_name       TEXT,
  weight_raw          REAL,
  reps                INTEGER,
  baseline_weight_raw REAL,            -- a gain's first-week weight
  count               INTEGER,         -- sessions done, or a streak's weeks
  rank                REAL NOT NULL,   -- higher = rarer, sent first
  state               TEXT NOT NULL DEFAULT 'quiet' CHECK (state IN ('pending','sent','quiet')),
  UNIQUE (user_id, achievement_key)
);

CREATE INDEX strength_achievements_by_state ON strength_achievements(user_id, state, found_on);
