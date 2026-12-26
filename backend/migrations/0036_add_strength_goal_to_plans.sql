-- What she wants from strength (onboarding's strength step; backend/weekly_split.py's STRENGTH_GOALS): support her
-- running, or tone without bulk. Plans made before this read as running.
ALTER TABLE plans ADD COLUMN strength_goal TEXT NOT NULL DEFAULT 'running'
    CHECK (strength_goal IN ('running', 'tone'));
