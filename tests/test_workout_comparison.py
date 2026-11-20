"""Today's planned workouts vs completed COROS activities (`backend/workout_comparison.py`).

Seams: `compare_day(planned, activities)` and `needs_planner(comparison, today)`. Pure input → output:
planned rows are shaped like `read_planned_workouts`'s, activities like `CompletedActivity`.
"""

import json
from datetime import date

import pytest

from backend.workout_comparison import compare_day, needs_planner
from tests.support.fake_coros_api import SPORT_NAMES, easy_run_steps, walk_run_steps

DAY = "2026-11-18"
WEDNESDAY = date(2026, 11, 18)
SUNDAY = date(2026, 11, 22)

RUN, TRAIL, HIKE, WALK, STRENGTH = 100, 102, 104, 900, 402


def _planned(workout_id, minutes=None, steps=None, distance_km=None, workout_type="run", title="Easy run"):
    return {
        "id": workout_id,
        "scheduled_date": DAY,
        "type": workout_type,
        "title": title,
        "steps_json": json.dumps(steps) if steps is not None else None,
        "planned_duration_s": minutes * 60 if minutes is not None else None,
        "planned_distance_km": distance_km,
        "coros_name": None,
    }


def _activity(activity_id, sport_type=RUN, minutes=30, distance_km=None):
    return {
        "date": DAY,
        "sport_name": SPORT_NAMES[sport_type],
        "minutes": minutes,
        "distance_km": distance_km,
        "avg_hr": 135,
        "max_hr": 150,
        "training_load": 30,
        "name": "Runna Easy 5k",  # never matched or ignored by name
        "activity_id": activity_id,
        "sport_type": sport_type,
    }


# (case, planned, activities, {workout_id: (status, matched activity_id)}, extra activity ids, needs planner on a Wednesday)
CASES = [
    ("run done, a minute long", [_planned("w1", steps=easy_run_steps(30), minutes=30)],
     [_activity("a1", minutes=31)], {"w1": ("completed", "a1")}, [], False),
    ("exactly 80% counts as done", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=24)], {"w1": ("completed", "a1")}, [], False),
    ("half a run is partial", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=15)], {"w1": ("partial", "a1")}, [], True),
    ("no activity is missed", [_planned("w1", minutes=30)],
     [], {"w1": ("missed", None)}, [], True),
    ("a walk doesn't count for a run", [_planned("w1", minutes=30)],
     [_activity("a1", sport_type=WALK, minutes=30)], {"w1": ("missed", None)}, ["a1"], True),
    ("trail run counts as a run", [_planned("w1", minutes=30)],
     [_activity("a1", sport_type=TRAIL, minutes=30)], {"w1": ("completed", "a1")}, [], False),
    ("planned walk done as a hike", [_planned("w1", minutes=40, workout_type="walk", title="Walk")],
     [_activity("a1", sport_type=HIKE, minutes=45)], {"w1": ("completed", "a1")}, [], False),
    # The calendar sync sends every workout to the watch as a run, so a walk started there is saved as one.
    ("planned walk-run done as a run", [_planned("w1", steps=walk_run_steps(6), workout_type="walk", title="Walk-run")],
     [_activity("a1", minutes=28)], {"w1": ("completed", "a1")}, [], False),
    ("closest run is matched, the other run is an extra", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=12), _activity("a2", minutes=31)], {"w1": ("completed", "a2")}, ["a1"], True),
    ("distance-only plan, 90% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=4.5)], {"w1": ("completed", "a1")}, [], False),
    ("distance-only plan, 60% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=3.0)], {"w1": ("partial", "a1")}, [], True),
    # Walk-run: 5 + 6 × (1 + 2) + 5 = 28 planned minutes; 20 is under 80% of that.
    ("walk-run minutes include repeat groups", [_planned("w1", steps=walk_run_steps(6))],
     [_activity("a1", minutes=20)], {"w1": ("partial", "a1")}, [], True),
    ("no target at all: any matching run is done", [_planned("w1")],
     [_activity("a1", minutes=10)], {"w1": ("completed", "a1")}, [], False),
    ("rest day, nothing done", [], [], {}, [], False),
    ("unplanned walk and strength are listed, no planner", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30), _activity("a2", sport_type=WALK, minutes=20),
      _activity("a3", sport_type=STRENGTH, minutes=45)],
     {"w1": ("completed", "a1")}, ["a2", "a3"], False),
    ("unplanned run on a rest day asks the planner", [],
     [_activity("a1", minutes=20)], {}, ["a1"], True),
    ("two planned runs, each gets its own activity",
     [_planned("short", minutes=20), _planned("long", minutes=60, workout_type="long", title="Long run")],
     [_activity("a1", minutes=21), _activity("a2", minutes=58)],
     {"short": ("completed", "a1"), "long": ("completed", "a2")}, [], False),
    # [A7] COROS left out the activity's time or distance: not proof it was done, so partial (cautious).
    ("activity with no minutes is partial", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=None)], {"w1": ("partial", "a1")}, [], True),
    ("distance plan, activity with no distance is partial", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=None)], {"w1": ("partial", "a1")}, [], True),
    ("just under 80% is partial", [_planned("w1", minutes=40)],
     [_activity("a1", minutes=31)], {"w1": ("partial", "a1")}, [], True),
    # [A8] One run for two planned runs: the longer plan gets it, the shorter is missed.
    ("one run for two planned runs",
     [_planned("short", minutes=20), _planned("long", minutes=60, workout_type="long", title="Long run")],
     [_activity("a1", minutes=25)], {"short": ("missed", None), "long": ("partial", "a1")}, [], True),
    ("a run that meets the plan beats a closer short one", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=20), _activity("a2", minutes=42)], {"w1": ("completed", "a2")}, ["a1"], True),
    ("two planned runs: the longer takes the run that meets it, the shorter is partial",
     [_planned("w30", minutes=30), _planned("w25", minutes=25)],
     [_activity("a26", minutes=26), _activity("a18", minutes=18)],
     {"w30": ("completed", "a26"), "w25": ("partial", "a18")}, [], True),
    # [A1] Among runs that meet the plan, the closest wins, not the longest.
    ("of two runs that meet the plan, the closer is matched", [_planned("w1", minutes=30)],
     [_activity("a50", minutes=50), _activity("a26", minutes=26)], {"w1": ("completed", "a26")}, ["a50"], True),
    # [A2] Distance plans prefer a run that meets the plan too: 7 km beats a closer 3.5 km.
    ("distance plan: a run that meets it beats a closer short one", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=30, distance_km=3.5), _activity("a2", minutes=60, distance_km=7.0)],
     {"w1": ("completed", "a2")}, ["a1"], True),
]


@pytest.mark.parametrize(
    "planned, activities, expected, extras, planner_on_wednesday",
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_each_planned_workout_is_completed_partial_or_missed_and_only_a_clean_weekday_skips_the_planner(
    planned, activities, expected, extras, planner_on_wednesday
):
    comparison = compare_day(planned, activities)

    assert {o.workout_id: (o.status, o.activity_id) for o in comparison.outcomes} == expected
    assert sorted(a["activity_id"] for a in comparison.extras) == extras
    assert needs_planner(comparison, WEDNESDAY) is planner_on_wednesday
    # Sunday always asks the planner, even when everything matched.
    assert needs_planner(comparison, SUNDAY) is True
