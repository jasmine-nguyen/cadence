"""The Insights screen's reply (`backend/insights_summary.py`), read-only from saved runs.

Seam: `build_insights(database, user_id, today)`. Only the database is a real boundary here
(`backend_db`: local SQLite and fake Turso).
"""

from datetime import date

import pytest

from backend.insights_summary import build_insights
from tests.support.core_rows import new_id, seed_user_with_plan, user_row, workout_row

TODAY = date(2026, 12, 3)  # a Thursday: this week is Mon 30 Nov to Sun 6 Dec


def test_consistency_counts_this_weeks_plan_runs_and_the_run_streak_and_volume_sums_every_done_run_per_week(
    backend_db,
):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database,
        # Two weeks ago (16–22 Nov): 5.0 km. The missed run ends the streak.
        dict(day="2026-11-17", status="done", actual_distance_km=3.0),
        dict(day="2026-11-19", status="missed"),
        dict(day="2026-11-21", status="done", actual_distance_km=2.0),
        # Last week (23–29 Nov): 10.0 km, a one-off included. Skipped runs don't break the streak.
        dict(day="2026-11-24", status="done", actual_distance_km=4.0),
        dict(day="2026-11-26", status="skipped"),
        dict(plan_id=None, day="2026-11-28", status="done", title="Added run", actual_distance_km=2.0),
        dict(day="2026-11-29", status="done", actual_distance_km=4.0),  # Sunday: still last week
        # This week: 7.0 km. Plan runs: 2 done of 4 (the skipped one is a rest day, the one-off is outside).
        dict(day="2026-11-30", status="done", actual_distance_km=3.0),  # Monday: this week
        dict(day="2026-12-01", status="skipped"),
        dict(plan_id=None, day="2026-12-01", status="done", title="Added run", actual_distance_km=1.5),
        dict(day="2026-12-02", status="done", actual_distance_km=2.5),
        dict(day="2026-12-03"),  # today, still planned: passed over by the streak
        dict(day="2026-12-05"),
    )
    stranger = new_id()
    database.batch([
        user_row(stranger),
        workout_row(stranger, None, day="2026-12-02", status="done", actual_distance_km=9.0),
    ])

    insights = build_insights(database, user_id, TODAY)

    consistency = insights["consistency"]
    assert consistency["dataReady"] is True, backend_name
    assert (consistency["done"], consistency["total"]) == (2, 4)
    assert consistency["streak"] == 5  # 2 Dec, 30 Nov, 29 Nov, 24 Nov, 21 Nov; the 19 Nov miss stops it

    volume = insights["weeklyVolume"]
    assert volume["dataReady"] is True
    assert volume["km"] == pytest.approx(7.0)
    assert volume["lastWeekKm"] == pytest.approx(10.0)
    assert volume["deltaPct"] == -30
    assert volume["weeks"] == pytest.approx([5.0, 10.0, 7.0])  # two weeks ago, last week, this week

    assert insights["benchmark"] == {"dataReady": False}  # CAD-73 saves the benchmark result
    assert insights["today"] == "2026-12-03"

    # A new user with no plan and only this week's runs: both cards stay locked.
    newcomer = new_id()
    database.batch([
        user_row(newcomer),
        workout_row(newcomer, None, day="2026-12-01", status="done", title="Added run", actual_distance_km=2.0),
    ])
    locked = build_insights(database, newcomer, TODAY)
    assert locked["consistency"] == {"dataReady": False}
    assert locked["weeklyVolume"]["dataReady"] is False
    assert locked["benchmark"] == {"dataReady": False}


@pytest.mark.parametrize("runs, expected", [
    # No run this week: no "−100%", the app says "No runs yet this week".
    ([("2026-11-25", 4.0)], {"km": 0.0, "lastWeekKm": 4.0, "deltaPct": None, "weeks": [0.0, 4.0, 0.0]}),
    # Only a run a month ago, older than the 3 bars: still unlocked, and the app says "none last wk".
    ([("2026-11-02", 3.0), ("2026-12-01", 2.0)],
     {"km": 2.0, "lastWeekKm": 0.0, "deltaPct": None, "weeks": [0.0, 0.0, 2.0]}),
])
def test_weekly_volume_has_no_change_when_either_week_has_no_runs_and_unlocks_on_any_earlier_run(
    backend_db, runs, expected,
):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(
        database, *[dict(day=day, status="done", actual_distance_km=km) for day, km in runs])

    volume = build_insights(database, user_id, TODAY)["weeklyVolume"]

    assert volume == {"dataReady": True, **expected}
