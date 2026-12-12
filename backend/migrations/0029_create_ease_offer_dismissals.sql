-- One row per person: when she last dismissed Today's "ease the plan?" card, or acted on it (held next week or
-- started a pace change), and how many runs she had rated hard by then (backend/ease_offer.py). The card stays
-- away until 2 more hard ratings come in. A count only: never a rating's run or note.
CREATE TABLE ease_offer_dismissals (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    hard_ratings INTEGER NOT NULL CHECK (hard_ratings >= 0),
    dismissed_at TEXT NOT NULL
);

-- The offer's read on every Today load (backend/ease_offer.py): her ratings by user, and her hard ones counted from
-- the index alone. The newest-first order is by the joined run's date (workouts), reached by its primary key.
CREATE INDEX feedback_by_user_felt ON feedback(user_id, felt);
