-- Her GM2 exercise shortlist: catalogue exercises she can do with the accessories she owns.
-- Refreshed by python -m backend.exercise_catalog (Mac); always select by exercise_id, names repeat.
CREATE TABLE exercise_catalog (
    user_id TEXT NOT NULL REFERENCES users(id),
    exercise_id INTEGER NOT NULL, -- Speediance id
    name TEXT NOT NULL,
    muscle TEXT NOT NULL,
    tab TEXT NOT NULL,
    accessory TEXT NOT NULL, -- barbell | dual_handles | single_handle | tricep_rope | bodyweight
    refreshed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, exercise_id)
);
