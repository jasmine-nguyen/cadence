"""Her period starts, logged in the app (ADR-010: cycle data isn't read from COROS), and the cycle maths.

Only the start days are saved, per user. `summarise_cycle` turns them into what the coach sees: the phase, the days
to her next period and, inside the easing window, `easy_days`; never a date. `cycle_needs_coach` flags a night in
that window with a hard session or benchmark in the active plan's next `CYCLE_EASY_DAYS` days.

Health data: never print or log the starts or the summary, and keep them out of errors.
"""

import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.plan_validation import HARD_SESSION_TYPES
from backend.recovery_signals import plan_has_session_to_ease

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
CYCLE_EASED_SESSION_TYPES = (*HARD_SESSION_TYPES, "benchmark")  # what the window eases (never long easy runs)


def read_period_starts(database: Database, user_id: str) -> list[dict]:
    """Her newest logged starts as [{id, date}], newest first."""
    rows = database.execute(
        "SELECT id, start_date FROM period_starts WHERE user_id = ? ORDER BY start_date DESC LIMIT ?",
        (user_id, LISTED_STARTS),
    )
    return [{"id": row["id"], "date": row["start_date"]} for row in rows]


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


def cycle_needs_coach(database: Database, user_id: str, today: date, cycle: dict | None) -> bool:
    """Inside the easing window with a hard session or benchmark in the active plan's next `CYCLE_EASY_DAYS` days."""
    return bool(cycle and "easy_days" in cycle and plan_has_session_to_ease(
        database, user_id, today, CYCLE_EASY_DAYS, CYCLE_EASED_SESSION_TYPES))
