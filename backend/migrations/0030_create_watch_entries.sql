-- What each Cadence entry on her watch holds (backend/calendar_sync.py): the sync tells entries apart by day and
-- name, and a name (title + whole minutes) can stay the same while the steps change (new heart-rate targets, a step
-- swapped for one of the same length). steps_hash is the fingerprint of the steps the sync sent; an entry whose
-- planned steps hash differently, or that has no row, is replaced. Additive: older code never reads it.
CREATE TABLE watch_entries (
    user_id TEXT NOT NULL REFERENCES users(id),
    scheduled_date TEXT NOT NULL,
    coros_name TEXT NOT NULL,
    steps_hash TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (user_id, scheduled_date, coros_name)
);
