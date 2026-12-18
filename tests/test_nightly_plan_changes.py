"""The nightly check's plain-code plan changes (`backend/nightly_plan_changes.py`).

The whole night (the ease saved before the sync, the coach never asked) is covered through `run_nightly` in
tests/test_nightly.py; this file covers the save's all-or-nothing guard directly.
"""

from datetime import datetime, timedelta

import pytest

from backend.coros_client import MELBOURNE
from backend.nightly_plan_changes import apply_nightly_plan_changes
from backend.workout_comparison import DayComparison
from tests.support.core_rows import save_adjustment, seed_user_with_plan
from tests.support.fake_coros_api import INTERVALS_30, melbourne_day, melbourne_today


def test_a_check_in_saved_while_the_night_eased_wins_and_the_ease_saves_nothing(backend_db):
    # [A6] Poor recovery eases tomorrow's intervals, but a check-in's change lands after the night read the week
    # (`now`): her check-in wins, no row is replaced and no nightly adjustment is saved.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day=melbourne_day(1), workout_id="intervals"),
                                           start_date=melbourne_day(-7))
    now = datetime.now(MELBOURNE)
    save_adjustment(database, user_id, plan_id, "check_in", now + timedelta(seconds=1))

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], []), [],
                                         {"poor": True, "easy_days": 3}, None, now, missed_run=False)

    assert outcome.changes is None, backend_name
    assert outcome.lines == ["run_nightly: the plan changed meanwhile (another change saved first); nothing saved"]
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == ("planned", "intervals")
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []


def _skip_intervals_meanwhile(monkeypatch, database):
    """She skips tomorrow's intervals after the night read the week, just before its save."""
    from backend import nightly_plan_changes

    real = nightly_plan_changes.nightly_adjusted_tonight

    def skip_then_check(*args):
        database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = 'intervals'")
        return real(*args)

    monkeypatch.setattr(nightly_plan_changes, "nightly_adjusted_tonight", skip_then_check)


@pytest.mark.parametrize("meanwhile, line, status, nightly_saved", [
    # Her skip lands between the read and the save: the replace falls short, nothing is saved.
    ("her_skip", "run_nightly: the plan changed meanwhile (another change saved first); nothing saved",
     "skipped", 0),
    # Another nightly change already saved tonight (a rerun): nothing eased, no second adjustment.
    ("earlier_nightly_change", "run_nightly: already adjusted tonight, nothing eased", "planned", 1),
], ids=["her skip meanwhile", "already adjusted tonight"])
def test_the_ease_saves_once_a_night_and_never_over_her_edit(backend_db, monkeypatch, meanwhile, line, status,
                                                            nightly_saved):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day=melbourne_day(1), workout_id="intervals"),
                                           start_date=melbourne_day(-7))
    now = datetime.now(MELBOURNE)
    if meanwhile == "her_skip":
        _skip_intervals_meanwhile(monkeypatch, database)
    else:
        save_adjustment(database, user_id, plan_id, "nightly", now)

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], []), [],
                                         {"poor": True, "easy_days": 3}, None, now, missed_run=False)

    assert (outcome.changes, outcome.lines) == (None, [line]), backend_name
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == (status, "intervals")
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == nightly_saved
