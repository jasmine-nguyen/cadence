-- Her onboarding background, saved on her profile so a later new plan can start from it. Empty by default.
-- injuries_json is a JSON list of the app's injury choices, e.g. ["knee"]; [] for none.
ALTER TABLE users ADD COLUMN running_background TEXT CHECK (running_background IN ('getting-back', 'new', 'occasional'));
ALTER TABLE users ADD COLUMN runs_per_week_now INTEGER CHECK (runs_per_week_now BETWEEN 0 AND 7);
ALTER TABLE users ADD COLUMN injuries_json TEXT;

-- One row per plan build started from the app (backend/plan_generation_runs.py); the app follows its step.
-- goal_json holds age and injuries (health data): only the background build reads it, never a reply or a log.
CREATE TABLE plan_generation_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    step TEXT NOT NULL CHECK (step IN ('analysing', 'paces', 'scheduling', 'syncing')),
    goal_json TEXT NOT NULL,
    plan_id TEXT REFERENCES plans(id),
    watch_synced INTEGER CHECK (watch_synced IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- One build at a time per user: a second paid call can't start while one runs.
CREATE UNIQUE INDEX one_running_plan_generation ON plan_generation_runs(user_id) WHERE status = 'running';
