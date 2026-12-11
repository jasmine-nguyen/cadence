-- The strength session length she picked for the plan (minutes: 20, 30 or 45; backend/weekly_split.py), and on each
-- strength day the length its plan_json was written for. Plans and days from before the choice count as 30.
ALTER TABLE plans ADD COLUMN strength_session_minutes INTEGER NOT NULL DEFAULT 30;
ALTER TABLE strength_workouts ADD COLUMN session_minutes INTEGER NOT NULL DEFAULT 30;
