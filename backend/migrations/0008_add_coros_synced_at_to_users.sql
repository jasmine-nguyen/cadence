-- UTC ISO time of the last successful watch sync, NULL = never. Set by backend/calendar_sync.py
-- after every finished real sync; the app warns on Today and in Settings when it's over 26 hours old.
ALTER TABLE users ADD COLUMN coros_synced_at TEXT;
