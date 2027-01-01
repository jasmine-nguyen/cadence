"""Recovery signals: the nightly COROS daily numbers (sleep HRV with its baseline and range, resting HR,
training load and load ratio), saved one row per user per day, and a plain-code summary of the last 7 days.

The summary (`summarise_recovery`) is what the coach sees, never the raw days. With poor recovery the nightly check
eases the active plan's next `RECOVERY_EASY_DAYS` days in plain code (`plan_easing`).

Health data: never print or log the values, and keep them out of errors.
"""

import json
from datetime import date, datetime, timedelta

from backend.db import Database

# Every recovery limit lives here. A missing value is never a sign: a rule without its data doesn't fire.
RECOVERY_WINDOW_DAYS = 7  # the days summarised, today included
HRV_LOW_FRACTION = 0.90  # a night is low when its sleep HRV is under 90% of that night's own COROS baseline
HRV_RECENT_NIGHTS = 3  # the last nights the HRV rule looks at (today included)...
HRV_LOW_NIGHTS = 2  # ...and how many of them must be low
RHR_RISE_BPM = 5  # the latest resting HR this much (or more) over the average of the earlier days in the window...
RHR_MIN_HISTORY_DAYS = 3  # ...which needs at least this many earlier days with a value
LOAD_RATIO_HIGH = 1.5  # COROS's load ratio at or over this is a sign
LATEST_VALUE_DAYS = 2  # resting HR and load ratio: today's, else yesterday's (a daytime check-in's rows end yesterday)
RECOVERY_EASY_DAYS = 3  # with poor recovery, tomorrow and the next 2 days stay easy or rest


def dated_days(days: list[dict]) -> list[dict]:
    """The days with an ISO date, each with its date written the one canonical way (YYYY-MM-DD)."""
    dated = []
    for day in days:
        try:
            dated.append(dict(day, date=date.fromisoformat(str(day.get("date"))).isoformat()))
        except ValueError:
            continue
    return dated


def save_daily_signals(database: Database, user_id: str, days: list[dict], now: datetime) -> None:
    """Save (or overwrite) one row per day in `days` (CorosSession.list_daily_records shape), all or nothing.

    Days without an ISO date are left out (`dated_days`).
    """
    statements = []
    for day in dated_days(days):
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


def daily_signals_statement(user_id: str, first_day: date, last_day: date) -> tuple[str, tuple]:
    """The read behind `read_daily_signals`, for a caller batching reads (`daily_signals_from_rows` its rows)."""
    return ("SELECT date, sleep_hrv, hrv_baseline, hrv_range_json, rhr, training_load, load_ratio FROM daily_signals"
            " WHERE user_id = ? AND date BETWEEN ? AND ? ORDER BY date",
            (user_id, first_day.isoformat(), last_day.isoformat()))


def read_daily_signals(database: Database, user_id: str, first_day: date, last_day: date) -> list[dict]:
    """The saved days from first_day to last_day, oldest first, in `save_daily_signals`'s shape."""
    return daily_signals_from_rows(database.execute(*daily_signals_statement(user_id, first_day, last_day)))


def recovery_window_start(today: date) -> date:
    """The first of the `RECOVERY_WINDOW_DAYS` days a summary on `today` covers."""
    return today - timedelta(days=RECOVERY_WINDOW_DAYS - 1)


def read_recovery_summary(database: Database, user_id: str, today: date) -> dict:
    """`summarise_recovery` from her saved days."""
    return summarise_recovery(read_daily_signals(database, user_id, recovery_window_start(today), today), today)


def daily_signals_from_rows(rows: list[dict]) -> list[dict]:
    return [{"date": row["date"], "sleep_hrv": row["sleep_hrv"], "hrv_baseline": row["hrv_baseline"],
             "hrv_range": None if row["hrv_range_json"] is None else json.loads(row["hrv_range_json"]),
             "rhr": row["rhr"], "training_load": row["training_load"], "load_ratio": row["load_ratio"]}
            for row in rows]


def _latest(by_day: dict[date, dict], today: date, key: str) -> tuple[date, float] | None:
    """(day, value) of today's `key`, else the latest within `LATEST_VALUE_DAYS`; None without one."""
    for back in range(LATEST_VALUE_DAYS):
        day = today - timedelta(days=back)
        if by_day.get(day, {}).get(key) is not None:
            return day, by_day[day][key]
    return None


def summarise_recovery(days: list[dict], today: date) -> dict:
    """The last `RECOVERY_WINDOW_DAYS` days (to `today`) in plain code: whether recovery is poor (any one sign),
    the signs ("hrv_low", "rhr_up", "load_ratio_high"), the counts behind them and `easy_days`. Days with no ISO
    date, or outside the window, are left out; a missing value never counts as a sign."""
    first = recovery_window_start(today)
    by_day = {}
    for day in dated_days(days):
        when = date.fromisoformat(day["date"])
        if first <= when <= today:
            by_day[when] = day
    signs = []

    recent = [by_day.get(today - timedelta(days=back), {}) for back in range(HRV_RECENT_NIGHTS)]
    with_hrv = [day for day in recent if day.get("sleep_hrv") is not None and day.get("hrv_baseline")]
    low_nights = sum(day["sleep_hrv"] < HRV_LOW_FRACTION * day["hrv_baseline"] for day in with_hrv)
    if low_nights >= HRV_LOW_NIGHTS:
        signs.append("hrv_low")

    rhr_rise = None
    latest_rhr = _latest(by_day, today, "rhr")
    if latest_rhr is not None:
        earlier = [day["rhr"] for when, day in by_day.items() if when < latest_rhr[0] and day.get("rhr") is not None]
        if len(earlier) >= RHR_MIN_HISTORY_DAYS:
            rhr_rise = round(latest_rhr[1] - sum(earlier) / len(earlier), 1)
            if rhr_rise >= RHR_RISE_BPM:
                signs.append("rhr_up")

    latest_ratio = _latest(by_day, today, "load_ratio")
    load_ratio = None if latest_ratio is None else latest_ratio[1]
    if load_ratio is not None and load_ratio >= LOAD_RATIO_HIGH:
        signs.append("load_ratio_high")

    return {"poor": bool(signs), "signs": signs, "hrv_low_nights": low_nights, "hrv_nights_with_data": len(with_hrv),
            "rhr_above_average_bpm": rhr_rise, "load_ratio": load_ratio, "easy_days": RECOVERY_EASY_DAYS}
