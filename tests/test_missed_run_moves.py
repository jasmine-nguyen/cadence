"""Today's missed or skipped plan run on a night the coach isn't asked (`backend/missed_run_moves.py`).

Seam: `handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle, now)`. The whole night, the
skip branches and the key-vs-easy rule are covered through `run_nightly` (tests/test_nightly.py); these cases are
the ones it doesn't reach. Turso is the only boundary faked (`backend_db` runs both back ends).
"""

import json
from datetime import date, datetime

import pytest

from backend.coros_client import MELBOURNE
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support.core_rows import seed_user_with_plan, strength_workout_row, workout_row
from tests.support.fake_coros_api import easy_run_steps

# The plan starts Mon 16 Nov, so Mon 23 Nov begins plan week 2 (to Sun 29 Nov).
MONDAY = date(2026, 11, 23)
CALM = {"poor": False, "easy_days": 3}
_INTERVALS = dict(title="Intervals", session_type="intervals", planned_duration_s=1800,
                  steps_json=json.dumps(easy_run_steps(30)))


def _missed_tonight(database, today, ad_hoc=False):
    """Her missed intervals run `today` (the plan's, or one she added) and an easy run on Thursday: (user_id, plan_id,
    the night's comparison)."""
    user_id, plan_id = seed_user_with_plan(
        database, dict(_INTERVALS, day=today.isoformat(), workout_id="today", status="missed",
                       **({"plan_id": None} if ad_hoc else {})),
        dict(_INTERVALS, day="2026-11-26", session_type="easy_run", title="Easy run"))
    outcome = WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None, ad_hoc=ad_hoc)
    return user_id, plan_id, DayComparison([outcome], [])


def _strength_day_tuesday(database, user_id, plan_id):
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-24", focus="upper_core",
                                         title="Upper body and core")])


CASES = {
    # (today, her missed run is one she added, extra rows, cycle summary, expected action, day it moves to)
    "a_strength_day_tomorrow_is_passed_over": (MONDAY, False, _strength_day_tuesday, None, "moved", "2026-11-25"),
    "her_cycle_easy_window_keeps_its_days_free": (MONDAY, False, None, {"phase": "luteal", "easy_days": 3},
                                                  "moved", "2026-11-27"),
    "missed_on_the_plan_weeks_last_day_has_no_day_left": (date(2026, 11, 29), False, None, None, "no_day", None),
    "a_run_she_added_is_never_made_up": (MONDAY, True, None, None, "none", None),
}


@pytest.mark.parametrize("today, ad_hoc, extra_rows, cycle, action, to_date", CASES.values(), ids=CASES)
def test_a_missed_key_run_moves_only_to_a_free_allowed_day_later_in_its_plan_week(
    backend_db, today, ad_hoc, extra_rows, cycle, action, to_date
):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, plan_id, comparison = _missed_tonight(database, today, ad_hoc)
    if extra_rows:
        extra_rows(database, user_id, plan_id)
    now = datetime.combine(today, datetime.min.time(), tzinfo=MELBOURNE).replace(hour=22)

    outcome = handle_missed_run(database, user_id, today, comparison, [], CALM, cycle, now)

    assert (outcome.action, outcome.to_date and outcome.to_date.isoformat()) == (action, to_date), backend_name
    copies = database.execute("SELECT scheduled_date FROM workouts WHERE adjustment_id IS NOT NULL")
    assert [row["scheduled_date"] for row in copies] == ([to_date] if to_date else [])


def test_a_run_she_adds_on_the_chosen_day_just_before_the_save_wins_and_nothing_is_saved(backend_db, monkeypatch):
    # The day was free when picked; her added run lands there before the batch: the move rolls back whole.
    from backend import missed_run_moves

    database, backend_name, _, _ = backend_db
    user_id, plan_id, comparison = _missed_tonight(database, MONDAY)
    real_save = missed_run_moves.save_app_change

    def her_add_first(*args, **kwargs):
        database.batch([workout_row(user_id, None, day="2026-11-24", title="Added run", planned_duration_s=1200)])
        return real_save(*args, **kwargs)

    monkeypatch.setattr(missed_run_moves, "save_app_change", her_add_first)
    now = datetime(2026, 11, 23, 22, 5, tzinfo=MELBOURNE)

    outcome = missed_run_moves.handle_missed_run(database, user_id, MONDAY, comparison, [], CALM, None, now)

    assert outcome.action == "changed_meanwhile", backend_name
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,)) == []
    assert database.execute("SELECT id FROM workouts WHERE adjustment_id IS NOT NULL") == []
