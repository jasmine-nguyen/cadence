-- What the planner said about each run and the whole plan, for the app's WHY TODAY screen and later adjustments.
-- why_today: the run's one-line reason. session_type: the planner's kind of run (easy_run, intervals, benchmark…),
-- finer than workouts.type. plans.rationale: the plan's short explanation. Written by backend/plan_generation.py.
ALTER TABLE workouts ADD COLUMN why_today TEXT;
ALTER TABLE workouts ADD COLUMN session_type TEXT;
ALTER TABLE plans ADD COLUMN rationale TEXT;
