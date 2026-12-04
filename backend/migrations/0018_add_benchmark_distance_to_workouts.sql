-- A done 5-min benchmark's result: the distance (whole metres) covered in its 5-minute steady effort lap.
-- Written by backend/benchmark_results.py only when the lap layout matches the plan exactly; null otherwise.
-- Health data: never print or log it.
ALTER TABLE workouts ADD COLUMN benchmark_distance_m INTEGER;
