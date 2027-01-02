-- When the nightly check removed a sent workout that no longer belongs from her GM2 (backend/gym_workout_removals.py),
-- or found it already gone. NULL = still on the machine, or never tried; a set row is never tried again.
ALTER TABLE strength_push_history ADD COLUMN removed_at TEXT;
