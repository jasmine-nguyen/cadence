-- One row per pace change she asked for from Plan (backend/pace_change.py): the coach re-plans the weeks from next
-- Monday at the new progression and run cap, on the plan-build Lambda.
-- adjustment_id links the saved change (an 'app_edit' adjustment), set in the same transaction as it: that link is how
-- "the plan already changed today" sees a pace change. summary_json holds the week totals before and after, the goal
-- shift and the new goal date, nothing else.
CREATE TABLE pace_changes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    plan_id TEXT NOT NULL REFERENCES plans(id),
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    progression TEXT NOT NULL CHECK (progression IN ('habit', 'balanced', 'goal_date')),
    max_run_min INTEGER CHECK (max_run_min BETWEEN 20 AND 180),
    adjustment_id TEXT REFERENCES adjustments(id),
    summary_json TEXT,
    goal_shift_days INTEGER CHECK (goal_shift_days IN (0, 7, 14)),
    claimed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- One pace change at a time per user: a second paid call can't start while one runs.
CREATE UNIQUE INDEX one_running_pace_change ON pace_changes(user_id) WHERE status = 'running';

-- Her newest pace change (GET /plan/pace, polled while one runs).
CREATE INDEX pace_changes_by_user ON pace_changes(user_id, created_at);
