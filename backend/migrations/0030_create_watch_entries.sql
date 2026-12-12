-- The fingerprint of the steps each Cadence entry on her watch holds (backend/calendar_sync.py). Additive.
CREATE TABLE watch_entries (
    user_id TEXT NOT NULL REFERENCES users(id),
    scheduled_date TEXT NOT NULL,
    coros_name TEXT NOT NULL,
    steps_hash TEXT NOT NULL,
    PRIMARY KEY (user_id, scheduled_date, coros_name)
);
