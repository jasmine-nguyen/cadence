"""Today's planned workouts vs completed COROS activities (`backend/workout_comparison.py`).

Seams: `compare_day(planned, activities, linked)` and `needs_planner(comparison, today)`. Pure input → output:
planned rows are shaped like `read_planned_workouts`'s, activities like `CompletedActivity`, and `linked`
maps a Cadence calendar name to the activity id COROS tied to that entry.
"""

import json
from datetime import date

import pytest

from backend.workout_comparison import compare_day, needs_planner
from tests.support.fake_coros_api import SPORT_NAMES, easy_run_steps, walk_run_steps

DAY = "2026-11-18"
WEDNESDAY = date(2026, 11, 18)
SUNDAY = date(2026, 11, 22)

RUN, INDOOR, TRAIL, HIKE, WALK, STRENGTH = 100, 101, 102, 104, 900, 402
EASY = "Cadence · Easy run · 30 min"
LONG = "Cadence · Long run · 60 min"
WALKING = "Cadence · Walk · 40 min"


def _planned(workout_id, minutes=None, steps=None, distance_km=None, workout_type="run", title="Easy run",
             coros_name=EASY):
    return {
        "id": workout_id,
        "scheduled_date": DAY,
        "type": workout_type,
        "title": title,
        "steps_json": json.dumps(steps) if steps is not None else None,
        "planned_duration_s": minutes * 60 if minutes is not None else None,
        "planned_distance_km": distance_km,
        "coros_name": coros_name,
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


A1 = {EASY: "a1"}  # COROS tied the easy run's calendar entry to activity a1

# (case, planned, activities, linked, {workout_id: (status, paired activity_id)}, extra activity ids,
#  needs planner on a Wednesday)
CASES = [
    ("linked run done, a minute long", [_planned("w1", steps=easy_run_steps(30), minutes=30)],
     [_activity("a1", minutes=31)], A1, {"w1": ("completed", "a1")}, [], False),
    ("exactly 80% counts as done", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=24)], A1, {"w1": ("completed", "a1")}, [], False),
    ("half a run is partial", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=15)], A1, {"w1": ("partial", "a1")}, [], True),
    ("just under 80% is partial", [_planned("w1", minutes=40)],
     [_activity("a1", minutes=31)], A1, {"w1": ("partial", "a1")}, [], True),
    ("no activity is missed", [_planned("w1", minutes=30)],
     [], {}, {"w1": ("missed", None)}, [], True),
    ("an unlinked run is an extra and the workout is missed", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30)], {}, {"w1": ("missed", None)}, ["a1"], True),
    ("two runs: the linked one wins even though it's the shorter", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=25), _activity("a2", minutes=31)], A1, {"w1": ("completed", "a1")}, ["a2"], True),
    # The calendar sync sends every workout to the watch as a run, so a walk started there is saved as one.
    ("walk plan and run plan each get their linked activity",
     [_planned("walk", minutes=40, workout_type="walk", title="Walk", coros_name=WALKING),
      _planned("run", minutes=30)],
     [_activity("a1", minutes=29), _activity("a2", minutes=41)], {EASY: "a1", WALKING: "a2"},
     {"walk": ("completed", "a2"), "run": ("completed", "a1")}, [], False),
    ("a linked indoor run counts as done", [_planned("w1", minutes=30)],
     [_activity("a1", sport_type=INDOOR, minutes=30)], A1, {"w1": ("completed", "a1")}, [], False),
    ("an unlinked indoor run is an unplanned run", [],
     [_activity("a1", sport_type=INDOOR, minutes=20)], {}, {}, ["a1"], True),
    ("a linked trail run counts as done", [_planned("w1", minutes=30)],
     [_activity("a1", sport_type=TRAIL, minutes=30)], A1, {"w1": ("completed", "a1")}, [], False),
    ("planned walk done as a linked hike",
     [_planned("w1", minutes=40, workout_type="walk", title="Walk", coros_name=WALKING)],
     [_activity("a1", sport_type=HIKE, minutes=45)], {WALKING: "a1"}, {"w1": ("completed", "a1")}, [], False),
    ("distance-only plan, 90% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=4.5)], A1, {"w1": ("completed", "a1")}, [], False),
    ("distance-only plan, 60% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=3.0)], A1, {"w1": ("partial", "a1")}, [], True),
    # Walk-run: 5 + 6 × (1 + 2) + 5 = 28 planned minutes; 20 is under 80% of that.
    ("walk-run minutes include repeat groups", [_planned("w1", steps=walk_run_steps(6))],
     [_activity("a1", minutes=20)], A1, {"w1": ("partial", "a1")}, [], True),
    ("no target at all: the linked activity is done", [_planned("w1")],
     [_activity("a1", minutes=10)], A1, {"w1": ("completed", "a1")}, [], False),
    # COROS left out the activity's time or distance: not proof it was done, so partial (cautious).
    ("linked activity with no minutes is partial", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=None)], A1, {"w1": ("partial", "a1")}, [], True),
    ("distance plan, linked activity with no distance is partial", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=None)], A1, {"w1": ("partial", "a1")}, [], True),
    ("two rows share one calendar name: the first gets the link, the other is missed",
     [_planned("first", minutes=30), _planned("second", minutes=30)],
     [_activity("a1", minutes=30)], A1, {"first": ("completed", "a1"), "second": ("missed", None)}, [], True),
    ("a link to an activity not in today's list is missed, nothing borrowed", [_planned("w1", minutes=30)],
     [_activity("a2", minutes=30)], A1, {"w1": ("missed", None)}, ["a2"], True),
    ("a row never synced to the watch is missed, the run is an extra", [_planned("w1", minutes=30, coros_name=None)],
     [_activity("a1", minutes=30)], A1, {"w1": ("missed", None)}, ["a1"], True),
    ("rest day, nothing done", [], [], {}, {}, [], False),
    ("unplanned walk and strength are listed, no planner", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30), _activity("a2", sport_type=WALK, minutes=20),
      _activity("a3", sport_type=STRENGTH, minutes=45)], A1,
     {"w1": ("completed", "a1")}, ["a2", "a3"], False),
    ("unplanned run on a rest day asks the planner", [],
     [_activity("a1", minutes=20)], {}, {}, ["a1"], True),
    ("two planned runs, each gets its linked activity",
     [_planned("short", minutes=20), _planned("long", minutes=60, workout_type="long", title="Long run",
                                              coros_name=LONG)],
     [_activity("a1", minutes=21), _activity("a2", minutes=58)], {EASY: "a1", LONG: "a2"},
     {"short": ("completed", "a1"), "long": ("completed", "a2")}, [], False),
]


@pytest.mark.parametrize(
    "planned, activities, linked, expected, extras, planner_on_wednesday",
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_each_planned_workout_is_completed_partial_or_missed_and_only_a_clean_weekday_skips_the_planner(
    planned, activities, linked, expected, extras, planner_on_wednesday
):
    comparison = compare_day(planned, activities, linked)

    assert {o.workout_id: (o.status, o.activity_id) for o in comparison.outcomes} == expected
    assert sorted(a["activity_id"] for a in comparison.extras) == extras
    assert needs_planner(comparison, WEDNESDAY) is planner_on_wednesday
    # Sunday always asks the planner, even when everything matched.
    assert needs_planner(comparison, SUNDAY) is True
