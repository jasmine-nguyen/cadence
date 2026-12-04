-- Every strength workout sent to her GM2, recorded before it's sent: Speediance doesn't de-duplicate a repeated push,
-- can't date one and has no delete, so this record is what stops a second copy. plan_hash is the sent workout's
-- sha256; a changed workout for the same day is sent again as a new version (A, B, then A again is version 3).
CREATE TABLE strength_pushes (
  id                  TEXT PRIMARY KEY,
  user_id             TEXT NOT NULL REFERENCES users(id),
  strength_workout_id TEXT NOT NULL REFERENCES strength_workouts(id),
  scheduled_date      TEXT NOT NULL,
  name                TEXT NOT NULL,
  plan_hash           TEXT NOT NULL,
  version             INTEGER NOT NULL,
  status              TEXT NOT NULL CHECK (status IN ('sending','sent','failed')),
  created_at          TEXT NOT NULL,
  error               TEXT
);
CREATE UNIQUE INDEX one_push_per_day_and_version ON strength_pushes(user_id, scheduled_date, version);
