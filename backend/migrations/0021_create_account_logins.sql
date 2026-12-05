-- Each person's COROS and Speediance login, one row per service. login_enc is a Fernet token (key: CADENCE_CREDS_KEY
-- in the secret) of JSON {user_id, service, email, password, region}: a leaked table alone exposes nothing, and a
-- row copied onto another user or service is refused when read.
CREATE TABLE account_logins (
  user_id      TEXT NOT NULL REFERENCES users(id),
  service      TEXT NOT NULL CHECK (service IN ('coros','speediance')),
  login_enc    TEXT NOT NULL,
  connected_at TEXT NOT NULL,
  PRIMARY KEY (user_id, service)
);
