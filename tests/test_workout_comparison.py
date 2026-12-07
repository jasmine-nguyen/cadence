"""Today's planned workouts vs completed COROS activities (`backend/workout_comparison.py`).

Seams: `compare_day(planned, activities, linked)` and `needs_planner(comparison, today)`. Pure input → output:
planned rows are shaped like `read_planned_workouts`'s, activities like `CompletedActivity`, and `linked`
maps a Cadence calendar name to the activity id COROS tied to that entry.
"""

import json
from datetime import date

import pytest

from backend.workout_comparison import compare_day, needs_planner
from backend.workout_steps import easy_distance_steps
from tests.support.fake_coros_api import SPORT_NAMES, easy_run_steps, walk_run_steps

DAY = "2026-11-18"
WEDNESDAY = date(2026, 11, 18)
SUNDAY = date(2026, 11, 22)

RUN, INDOOR, HIKE, WALK, STRENGTH = 100, 101, 104, 900, 402
EASY = "Cadence · Easy run · 30 min"
WALKING = "Cadence · Walk · 40 min"
ADDED = "Cadence · Added run · 20 min"


def _planned(workout_id, minutes=None, steps=None, distance_km=None, workout_type="run", title="Easy run",
             coros_name=EASY, coros_activity_id=None, plan_id="plan-1"):
    return {
        "coros_activity_id": coros_activity_id,
        "id": workout_id,
        "plan_id": plan_id,  # None: a run she added in the app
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
        "sport_name": SPORT_NAMES.get(sport_type, "Workout"),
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
    ("planned walk done as a linked hike",
     [_planned("w1", minutes=40, workout_type="walk", title="Walk", coros_name=WALKING)],
     [_activity("a1", sport_type=HIKE, minutes=45)], {WALKING: "a1"}, {"w1": ("completed", "a1")}, [], False),
    ("distance-only plan, 90% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=4.5)], A1, {"w1": ("completed", "a1")}, [], False),
    ("distance-only plan, 60% of it done", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=3.0)], A1, {"w1": ("partial", "a1")}, [], True),
    # A run she added by distance: watch steps in metres, no minutes, so it's scored on distance.
    ("added distance run, 60% of it done",
     [_planned("w1", steps=easy_distance_steps(5.0, None), distance_km=5.0, plan_id=None, coros_name=EASY)],
     [_activity("a1", minutes=40, distance_km=3.0)], A1, {"w1": ("partial", "a1")}, [], False),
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
    # The link arrives as text; an activity id that comes back as a number still pairs, and isn't an extra.
    ("a numeric activity id pairs with its text link", [_planned("w1", minutes=30)],
     [_activity(476193820551, minutes=30)], {EASY: "476193820551"}, {"w1": ("completed", 476193820551)}, [], False),
    ("rest day, nothing done", [], [], {}, {}, [], False),
    ("unplanned walk and strength are listed, no planner", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30), _activity("a2", sport_type=WALK, minutes=20),
      _activity("a3", sport_type=STRENGTH, minutes=45)], A1,
     {"w1": ("completed", "a1")}, ["a2", "a3"], False),
    ("unplanned run on a rest day asks the planner", [],
     [_activity("a1", minutes=20)], {}, {}, ["a1"], True),
    # A run she added is a one-off: missing it (or cutting it short) doesn't wake the planner.
    ("a missed added run beside a done plan run, no planner",
     [_planned("run", minutes=30), _planned("added", minutes=20, title="Added run", coros_name=ADDED, plan_id=None)],
     [_activity("a1", minutes=30)], A1, {"run": ("completed", "a1"), "added": ("missed", None)}, [], False),
    ("an added run cut short pairs with its watch entry, no unplanned run, no planner",
     [_planned("added", minutes=20, title="Added run", coros_name=ADDED, plan_id=None)],
     [_activity("a1", minutes=10)], {ADDED: "a1"}, {"added": ("partial", "a1")}, [], False),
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
    # A run she skipped today always asks the planner.
    assert needs_planner(comparison, WEDNESDAY, skipped_today=True) is True
    # Poor recovery with something to ease in the coming days always asks the planner.
    assert needs_planner(comparison, WEDNESDAY, poor_recovery=True) is True
    # So does a hard session to ease around her period.
    assert needs_planner(comparison, WEDNESDAY, period_ease=True) is True


# (case, planned, activities, linked, {workout_id: paired activity_id or None}, extra activity ids)
SAVED_ID_CASES = [
    ("a saved activity pairs without a link and isn't an extra",
     [_planned("w1", minutes=30, coros_activity_id="a1")], [_activity("a1", minutes=31)], {},
     {"w1": "a1"}, []),
    ("a saved activity beats a link pointing elsewhere; the linked one is an extra",
     [_planned("w1", minutes=30, coros_activity_id="a1")],
     [_activity("a1", minutes=31), _activity("a2", minutes=25)], {EASY: "a2"},
     {"w1": "a1"}, ["a2"]),
    ("a later row's saved activity beats an earlier row's link to it",
     [_planned("b", minutes=30), _planned("a", minutes=30, coros_name=None, coros_activity_id="a1")],
     [_activity("a1", minutes=30)], A1,
     {"b": None, "a": "a1"}, []),
    ("a saved activity not in today's list falls back to the link",
     [_planned("w1", minutes=30, coros_activity_id="gone")], [_activity("a1", minutes=30)], A1,
     {"w1": "a1"}, []),
    ("a numeric activity id pairs with its saved text id",
     [_planned("w1", minutes=30, coros_activity_id="476193820551")], [_activity(476193820551, minutes=30)], {},
     {"w1": 476193820551}, []),
]


@pytest.mark.parametrize(
    "planned, activities, linked, expected, extras",
    [case[1:] for case in SAVED_ID_CASES],
    ids=[case[0] for case in SAVED_ID_CASES],
)
def test_an_activity_already_saved_on_a_workout_stays_with_it_and_the_outcome_carries_its_actuals(
    planned, activities, linked, expected, extras
):
    comparison = compare_day(planned, activities, linked)

    by_id = {str(a["activity_id"]): a for a in activities}
    assert {o.workout_id: o.activity_id for o in comparison.outcomes} == expected
    for o in comparison.outcomes:
        assert o.activity == (by_id[str(o.activity_id)] if o.activity_id is not None else None)
        assert o.status == ("missed" if o.activity_id is None else "completed")
    assert sorted(a["activity_id"] for a in comparison.extras) == extras
