"""Today's offer to ease the plan: which ratings count, and on which plans it shows.

The route-level test (`tests/test_app_api.py`) covers the newest-3 window, dismissals and a hold quieting it.
Runs on both back ends (`backend_db`: local SQLite and fake Turso).
"""

from datetime import date

import pytest

from backend.ease_offer import ease_offer_due
from backend.plan_overview import last_plan_day
from backend.planned_workouts import read_current_plan
from tests.support.core_rows import feedback_row, new_id, seed_user_with_plan, workout_row

MONDAY_WEEK_2 = date(2026, 12, 7)  # plan of 4 weeks from Monday 30 Nov
LAST_WEEK = date(2026, 12, 21)


@pytest.mark.parametrize(("ratings", "today", "later_run", "expected"), [
    # (day, felt, workout status, on the plan?)
    ([("2026-12-01", "hard", "done", True), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     True),  # 2 of 2
    ([("2026-12-01", "hard", "done", True), ("2026-12-03", "easy", "done", True)], MONDAY_WEEK_2, None,
     False),
    # A hard run before the plan started doesn't count.
    ([("2026-11-28", "hard", "done", False), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     False),
    # Nor does a rating on a run that isn't done.
    ([("2026-12-01", "hard", "replaced", True), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     False),
    # In the plan's last week there's no later week to hold...
    ([("2026-12-15", "hard", "done", True), ("2026-12-17", "hard", "done", True)], LAST_WEEK, None, False),
    # ...unless a resume moved runs past it, as the hold sees it.
    ([("2026-12-15", "hard", "done", True), ("2026-12-17", "hard", "done", True)], LAST_WEEK,
     "2026-12-29", True),
])
def test_the_offer_needs_2_hard_ratings_on_done_runs_of_this_plan_and_a_later_week_to_hold(
        backend_db, ratings, today, later_run, expected):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", weeks_total=4)
    rows = []
    for day, felt, workout_status, on_plan in ratings:
        workout_id = new_id()
        rows += [workout_row(user_id, plan_id if on_plan else None, day=day, status=workout_status,
                             workout_id=workout_id),
                 feedback_row(user_id, workout_id, felt, note="hard hard hard")]
    if later_run:
        rows.append(workout_row(user_id, plan_id, day=later_run))
    database.batch(rows)

    plan = read_current_plan(database, user_id)
    assert ease_offer_due(database, user_id, plan, today, last_plan_day(database, plan)) is expected
