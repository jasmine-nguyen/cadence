"""Recovery signals: the nightly COROS daily numbers (sleep HRV with its baseline and range, resting HR,
training load and load ratio), saved one row per user per day.

Health data: never print or log the values, and keep them out of errors.
"""

import json
from datetime import date, datetime

from backend.db import Database


def save_daily_signals(database: Database, user_id: str, days: list[dict], now: datetime) -> None:
    """Save (or overwrite) one row per day in `days` (CorosSession.list_daily_records shape), all or nothing.

    Days without an ISO date are left out.
    """
    statements = []
    for day in days:
        try:
            date.fromisoformat(str(day.get("date")))
        except ValueError:
            continue
        hrv_range = day.get("hrv_range")
        statements.append((
            "INSERT INTO daily_signals (user_id, date, sleep_hrv, hrv_baseline, hrv_range_json, rhr, training_load,"
            " load_ratio, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(user_id, date) DO UPDATE SET sleep_hrv = excluded.sleep_hrv,"
            " hrv_baseline = excluded.hrv_baseline, hrv_range_json = excluded.hrv_range_json, rhr = excluded.rhr,"
            " training_load = excluded.training_load, load_ratio = excluded.load_ratio,"
            " updated_at = excluded.updated_at",
            (user_id, day["date"], day.get("sleep_hrv"), day.get("hrv_baseline"),
             None if hrv_range is None else json.dumps(hrv_range), day.get("rhr"), day.get("training_load"),
             day.get("load_ratio"), now.isoformat()),
        ))
    if statements:
        database.batch(statements)
