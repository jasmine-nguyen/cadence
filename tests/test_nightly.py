"""The nightly check (`backend/nightly.py`): today's planned workouts vs today's COROS activities.

Seam: `run_nightly(database, creds, user_id, today)`. Only the system boundaries are faked:
coros-mcp (the shared in-memory COROS) and Turso (`backend_db` runs it on both back ends).
"""

import json
from datetime import datetime, timedelta

from backend import db
from tests.support.core_rows import new_id, plan_row, user_row, workout_row
from tests.support.fake_coros_api import COROS_CREDS as CREDS
from tests.support.fake_coros_api import MELBOURNE, FakeCorosCalendar, easy_run_steps


def test_a_day_that_went_to_plan_stops_early_and_a_missed_run_asks_the_planner(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    # A weekday as "today", so the Sunday rule doesn't apply.
    now = datetime.now(MELBOURNE).date()
    base = -1 if now.weekday() == 6 else 0
    today = now + timedelta(days=base)
    day = today.isoformat()

    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    easy_run, shakeout = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, day=day, workout_id=easy_run, title="Easy run",
                    steps_json=json.dumps(easy_run_steps(30)), planned_duration_s=1800),
        workout_row(user_id, None, day=day, workout_id=shakeout, title="Shakeout",
                    steps_json=json.dumps(easy_run_steps(20)), planned_duration_s=1200),  # ad-hoc
        workout_row(user_id, plan_id, day=day, status="skipped", title="Skipped run", planned_duration_s=2400),
    ])

    coros = FakeCorosCalendar()
    # 07:00 in Melbourne is the previous day in UTC: it still counts for today.
    morning = coros.add_activity(base, sport_type=100, minutes=31, hour=7, name="Runna Easy 5k")
    evening = coros.add_activity(base, sport_type=100, minutes=20, hour=18)
    walk = coros.add_activity(base, sport_type=900, minutes=15, hour=12)  # unplanned walk: listed, no planner
    coros.add_activity(base - 1, sport_type=100, minutes=45, hour=19)  # yesterday's run: not today's
    coros.add_activity(base + 1, sport_type=100, minutes=45, hour=6)  # tomorrow's: not today's
    coros.install(monkeypatch)

    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, today)

    out = capsys.readouterr().out
    assert result.needs_planner is False, backend_name
    assert {o.workout_id: (o.status, o.activity_id) for o in result.comparison.outcomes} == {
        easy_run: ("completed", morning),
        shakeout: ("completed", evening),
    }
    assert [a["activity_id"] for a in result.comparison.extras] == [walk]
    assert "run_nightly: everything matches, no planner call" in out
    assert all(call["skip_mobile"] is True for call in coros.login_calls) and coros.login_calls

    # Planned strides with no run left to match: missed, so the planner is needed.
    strides = new_id()
    database.execute(*workout_row(user_id, None, day=day, workout_id=strides, title="Strides",
                                  steps_json=json.dumps(easy_run_steps(10)), planned_duration_s=600))

    result = run_nightly(database, CREDS, user_id, today)

    out = capsys.readouterr().out
    assert result.needs_planner is True
    assert {o.workout_id: o.status for o in result.comparison.outcomes} == {
        easy_run: "completed",
        shakeout: "completed",
        strides: "missed",
    }
    assert any(line.startswith("missed Strides") for line in out.splitlines())
    assert "run_nightly: planner needed" in out
    assert "everything matches" not in out
