-- Why a strength day's weights (and, with the tone goal, reps) are what they are: set by the nightly check from what
-- she lifted last time (backend/strength_progression.py). Shape:
--   {"held": bool, "exercises": {"<exercise id>": {"reason": code, "weightKg": n, "reps": n|null}}}
-- `held`: the day fell in an easier few days (recovery, cycle or pain), so a miss on it never counts. NULL: not set
-- (days from before this column, or never progressed), read as not held. Health data: never logged.
ALTER TABLE workouts ADD COLUMN strength_progress_json TEXT;
