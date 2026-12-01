-- One row per missed-runs check-in (backend/check_in.py): dismissed ("I'm fine") or a coach re-plan she started.
-- missed_through is the last missed run it answered: only misses after it count towards the next check-in.
-- reason is health data (e.g. an injury): only the background worker reads it, never a reply or a log.
-- summary_json holds the coming 7 days' run counts before and after the change, nothing else.
CREATE TABLE check_ins (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    plan_id TEXT NOT NULL REFERENCES plans(id),
    status TEXT NOT NULL CHECK (status IN ('dismissed', 'running', 'done', 'failed')),
    reason TEXT CHECK (reason IN ('busy', 'low-energy', 'injury')),
    missed_through TEXT NOT NULL,
    missed_count INTEGER NOT NULL,
    summary_json TEXT,
    goal_shift_days INTEGER CHECK (goal_shift_days IN (0, 7, 14)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- One re-plan at a time per user: a second paid call can't start while one runs.
CREATE UNIQUE INDEX one_running_check_in ON check_ins(user_id) WHERE status = 'running';
