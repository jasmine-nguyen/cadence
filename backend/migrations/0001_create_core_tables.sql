CREATE TABLE users (
  id                TEXT PRIMARY KEY,            -- Cognito sub
  email             TEXT NOT NULL UNIQUE,
  timezone          TEXT NOT NULL DEFAULT 'Australia/Melbourne',
  units             TEXT NOT NULL DEFAULT 'km' CHECK (units IN ('km','mi')),
  reminder_time     TEXT,                        -- '18:00', null = off
  shoe_threshold_km INTEGER,
  age INTEGER, weight_kg REAL, height_cm REAL,
  sex TEXT CHECK (sex IN ('female','male','na')),
  created_at        TEXT NOT NULL
);

CREATE TABLE plans (
  id            TEXT PRIMARY KEY,
  user_id       TEXT NOT NULL REFERENCES users(id),
  goal_type     TEXT NOT NULL CHECK (goal_type IN ('5k','10k','habit')),
  target_date   TEXT,
  days_per_week INTEGER NOT NULL CHECK (days_per_week BETWEEN 1 AND 7),
  status        TEXT NOT NULL CHECK (status IN ('active','paused','finished','replaced')),
  start_date    TEXT NOT NULL,
  weeks_total   INTEGER NOT NULL,
  paused_until  TEXT,                            -- null = until resumed
  created_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX one_active_plan ON plans(user_id) WHERE status IN ('active','paused');

CREATE TABLE life_events (
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id),
  kind       TEXT NOT NULL CHECK (kind IN ('sick','period','injury')),
  start_date TEXT NOT NULL,
  end_date   TEXT,                               -- null = ongoing
  created_at TEXT NOT NULL
);

CREATE TABLE adjustments (
  id            TEXT PRIMARY KEY,
  user_id       TEXT NOT NULL REFERENCES users(id),
  plan_id       TEXT NOT NULL REFERENCES plans(id),
  life_event_id TEXT REFERENCES life_events(id),
  source        TEXT NOT NULL CHECK (source IN ('nightly','app_edit','check_in')),
  kind          TEXT NOT NULL CHECK (kind IN ('sick','period','skip','pause','missed','fatigue','reschedule')),
  reason        TEXT NOT NULL,                   -- shown as WHY TODAY
  used_ai       INTEGER NOT NULL CHECK (used_ai IN (0,1)),
  created_at    TEXT NOT NULL
);

CREATE TABLE workouts (
  id                 TEXT PRIMARY KEY,
  user_id            TEXT NOT NULL REFERENCES users(id),
  plan_id            TEXT REFERENCES plans(id),        -- null = ad-hoc run
  adjustment_id      TEXT REFERENCES adjustments(id),  -- null = from the original plan
  scheduled_date     TEXT NOT NULL,
  type               TEXT NOT NULL CHECK (type IN ('run','walk','long')),
  title              TEXT NOT NULL,
  steps_json         TEXT,
  planned_duration_s INTEGER,
  planned_distance_km REAL,
  status             TEXT NOT NULL CHECK (status IN ('planned','done','skipped','missed','replaced')),
  skip_reason        TEXT CHECK (skip_reason IN ('not-up-to-it','too-busy','injury')),
  coros_name         TEXT,
  coros_activity_id  TEXT UNIQUE,
  actual_distance_km REAL,
  actual_duration_s  INTEGER,
  actual_avg_hr      INTEGER,
  created_at         TEXT NOT NULL
);
CREATE UNIQUE INDEX one_live_workout_per_day
  ON workouts(user_id, scheduled_date)
  WHERE plan_id IS NOT NULL AND status IN ('planned','done');  -- ad-hoc runs are exempt
CREATE INDEX workouts_by_plan ON workouts(plan_id, scheduled_date);

CREATE TABLE feedback (
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id),
  workout_id TEXT NOT NULL UNIQUE REFERENCES workouts(id),
  felt       TEXT NOT NULL CHECK (felt IN ('easy','just_right','hard')),
  note       TEXT,
  created_at TEXT NOT NULL
);
