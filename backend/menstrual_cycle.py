"""Her period starts, logged in the app (ADR-010: cycle data isn't read from COROS), and the cycle maths.

Only the start days are saved, per user. `summarise_cycle` turns them into what the coach sees: the phase, the days
to her next period and, inside the easing window, `easy_days`; never a date. In that window the nightly check eases
hard sessions and benchmarks in the active plan's next `CYCLE_EASY_DAYS` days in plain code (`plan_easing`).

Health data: never print or log the starts or the summary, and keep them out of errors.
"""

import uuid
from datetime import date, datetime, timedelta

from backend.db import Database

LISTED_STARTS = 12  # the newest starts the app lists (and the nightly check reads)

# Every cycle limit lives here.
DEFAULT_CYCLE_DAYS = 28  # the cycle length until she has a valid gap between two starts
MIN_CYCLE_DAYS = 21  # gaps between starts outside these limits are ignored (a missed or extra log)
MAX_CYCLE_DAYS = 45
CYCLE_HISTORY_GAPS = 6  # her length is the rounded mean of her latest valid gaps
PERIOD_DAYS = 5  # cycle days 1-5 are the `period` phase
LUTEAL_DAYS = 14  # the last days before the next period are `luteal`; the days between are `follicular`
EASE_BEFORE_DAYS = 3  # eased when her period is expected in this many days or fewer...
EASE_PERIOD_DAYS = 2  # ...or on its first days
OVERDUE_DAYS = 5  # more days late than this, the prediction is too unsure: no summary
CYCLE_EASY_DAYS = 3  # inside the window, tomorrow and the next 2 days stay easy or rest


def period_starts_statement(user_id: str) -> tuple[str, tuple]:
    """The read behind `read_period_starts`, for a caller batching reads."""
    return ("SELECT id, start_date AS date FROM period_starts WHERE user_id = ? ORDER BY start_date DESC LIMIT ?",
            (user_id, LISTED_STARTS))


def read_period_starts(database: Database, user_id: str) -> list[dict]:
    """Her newest logged starts as [{id, date}], newest first."""
    return database.execute(*period_starts_statement(user_id))


def add_period_start(database: Database, user_id: str, day: date, now: datetime) -> str:
    """Log a start: "ok", or "duplicate" when that day is already logged."""
    added = database.execute(
        "INSERT INTO period_starts (id, user_id, start_date, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(user_id, start_date) DO NOTHING RETURNING id",
        (str(uuid.uuid4()), user_id, day.isoformat(), now.isoformat()),
    )
    return "ok" if added else "duplicate"


def change_period_start(database: Database, user_id: str, start_id: str, day: date) -> str:
    """Move one of her starts to `day`, keeping its id: "ok", "not_found" or "duplicate"."""
    if not database.execute("SELECT id FROM period_starts WHERE id = ? AND user_id = ?", (start_id, user_id)):
        return "not_found"
    moved = database.execute(
        "UPDATE OR IGNORE period_starts SET start_date = ? WHERE id = ? AND user_id = ? RETURNING id",
        (day.isoformat(), start_id, user_id),
    )
    return "ok" if moved else "duplicate"


def delete_period_start(database: Database, user_id: str, start_id: str) -> str:
    """Delete one of her starts: "ok" or "not_found"."""
    deleted = database.execute(
        "DELETE FROM period_starts WHERE id = ? AND user_id = ? RETURNING id", (start_id, user_id))
    return "ok" if deleted else "not_found"


SAME_PERIOD_DAYS = 7  # a Health start and a hand-logged one this many days apart or less are the same period
HEALTH_SYNC_MAX_STARTS = 60  # a year holds at most 46 starts 8 days apart: a real sync never reaches this
_HEALTH_CONNECTED = "EXISTS (SELECT 1 FROM users WHERE id = ? AND period_source = 'health')"


def read_period_source(database: Database, user_id: str) -> str:
    """Where her starts come from now: "health" (Apple Health) or "app" (logged by hand)."""
    rows = database.execute("SELECT period_source FROM users WHERE id = ?", (user_id,))
    return rows[0]["period_source"] if rows else "app"


def set_period_source(database: Database, user_id: str, source: str) -> None:
    """Connect ("health") or disconnect ("app") Apple Health. Every saved start stays."""
    database.execute("UPDATE users SET period_source = ? WHERE id = ?", (source, user_id))


def sync_health_starts(database: Database, user_id: str, days: list[date], window_start: date,
                       now: datetime) -> None:
    """Make her starts from `window_start` on follow Apple Health's `days`, in one batch: a hand-logged start within
    `SAME_PERIOD_DAYS` of a Health day is replaced by it, a Health start no longer in `days` is deleted, and each
    day is saved once as a Health start. An empty list writes nothing (it may only mean permission was turned
    off). Saves nothing unless Health is still connected when the batch runs, so a sync racing a disconnect
    can't re-import."""
    unique = sorted({day.isoformat() for day in days})
    if not unique:
        return
    health_days = "WITH health(day) AS (VALUES " + ", ".join("(?)" for _ in unique) + ") "
    statements = [
        (health_days + "DELETE FROM period_starts WHERE user_id = ? AND source = 'app' AND EXISTS (SELECT 1 FROM"
         " health WHERE abs(julianday(health.day) - julianday(period_starts.start_date)) <= ?) AND "
         + _HEALTH_CONNECTED, (*unique, user_id, SAME_PERIOD_DAYS, user_id)),
        (health_days + "DELETE FROM period_starts WHERE user_id = ? AND source = 'health' AND start_date >= ?"
         " AND start_date NOT IN (SELECT day FROM health) AND " + _HEALTH_CONNECTED,
         (*unique, user_id, window_start.isoformat(), user_id)),
    ]
    statements += [
        ("INSERT INTO period_starts (id, user_id, start_date, created_at, source) SELECT ?, ?, ?, ?, 'health'"
         " WHERE " + _HEALTH_CONNECTED + " ON CONFLICT(user_id, start_date) DO UPDATE SET source = 'health'",
         (str(uuid.uuid4()), user_id, day, now.isoformat(), user_id))
        for day in unique
    ]
    database.batch(statements)


def summarise_cycle(starts: list[dict], today: date) -> dict | None:
    """What the coach sees of her cycle: {phase, period_expected_in_days, easy_days?}, or None with no start up to
    today or a period more than `OVERDUE_DAYS` late. `starts` as `read_period_starts` returns them."""
    days = sorted(day for day in {date.fromisoformat(start["date"]) for start in starts} if day <= today)
    if not days:
        return None
    gaps = [(later - earlier).days for earlier, later in zip(days, days[1:])]
    valid = [gap for gap in gaps if MIN_CYCLE_DAYS <= gap <= MAX_CYCLE_DAYS][-CYCLE_HISTORY_GAPS:]
    length = round(sum(valid) / len(valid)) if valid else DEFAULT_CYCLE_DAYS
    cycle_day = (today - days[-1]).days + 1
    expected_in = (days[-1] + timedelta(days=length) - today).days
    if expected_in < -OVERDUE_DAYS:
        return None
    expected_in = max(0, expected_in)
    phase = "period" if cycle_day <= PERIOD_DAYS else "luteal" if expected_in <= LUTEAL_DAYS else "follicular"
    cycle = {"phase": phase, "period_expected_in_days": expected_in}
    if expected_in <= EASE_BEFORE_DAYS or cycle_day <= EASE_PERIOD_DAYS:
        cycle["easy_days"] = CYCLE_EASY_DAYS
    return cycle
