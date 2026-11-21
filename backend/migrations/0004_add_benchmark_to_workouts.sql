-- The kind of session a workout is (plan generation's session_type, e.g. 'benchmark'), and the
-- metres covered in a done benchmark's 5-minute effort, saved by the nightly check.
ALTER TABLE workouts ADD COLUMN session_type TEXT;
ALTER TABLE workouts ADD COLUMN benchmark_distance_m INTEGER;
