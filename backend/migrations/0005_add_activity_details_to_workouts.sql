-- What the Activities screens show about a done run. actual_started_at: when it started, ISO Melbourne time with
-- its UTC offset. actual_splits_json: its per-km splits from COROS lap data. Written by backend/workout_results.py.
ALTER TABLE workouts ADD COLUMN actual_started_at TEXT;
ALTER TABLE workouts ADD COLUMN actual_splits_json TEXT;
