-- The first paused day (ISO date), NULL when the plan isn't paused. Set by backend/plan_pause.py;
-- resume moves the remaining planned runs by (resume day - paused_on) days.
ALTER TABLE plans ADD COLUMN paused_on TEXT;
