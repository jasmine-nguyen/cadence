"""Today's planned workouts vs completed COROS activities (`backend/workout_comparison.py`).

Seams: `compare_day(planned, activities, linked)`. Pure input → output:
planned rows are shaped like `read_planned_workouts`'s, activities like `CompletedActivity`, and `linked`
maps a Cadence calendar name to the activity id COROS tied to that entry.
"""

import json
from datetime import date

import pytest

from backend.workout_comparison import compare_day
from backend.workout_steps import easy_distance_steps
from tests.support.fake_coros_api import ADDED_WALK_ENTRY, SPORT_NAMES

DAY = "2026-11-18"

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
        "planned_duration_seconds": minutes * 60 if minutes is not None else None,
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

# (case, planned, activities, linked, {workout_id: (status, paired activity_id)}, extra activity ids)
CASES = [
    ("exactly 80% counts as done", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=24)], A1, {"w1": ("full","a1")}, []),
    ("an unlinked run is an extra and the workout is missed", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30)], {}, {"w1": ("missed", None)}, ["a1"]),
    ("an unlinked indoor run is an unplanned run", [],
     [_activity("a1", sport_type=INDOOR, minutes=20)], {}, {}, ["a1"]),
    # A walk or hike from the watch never pairs, even linked: a walk-run session is done as a run sport.
    ("a planned walk-run linked to a hike stays missed, the hike is an extra",
     [_planned("w1", minutes=40, title="Walk", coros_name=WALKING)],
     [_activity("a1", sport_type=HIKE, minutes=45)], {WALKING: "a1"}, {"w1": ("missed", None)}, ["a1"]),
    # A run she added by distance: watch steps in metres, no minutes, so it's scored on distance.
    ("added distance run, 60% of it done",
     [_planned("w1", steps=easy_distance_steps(5.0, None), distance_km=5.0, plan_id=None, coros_name=EASY)],
     [_activity("a1", minutes=40, distance_km=3.0)], A1, {"w1": ("partial", "a1")}, []),
    ("no target at all: the linked activity is done", [_planned("w1")],
     [_activity("a1", minutes=10)], A1, {"w1": ("full","a1")}, []),
    # COROS left out the activity's time or distance: not proof it was done, so partial (cautious).
    ("linked activity with no minutes is partial", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=None)], A1, {"w1": ("partial", "a1")}, []),
    ("distance plan, linked activity with no distance is partial", [_planned("w1", distance_km=5.0)],
     [_activity("a1", minutes=40, distance_km=None)], A1, {"w1": ("partial", "a1")}, []),
    ("two rows share one calendar name: the first gets the link, the other is missed",
     [_planned("first", minutes=30), _planned("second", minutes=30)],
     [_activity("a1", minutes=30)], A1, {"first": ("full","a1"), "second": ("missed", None)}, []),
    ("a link to an activity not in today's list is missed, nothing borrowed", [_planned("w1", minutes=30)],
     [_activity("a2", minutes=30)], A1, {"w1": ("missed", None)}, ["a2"]),
    ("a row never synced to the watch is missed, the run is an extra", [_planned("w1", minutes=30, coros_name=None)],
     [_activity("a1", minutes=30)], A1, {"w1": ("missed", None)}, ["a1"]),
    # The link arrives as text; an activity id that comes back as a number still pairs, and isn't an extra.
    ("a numeric activity id pairs with its text link", [_planned("w1", minutes=30)],
     [_activity(476193820551, minutes=30)], {EASY: "476193820551"}, {"w1": ("full",476193820551)}, []),
    ("rest day, nothing done", [], [], {}, {}, []),
    ("unplanned walk and strength are listed", [_planned("w1", minutes=30)],
     [_activity("a1", minutes=30), _activity("a2", sport_type=WALK, minutes=20),
      _activity("a3", sport_type=STRENGTH, minutes=45)], A1,
     {"w1": ("full","a1")}, ["a2", "a3"]),
    ("unplanned run on a rest day is an extra", [],
     [_activity("a1", minutes=20)], {}, {}, ["a1"]),
    # A run she added is a one-off: its outcome is saved like any other.
    ("a missed added run beside a done plan run",
     [_planned("run", minutes=30), _planned("added", minutes=20, title="Added run", coros_name=ADDED, plan_id=None)],
     [_activity("a1", minutes=30)], A1, {"run": ("full","a1"), "added": ("missed", None)}, []),
    ("an added run cut short pairs with its watch entry, no unplanned run",
     [_planned("added", minutes=20, title="Added run", coros_name=ADDED, plan_id=None)],
     [_activity("a1", minutes=10)], {ADDED: "a1"}, {"added": ("partial", "a1")}, []),
]


