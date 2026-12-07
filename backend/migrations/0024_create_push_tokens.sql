-- Each phone the daily reminder goes to: one row per Expo push token, so a person on two phones gets it on both.
-- The token is the key, so a phone belongs to one person at a time. Never returned or logged.
-- users.push_token stays (additive migration: the old code reads it until the release goes live) but is no longer
-- read or written; a token the old code saves in that window is registered again at the app's next start.
CREATE TABLE push_tokens (
  token      TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL
);
CREATE INDEX push_tokens_user_id ON push_tokens (user_id);
-- The old code cleared a token off every other user before saving it, so each token is on one row at most.
INSERT INTO push_tokens (token, user_id, created_at)
  SELECT push_token, id, strftime('%Y-%m-%dT%H:%M:%fZ', 'now') FROM users WHERE push_token IS NOT NULL
  ON CONFLICT (token) DO NOTHING;
