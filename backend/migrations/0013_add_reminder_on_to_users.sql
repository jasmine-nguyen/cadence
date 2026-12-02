-- Whether the daily reminder is on, apart from its time, so switching it off keeps the time she picked.
ALTER TABLE users ADD COLUMN reminder_on INTEGER NOT NULL DEFAULT 0;
-- Until now a saved time meant on.
UPDATE users SET reminder_on = 1 WHERE reminder_time IS NOT NULL;
