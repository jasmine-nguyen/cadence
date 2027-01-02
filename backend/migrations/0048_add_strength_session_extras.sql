-- More of what the GM2 recorded in a Cadence strength session, read from the same session list and detail as its
-- sets (backend/strength_results.py). NULL = not recorded (the machine sends 0 or nothing for that).
-- Health data: never logged, never sent to the coach.

-- The session's calories as the list row sends them (kcal, unconfirmed).
ALTER TABLE workouts ADD COLUMN strength_calories INTEGER;
-- When the calories, heart rates and scores were read (even when none were recorded), so the backfill fills in a
-- session saved before these columns only once. NULL: not read yet.
ALTER TABLE workouts ADD COLUMN strength_extras_saved_at TEXT;

-- The set's top heart rate (bpm).
ALTER TABLE strength_sets ADD COLUMN max_heart_rate REAL;
-- The exercise's form scores (control, left and right balance, steadiness), the same on every set of that exercise.
-- Their scale is unconfirmed; balance is missing on rope exercises, all three on bodyweight ones.
ALTER TABLE strength_sets ADD COLUMN force_control_score INTEGER;
ALTER TABLE strength_sets ADD COLUMN bilateral_balance_score INTEGER;
ALTER TABLE strength_sets ADD COLUMN amplitude_stable_score INTEGER;
