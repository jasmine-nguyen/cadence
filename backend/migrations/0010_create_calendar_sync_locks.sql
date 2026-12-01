-- One watch update at a time per user (backend/calendar_sync.py): the nightly check and a check-in's re-plan can
-- both sync at 22:00, and two syncs reading the calendar before either writes would add the same run twice.
-- A row is the lock; token says whose it is. A row older than a few minutes is from a sync that stopped.
CREATE TABLE calendar_sync_locks (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    token TEXT NOT NULL,
    locked_at TEXT NOT NULL
);
