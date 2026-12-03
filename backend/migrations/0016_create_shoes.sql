-- Her running shoes: one current pair per user (retired_on IS NULL); replacing retires the old pair and keeps it.
-- The name is her own text: never print or log it.
CREATE TABLE shoes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    start_date TEXT NOT NULL, -- her local date: done runs from this day count
    starting_km REAL NOT NULL DEFAULT 0 CHECK (starting_km >= 0),
    retired_on TEXT, -- null = her current pair
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX one_current_shoe ON shoes(user_id) WHERE retired_on IS NULL;
