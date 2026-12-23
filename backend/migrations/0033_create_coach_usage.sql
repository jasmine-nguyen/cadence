-- One row per paid coach job a person who isn't exempt from the usage limits started (`backend/coach_limits.py`):
-- plan builds, check-ins, pace changes, strength fills and Sunday reviews. Exempt people (the secret's
-- CADENCE_INVITED_EMAILS) get no rows. user_id is the login's Cognito `sub` (users.id).
-- No link to a plan: plan cleanup and the README's removal steps never delete these rows, so a count can't be reset.
-- `allowed` is the limit guard: a claim writes NULL when a limit is reached, so its whole batch rolls back.
CREATE TABLE coach_usage (
  id         TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id),
  kind       TEXT NOT NULL CHECK (kind IN ('plan_build','check_in','pace_change','strength_fill','sunday_review')),
  job_id     TEXT,             -- the build's, check-in's or pace change's row id; NULL for the other kinds
  month      TEXT NOT NULL,    -- the Melbourne YYYY-MM at created_at
  night      TEXT,             -- sunday_review only: the Melbourne date
  allowed    INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX coach_usage_by_month ON coach_usage(month);
CREATE INDEX coach_usage_by_user ON coach_usage(user_id, kind, created_at);
CREATE UNIQUE INDEX one_claim_a_job ON coach_usage(job_id) WHERE job_id IS NOT NULL;
CREATE UNIQUE INDEX one_sunday_review_a_night ON coach_usage(user_id, night) WHERE kind = 'sunday_review';
