-- When the worker claimed a running check-in (backend/check_in.py): AWS can deliver its event twice, and only the
-- first delivery may ask the coach. Null until claimed.
ALTER TABLE check_ins ADD COLUMN claimed_at TEXT;
