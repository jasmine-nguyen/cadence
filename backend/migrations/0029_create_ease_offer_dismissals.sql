-- One row per person: when she last dismissed Today's "ease the plan?" card, or acted on it (held next week or
-- started a pace change), and how many runs she had rated hard by then (backend/ease_offer.py). The card stays
-- away until 2 more hard ratings come in. A count only: never a rating's run or note.
CREATE TABLE ease_offer_dismissals (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    hard_ratings INTEGER NOT NULL CHECK (hard_ratings >= 0),
    dismissed_at TEXT NOT NULL
);

-- The offer's read on every Today load (backend/ease_offer.py): her hard ratings counted from the index alone, and
-- her ratings found by user with their run's id, so only each run's row (by primary key) is read for its date.
CREATE INDEX feedback_by_user_felt ON feedback(user_id, felt, workout_id);
