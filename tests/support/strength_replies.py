"""Sample GM2 strength data for the strength coach tests: her shortlist (as `read_exercise_catalog` returns it and as
the Speediance catalogue lists it), a strength request and a valid strength coach reply.

`strength_request()` is shaped like `backend.strength_generation.build_strength_request`'s result;
`sample_strength_reply()` passes `check_strength_workout` for a leg day without ease-off. `sample_strength_workout()`
is that reply in speediance-cli's plan format, and `save_shortlist_and_strength_day` saves her shortlist and a
strength day holding it.
"""

import json
from datetime import datetime, timezone

from backend.exercise_catalog import refresh_exercise_catalog
from backend.plan_validation import STRENGTH_SESSION_ESTIMATE
from backend.strength_generation import STARTING_WEIGHTS_KG, to_speediance_plan
from backend.weekly_split import DEFAULT_STRENGTH_SESSION_MINUTES
from tests.support.core_rows import strength_workout_row

# Her saved shortlist, in `read_exercise_catalog`'s shape. The accessory follows the equipment word in the name;
# the upper-body and core muscles use the catalogue's names (`plan_validation.UPPER_CORE_MUSCLES`).
SHORTLIST = [
    {"exercise_id": 201, "name": "Jumping Jack", "muscle": "Full Body", "tab": "Warmup", "accessory": "bodyweight"},
    {"exercise_id": 202, "name": "Barbell Back Squat", "muscle": "Quads", "tab": "Training", "accessory": "barbell"},
    {"exercise_id": 203, "name": "Single-Arm Romanian Deadlift", "muscle": "Hamstrings", "tab": "Training",
     "accessory": "single_handle"},
    {"exercise_id": 204, "name": "Dual-Handle Lat Pulldown", "muscle": "Lats", "tab": "Training",
     "accessory": "dual_handles"},
    {"exercise_id": 205, "name": "Dual-Handle Chest Press", "muscle": "Pecs", "tab": "Training",
     "accessory": "dual_handles"},
    {"exercise_id": 206, "name": "Plank", "muscle": "Abs", "tab": "Bodyweight", "accessory": "bodyweight"},
    {"exercise_id": 207, "name": "Bodyweight Mystery Move", "muscle": "Mystery", "tab": "Training",
     "accessory": "bodyweight"},
]
# The same exercises as `speediance-cli library --json` lists them, and the accessories that keep all of them.
LIBRARY = [{"id": row["exercise_id"], "name": row["name"], "muscle": row["muscle"], "tab": row["tab"]}
           for row in SHORTLIST]
OWNED = frozenset({"barbell", "single_handle", "dual_handles", "bodyweight"})


CALM_RECOVERY = {"poor": False, "signs": [], "hrv_low_nights": 0, "hrv_nights_with_data": 3,
                 "rhr_above_average_bpm": 0.4, "load_ratio": 0.9, "easy_days": 3}
POOR_RECOVERY = {"poor": True, "signs": ["hrv_low", "load_ratio_high"], "hrv_low_nights": 2,
                 "hrv_nights_with_data": 3, "rhr_above_average_bpm": 6.3, "load_ratio": 1.87, "easy_days": 3}
LUTEAL_CYCLE = {"phase": "luteal", "period_expected_in_days": 2, "easy_days": 3}


def strength_request(focus="legs", ease_off=False, recovery=CALM_RECOVERY, cycle=None,
                     session_minutes=DEFAULT_STRENGTH_SESSION_MINUTES) -> dict:
    """A strength request for her shortlist above, shaped like `build_strength_request`'s."""
    return {
        "focus": focus,
        "catalog": "\n".join(f"{row['exercise_id']} {row['name']}" for row in SHORTLIST),
        "exercises_by_id": {row["exercise_id"]: dict(row) for row in SHORTLIST},
        "starting_weights_kg": dict(STARTING_WEIGHTS_KG),
        "recovery": recovery,
        "cycle": cycle,
        "ease_off": ease_off,
        "session_minutes": session_minutes,
        "session_estimate": dict(STRENGTH_SESSION_ESTIMATE),
    }


def _sets(count, reps, weight, rest):
    return [{"reps": reps, "weight": weight, "mode": 1, "rest": rest} for _ in range(count)]


def sample_strength_reply(sets_per_exercise=3) -> dict:
    """A valid leg-day reply: a warm-up, then 3 exercises of `sets_per_exercise` sets (the warm-up has 1)."""
    return {
        "title": "Legs and glutes",
        "exercises": [
            {"id": 201, "title": "Jumping Jack", "sets": _sets(1, 20, 0, 30)},
            {"id": 202, "title": "Barbell Back Squat", "sets": _sets(sets_per_exercise, 10, 8, 90)},
            {"id": 203, "title": "Single-Arm Romanian Deadlift", "sets": _sets(sets_per_exercise, 10, 3, 90)},
            {"id": 206, "title": "Plank", "sets": _sets(sets_per_exercise, 10, 0, 60)},
        ],
        "rationale": "Starts light so the movements settle in before any load goes up.",
    }


def sample_upper_core_reply() -> dict:
    """A valid upper-body/core reply: only Abs, Lats and Pecs exercises from the shortlist above. About 23 min by
    `estimate_strength_seconds` (345 + 525 + 525 s), so it fits a 30-min session."""
    return {
        "title": "Upper body and core",
        "exercises": [
            {"id": 206, "title": "Plank", "sets": _sets(3, 10, 0, 60)},
            {"id": 204, "title": "Dual-Handle Lat Pulldown", "sets": _sets(3, 10, 4, 120)},
            {"id": 205, "title": "Dual-Handle Chest Press", "sets": _sets(3, 10, 4, 120)},
        ],
        "rationale": "Keeps her legs fresh for tomorrow's run.",
    }


def sample_strength_workout(sets_per_exercise=3) -> dict:
    """`sample_strength_reply` in speediance-cli's plan format, as a strength day's `plan_json` holds it."""
    return to_speediance_plan(sample_strength_reply(sets_per_exercise))


_SAMPLE = object()


def save_shortlist_and_strength_day(database, user_id, plan_id, day, plan_json=_SAMPLE, **row_kwargs) -> None:
    """Save her shortlist, then a strength day on `day` holding `plan_json` (by default `sample_strength_workout()`,
    whose ids are all on the shortlist; None = no exercises yet). `row_kwargs` go to `strength_workout_row`."""
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime(2026, 12, 1, tzinfo=timezone.utc))
    if plan_json is _SAMPLE:
        plan_json = json.dumps(sample_strength_workout())
    database.execute(*strength_workout_row(user_id, plan_id, day=day, plan_json=plan_json, **row_kwargs))
