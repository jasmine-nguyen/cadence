-- The days her period started, logged in the app: one row per user per day, nothing else about the cycle.
-- Health data: never print or log a row, and keep its dates out of errors.
CREATE TABLE period_starts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    start_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, start_date)
);
