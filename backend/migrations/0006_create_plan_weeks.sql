-- One row per week of a plan, saved with the plan by backend/plan_generation.py.
-- title is the coach's short week name shown in the app ("Ease back in"); NULL when a plan has none.
CREATE TABLE plan_weeks (
    plan_id TEXT NOT NULL REFERENCES plans(id),
    week INTEGER NOT NULL CHECK (week >= 1),
    title TEXT,
    phase TEXT,
    deload INTEGER NOT NULL DEFAULT 0 CHECK (deload IN (0, 1)),
    focus TEXT,
    PRIMARY KEY (plan_id, week)
);
