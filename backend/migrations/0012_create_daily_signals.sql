-- One row per user per day of COROS recovery signals, written by the nightly check (a rerun overwrites the day).
-- Health data: never print or log a row, and keep its values out of errors.
-- hrv_range_json is COROS's sleep-HRV normal range as sent (a JSON list, meaning not documented), or NULL.
CREATE TABLE daily_signals (
    user_id TEXT NOT NULL REFERENCES users(id),
    date TEXT NOT NULL,
    sleep_hrv REAL,
    hrv_baseline REAL,
    hrv_range_json TEXT,
    rhr INTEGER,
    training_load INTEGER,
    load_ratio REAL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, date)
);
