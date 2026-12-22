-- Every strength workout ever sent to her GM2, kept when its plan is deleted. The GM2 can't delete or de-duplicate a
-- workout, but removing a plan she never trained on deletes its strength_pushes rows (they point at its strength
-- days), so this copy (no link to a plan or strength day) is what the nightly push reads for "already sent" and the
-- next version. Each row has the same id as its strength_pushes row and is written in the same batch; the error
-- text stays in strength_pushes only.
CREATE TABLE strength_push_history (
  id             TEXT PRIMARY KEY,
  user_id        TEXT NOT NULL REFERENCES users(id),
  scheduled_date TEXT NOT NULL,
  name           TEXT NOT NULL,
  plan_hash      TEXT NOT NULL,
  version        INTEGER NOT NULL,
  status         TEXT NOT NULL CHECK (status IN ('sending','sent','failed')),
  created_at     TEXT NOT NULL
);
CREATE UNIQUE INDEX one_push_history_per_day_and_version ON strength_push_history(user_id, scheduled_date, version);
INSERT INTO strength_push_history (id, user_id, scheduled_date, name, plan_hash, version, status, created_at)
  SELECT id, user_id, scheduled_date, name, plan_hash, version, status, created_at FROM strength_pushes;
