-- Her GM2 strength days, saved with a new plan (workouts.type has no strength, and rebuilding it isn't additive).
-- focus follows plan_validation.strength_focus(title); plan_json is the coach's workout in speediance-cli's plan
-- format, NULL until the coach has written it.
CREATE TABLE strength_workouts (
  id             TEXT PRIMARY KEY,
  user_id        TEXT NOT NULL REFERENCES users(id),
  plan_id        TEXT NOT NULL REFERENCES plans(id),
  scheduled_date TEXT NOT NULL,
  focus          TEXT NOT NULL CHECK (focus IN ('legs','upper_core')),
  title          TEXT NOT NULL,
  why_today      TEXT,
  plan_json      TEXT,
  status         TEXT NOT NULL CHECK (status IN ('planned','done','skipped','replaced')),
  created_at     TEXT NOT NULL
);
CREATE UNIQUE INDEX one_live_strength_workout_per_day
  ON strength_workouts(user_id, scheduled_date) WHERE status IN ('planned','done');