@pytest.mark.parametrize(
    "planned, activities, linked, expected, extras",
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_each_planned_workout_is_full_partial_or_missed_and_unpaired_activities_are_extras(
    planned, activities, linked, expected, extras
):
    comparison = compare_day(planned, activities, linked)

    assert {o.workout_id: (o.status, o.activity_id) for o in comparison.outcomes} == expected
    assert sorted(a["activity_id"] for a in comparison.extras) == extras


# (case, planned, activities, linked, {workout_id: paired activity_id or None}, extra activity ids)
SAVED_ID_CASES = [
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
        assert o.status == ("missed" if o.activity_id is None else "full")
    assert sorted(a["activity_id"] for a in comparison.extras) == extras


def test_watch_walks_and_hikes_are_walks_never_unplanned_runs_and_never_mark_a_planned_run_done():
    # COROS linked the walk to the easy run's entry; the walk still leaves the run missed.
    planned = [_planned("w1", minutes=30)]
    activities = [_activity("walk", sport_type=WALK, minutes=30), _activity("hike", sport_type=HIKE, minutes=60),
                  _activity("run", sport_type=INDOOR, minutes=20), _activity("gym", sport_type=STRENGTH, minutes=45)]

    comparison = compare_day(planned, activities, {EASY: "walk"})

    assert [(o.workout_id, o.status, o.activity_id) for o in comparison.outcomes] == [("w1", "missed", None)]
    assert sorted(a["activity_id"] for a in comparison.walks) == ["hike", "walk"]
    assert [a["activity_id"] for a in comparison.unplanned_runs] == ["run"]
    assert sorted(a["activity_id"] for a in comparison.extras) == ["gym", "hike", "run", "walk"]  # still reported


def _added_walk(coros_activity_id=None):
    return _planned("walk", minutes=30, workout_type="walk", title="Added walk", coros_name=ADDED_WALK_ENTRY,
                    coros_activity_id=coros_activity_id, plan_id=None)


# (case, saved activity id, activities, linked, (status, paired activity_id), unplanned run ids, walk ids)
ADDED_WALK_CASES = [
    ("started from its entry, COROS records a run: done, never an unplanned run", None,
     [_activity("a1", sport_type=RUN, minutes=30)], {ADDED_WALK_ENTRY: "a1"}, ("full", "a1"), [], []),
    ("its recording changed to Walk in COROS still pairs", None,
     [_activity("a1", sport_type=WALK, minutes=30)], {ADDED_WALK_ENTRY: "a1"}, ("full", "a1"), [], []),
    ("half of it done", None, [_activity("a1", sport_type=RUN, minutes=15)], {ADDED_WALK_ENTRY: "a1"}, ("partial", "a1"), [], []),
    ("a walk started on its own stays a watch walk and the added walk is missed", None,
     [_activity("a1", sport_type=WALK, minutes=30)], {}, ("missed", None), [], ["a1"]),
    ("an unlinked run of the same length never pairs by day or length", None,
     [_activity("a1", sport_type=RUN, minutes=30)], {}, ("missed", None), ["a1"], []),
    ("a rerun pairs again by the saved activity, leaving no extra", "a1",
     [_activity("a1", sport_type=RUN, minutes=30)], {}, ("full", "a1"), [], []),
    # [A4] Only a run or walk sport is a walk's recording: a gym session COROS linked to its entry isn't.
    ("a strength session linked to its entry never pairs", None,
     [_activity("a1", sport_type=STRENGTH, minutes=30)], {ADDED_WALK_ENTRY: "a1"}, ("missed", None), [], []),
]


@pytest.mark.parametrize(
    "saved, activities, linked, expected, unplanned_runs, walks",
    [case[1:] for case in ADDED_WALK_CASES],
    ids=[case[0] for case in ADDED_WALK_CASES],
)
def test_an_added_walk_pairs_only_with_the_activity_linked_to_its_entry_and_that_activity_is_never_an_unplanned_run(
    saved, activities, linked, expected, unplanned_runs, walks
):
    comparison = compare_day([_added_walk(coros_activity_id=saved)], activities, linked)

    assert [(o.workout_id, o.status, o.activity_id) for o in comparison.added_walks] == [("walk", *expected)]
    assert comparison.outcomes == []  # runs only
    assert [a["activity_id"] for a in comparison.unplanned_runs] == unplanned_runs
    assert [a["activity_id"] for a in comparison.walks] == walks
