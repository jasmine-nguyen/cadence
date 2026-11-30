"""Plan weeks and live skipped runs (`backend/planned_workouts.py`).

Seams: `plan_week(start, day)`, week 1 being the 7 days from the plan's start, and the skipped read
(`read_skipped_workouts`) on both back ends.
"""

from datetime import date

import pytest

from backend import db
from backend.planned_workouts import plan_week, read_skipped_workouts
from tests.support.core_rows import new_id, plan_row, user_row, workout_row

START = date(2026, 11, 23)  # a Monday

PLAN_WEEK_CASES = {
    "start_date": (date(2026, 11, 23), 1),
    "seventh_day": (date(2026, 11, 29), 1),
    "eighth_day": (date(2026, 11, 30), 2),
    "a_later_week": (date(2027, 1, 12), 8),
    "day_before_the_start": (date(2026, 11, 22), 0),
}


@pytest.mark.parametrize("day, week", PLAN_WEEK_CASES.values(), ids=PLAN_WEEK_CASES)
def test_a_date_falls_in_the_plan_week_counted_in_7_days_from_the_start(day, week):
    assert plan_week(START, day) == week



def test_the_skipped_read_returns_only_live_skips_in_range_with_their_reason(backend_db):
    # [A1] The nightly check and its planner see only the user's skipped runs of an active plan in the range:
    # a paused or finished plan's skip, another user's, other statuses and days outside the range are left out.
    database, backend_name, _, _ = backend_db
    db.apply_migrations(database)
    user_id, paused_user, active, paused, finished = (new_id() for _ in range(5))

    def run(plan_id, day, status="skipped", reason="injury", user=user_id):
        return workout_row(user, plan_id, day=day, status=status,
                           **({"skip_reason": reason} if status == "skipped" else {}))

    database.batch([
        user_row(user_id), user_row(paused_user), plan_row(finished, user_id, status="finished"),
        plan_row(active, user_id), plan_row(paused, paused_user, status="paused"),
        run(active, "2026-11-24"),
        run(active, "2026-11-26", reason="too-busy"),
        run(active, "2026-11-30", reason="not-up-to-it"),  # past the range
        run(active, "2026-11-25", status="missed"),
        run(active, "2026-11-27", status="planned"),
        run(finished, "2026-11-25"),
        run(paused, "2026-11-25", user=paused_user),
    ])

    rows = read_skipped_workouts(database, user_id, "2026-11-24", "2026-11-29")

    assert [(r["plan_id"], r["scheduled_date"], r["skip_reason"]) for r in rows] == [
        (active, "2026-11-24", "injury"), (active, "2026-11-26", "too-busy")], backend_name
    assert read_skipped_workouts(database, paused_user, "2026-11-24", "2026-11-29") == [], backend_name
