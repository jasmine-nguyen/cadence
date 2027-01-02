"""The nightly check (`backend/nightly.py`): today's planned workouts vs today's COROS activities.

Seam: `run_nightly(database, creds, user_id, today)`. Only the system boundaries are faked:
coros-mcp (the shared in-memory COROS) and Turso (`backend_db`).
"""

import json
import os
import re
import subprocess
import sys
from datetime import datetime, time, timedelta

import pytest

from backend import strength_achievements, strength_progression
from backend.nightly_failure_reasons import FailureReport, Reason
from backend.secrets import SecretsError
from backend.strength_results import SavedResults
from tests.support.core_rows import adjustment_row, new_id, pause_state, plan_row, planned_dates, save_adjustment, seed_user_with_plan
from tests.support.core_rows import freeze_plan_read, new_user, paired_sends, user_row, watch_walk_row, workout_row
from tests.support.fake_claude_client import FakeClient, RunsDuringCall, tagged_block
from tests.support.fake_parameter_store import PARAMETER_ENV
from tests.support.plan_replies import change, sample_adjustment
from tests.support.fake_coros_api import (
    BENCHMARK_EFFORT_CM,
    BENCHMARK_EFFORT_M,
    BENCHMARK_LAP_DETAIL,
    BENCHMARK_STEPS_JSON,
    EASY_30,
    EASY_45,
    EASY_RUN_NAME,
    INTERVALS_30,
    MELBOURNE,
    RUN_LAP_DETAIL,
    RUN_LAP_SPLITS,
    FakeCorosCalendar,
    add_linked_added_walk,
    daily_record,
    easy_run_steps,
    melbourne_day,
    melbourne_happen_day,
    melbourne_today,
    seed_easy_run_on_watch,
    timed_run,
)
from tests.support.plan_history import day_statuses
from tests.support.repo import REPO_ROOT
from tests.support.coach_usage import fill_the_month
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, store_logins_from

CREDS = SECRET_WITH_OLD_LOGINS


def _no_change_coach():
    """The coach for flagged nights these tests aren't about: it leaves the week as it is."""
    return FakeClient(text=json.dumps(sample_adjustment(no_change=True)))


def test_runs_pair_with_the_workout_coros_linked_and_a_missed_added_run_is_saved_but_asks_no_planner(
    backend_db, monkeypatch, capsys
):
    database, backend_name, _, _ = backend_db
    # A weekday as "today", so the Sunday rule doesn't apply.
    now = datetime.now(MELBOURNE).date()
    base = -1 if now.weekday() == 6 else 0
    today = now + timedelta(days=base)
    day = today.isoformat()

    user_id, plan_id = seed_user_with_plan(database)
    easy_run, shakeout = new_id(), new_id()
    database.batch([
        workout_row(user_id, plan_id, day=day, workout_id=easy_run, title="Easy run",
                    steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800,
                    coros_name="Cadence · Easy run · 30 min"),
        workout_row(user_id, None, day=day, workout_id=shakeout, title="Shakeout",
                    steps_json=json.dumps(easy_run_steps(20)), planned_duration_seconds=1200,
                    coros_name="Cadence · Shakeout · 20 min"),  # ad-hoc
    ])

    coros = FakeCorosCalendar()
    # 07:00 in Melbourne is the previous day in UTC: it still counts for today.
    morning = coros.add_activity(base, sport_type=100, minutes=31, hour=7, name="Runna Easy 5k")
    # COROS tied the shorter run to the 30-minute plan: the link beats closest length (25/30 is done).
    evening = coros.add_activity(base, sport_type=101, minutes=25, hour=18)  # indoor run
    walk = coros.add_activity(base, sport_type=900, minutes=15, hour=12)  # unplanned walk: listed, no planner
    coros.add_activity(base - 1, sport_type=100, minutes=45, hour=19)  # yesterday's run: not today's
    coros.add_activity(base + 1, sport_type=100, minutes=45, hour=6)  # tomorrow's: not today's
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=evening)
    coros.add_existing(base, "Cadence · Shakeout · 20 min", 1200, activity_id=morning)
    coros.add_existing(base, "Cadence · Strides · 10 min", 600)  # on the watch, not started
    coros.install(monkeypatch)

    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out
    assert result.needs_planner is False, backend_name
    assert {o.workout_id: (o.status, o.activity_id) for o in result.comparison.outcomes} == {
        easy_run: ("full",evening),
        shakeout: ("full",morning),
    }
    assert [a["activity_id"] for a in result.comparison.extras] == [walk]
    assert "run_nightly: everything matches, no planner call" in out
    assert [call["skip_mobile"] for call in coros.login_calls] == [True]  # one sign-in for both reads
    coros.login_calls.clear()

    # Strides she added herself that COROS never linked to a run: saved missed, but a one-off, so no planner.
    strides = new_id()
    database.execute(*workout_row(user_id, None, day=day, workout_id=strides, title="Strides",
                                  steps_json=json.dumps(easy_run_steps(10)), planned_duration_seconds=600,
                                  coros_name="Cadence · Strides · 10 min"))

    result = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out
    assert result.needs_planner is False
    assert len(coros.login_calls) == 1
    assert {o.workout_id: o.status for o in result.comparison.outcomes} == {
        easy_run: "full",
        shakeout: "full",
        strides: "missed",
    }
    assert any(line.startswith("missed Strides") for line in out.splitlines())
    assert "run_nightly: everything matches, no planner call" in out
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (strides,)) == [{"status": "missed"}]


def test_only_sunday_asks_the_planner():
    # The weekly review is the nightly check's only coach call: a partial or unplanned run is plain code too.
    from backend.nightly import needs_planner

    wednesday = datetime(2026, 11, 18).date()
    week = [wednesday + timedelta(days=offset) for offset in range(7)]
    assert [day.weekday() for day in week if needs_planner(day)] == [6]


def _weekday(day):
    """The day, or the Saturday before if it's a Sunday, so the Sunday rule doesn't apply."""
    return day - timedelta(days=1 if day.weekday() == 6 else 0)


def _monday_to_friday(day):
    """The day, or the Friday before on a weekend, so neither that night nor the next is a Sunday."""
    return day - timedelta(days=max(0, day.weekday() - 4))


def _live_session_type(database, day):
    [live] = database.execute("SELECT session_type FROM workouts WHERE scheduled_date = ? AND status = 'planned'",
                              (day,))
    return live["session_type"]


def _weekday_today():
    """Melbourne's today, or yesterday if today is Sunday, so the Sunday rule doesn't apply."""
    return _weekday(datetime.now(MELBOURNE).date())


def _without_the_sunday_review(monkeypatch):
    """Tests on the real date: a Sunday is judged like a Saturday, so only the day's own events can ask the coach."""
    from backend import nightly

    real = nightly.needs_planner
    monkeypatch.setattr(nightly, "needs_planner",
                        lambda today: real(_weekday(today)))


@pytest.mark.parametrize(
    "paused_until_offset, expected",
    [(0, []), (-1, [])],
    ids=["paused through today", "past its last day off: paused until resumed"],
)
def test_a_paused_plans_run_and_a_replaced_row_are_not_missed(backend_db, monkeypatch, paused_until_offset, expected):
    # Only live planned rows count: a run of a plan paused through today and a replaced row aren't today's plan.
    database = backend_db[0]
    today = _weekday_today()
    day = today.isoformat()
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(day=day, status="replaced", title="Old", planned_duration_seconds=1800),
        dict(day=day, workout_id="run", planned_duration_seconds=1800),
    )
    paused_until = (today + timedelta(days=paused_until_offset)).isoformat()
    database.execute("UPDATE plans SET status = 'paused', paused_until = ? WHERE id = ?", (paused_until, plan_id))
    FakeCorosCalendar().install(monkeypatch)
    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, today, limits_exempt=True)

    assert [(o.workout_id, o.status) for o in result.comparison.outcomes] == expected
    # Only what was read is saved: a paused plan's run stays planned.
    [run] = database.execute("SELECT status FROM workouts WHERE id = 'run'")
    assert run["status"] == (expected[0][1] if expected else "planned")


def _saved_results(database, user_id):
    """workout id → (status, coros_activity_id, actual_duration_seconds, actual_distance_km, actual_avg_hr)."""
    rows = database.execute(
        "SELECT id, status, coros_activity_id, actual_duration_seconds, actual_distance_km, actual_avg_hr"
        " FROM workouts WHERE user_id = ?",
        (user_id,),
    )
    return {
        r["id"]: (r["status"], r["coros_activity_id"], r["actual_duration_seconds"], r["actual_distance_km"],
                  r["actual_avg_hr"])
        for r in rows
    }


def test_results_are_saved_on_todays_workouts_and_a_rerun_only_ever_upgrades_missed_to_done(backend_db, monkeypatch):
    # Done rows carry the paired activity and its actuals; partly done is done with fewer minutes.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    day = today.isoformat()
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=day, workout_id="easy", steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800,
             coros_name="Cadence · Easy run · 30 min"),
        # Not up to it: plain code lets it go, so no moved copy joins the saved results.
        dict(day=day, workout_id="skipped", status="skipped", skip_reason="not-up-to-it", planned_duration_seconds=2400),
    )
    database.batch([  # ad-hoc rows: one plan workout per day is live at a time
        workout_row(user_id, None, day=day, workout_id="tempo", planned_duration_seconds=2400,
                    coros_name="Cadence · Tempo · 40 min"),
        workout_row(user_id, None, day=day, workout_id="strides", planned_duration_seconds=600,
                    coros_name="Cadence · Strides · 10 min"),
    ])
    coros = FakeCorosCalendar()
    easy = coros.add_activity(base, minutes=31, distance_km=5.2, hour=7)
    tempo = coros.add_activity(base, minutes=15, distance_km=2.5, hour=18)  # partly done
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=easy)
    coros.add_existing(base, "Cadence · Tempo · 40 min", 2400, activity_id=tempo)
    coros.add_existing(base, "Cadence · Strides · 10 min", 600)  # never started: missed
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    first = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    saved = _saved_results(database, user_id)
    assert saved == {
        "easy": ("completed", easy, 1860, 5.2, 135),
        "tempo": ("completed", tempo, 900, 2.5, 135),
        "strides": ("missed", None, None, None, None),
        "skipped": ("skipped", None, None, None, None),
    }, backend_name
    assert database.execute("SELECT skip_reason FROM workouts WHERE id = 'skipped'")[0]["skip_reason"] == "not-up-to-it"

    # Running it again on the same data gives the same rows and the same decision.
    second = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert _saved_results(database, user_id) == saved
    assert second.needs_planner == first.needs_planner

    # The strides turn up on a rerun for the same day: missed flips to done.
    strides = coros.add_activity(base, minutes=10, distance_km=1.5, hour=20)
    coros.entries = [e for e in coros.entries if e["name"] != "Cadence · Strides · 10 min"]
    coros.add_existing(base, "Cadence · Strides · 10 min", 600, activity_id=strides)
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert _saved_results(database, user_id)["strides"] == ("completed", strides, 600, 1.5, 135)
    done = _saved_results(database, user_id)

    # COROS then returns nothing for today: done rows never go back to missed.
    coros.activities.clear()
    coros.entries.clear()
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert _saved_results(database, user_id) == done


def test_an_unplanned_run_and_watch_walks_are_saved_once_and_a_rerun_decides_the_same(backend_db, monkeypatch, capsys):
    # The unplanned run is saved as a done one-off (no plan); a walk and a hike are saved as done one-offs marked
    # watch_walk, never as runs. A practice run first only counts them and writes nothing. A rerun adds no row and
    # still sees the run as an unplanned extra, so the planner decision (no coach on a weekday) and the log line don't
    # change.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="easy", steps_json=json.dumps(easy_run_steps(30)),
             planned_duration_seconds=1800, coros_name="Cadence · Easy run · 30 min"),
    )
    coros = FakeCorosCalendar()
    easy = coros.add_activity(base, minutes=31, distance_km=5.2, hour=7)
    extra_run = coros.add_activity(base, sport_type=100, minutes=20, distance_km=3.1, hour=17)
    walk = coros.add_activity(base, sport_type=900, minutes=15, distance_km=1.2, hour=12)
    hike = coros.add_activity(base, sport_type=104, minutes=50, distance_km=4.0, hour=9)
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=easy)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    before = _saved_results(database, user_id)
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), practice=True, limits_exempt=True)

    [counts] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("would save:")]
    assert counts.endswith(", 1 unplanned run(s), 2 walk(s)"), backend_name
    assert _saved_results(database, user_id) == before  # practice writes nothing

    first = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    assert first.needs_planner is False, backend_name
    [counts] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("saved:")]
    assert counts.endswith(", 1 unplanned run(s), 2 walk(s)")
    saved = _saved_results(database, user_id)
    one_off_ids = {row[1]: i for i, row in saved.items() if i != "easy"}
    assert saved == {
        "easy": ("completed", easy, 1860, 5.2, 135),
        one_off_ids[extra_run]: ("completed", extra_run, 1200, 3.1, 135),
        one_off_ids[walk]: ("completed", walk, 900, 1.2, 135),
        one_off_ids[hike]: ("completed", hike, 3000, 4.0, 135),
    }
    one_offs = database.execute(
        "SELECT coros_activity_id, plan_id, scheduled_date, type, title, coros_name FROM workouts"
        " WHERE user_id = ? AND id <> 'easy'", (user_id,)
    )
    assert {r["coros_activity_id"]: tuple(r.values())[1:] for r in one_offs} == {
        extra_run: (None, today.isoformat(), "run", "Running", None),
        walk: (None, today.isoformat(), "walk", "Walking", None),
        hike: (None, today.isoformat(), "walk", "Hiking", None),
    }

    second = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    assert _saved_results(database, user_id) == saved
    assert second.needs_planner == first.needs_planner
    assert [(o.workout_id, o.status) for o in second.comparison.outcomes] == [("easy", "full")]
    assert sorted(a["activity_id"] for a in second.comparison.extras) == sorted([extra_run, walk, hike])
    assert second.summary() == first.summary()


def test_a_walk_she_added_and_started_from_its_entry_is_saved_done_as_a_walk_never_as_a_run(
    backend_db, monkeypatch, capsys
):
    # COROS records the walk as a run (it went as a run workout) and links it to the entry. It's no unplanned run, so
    # nothing holds the week back, and the log counts it as an added walk, never a done run. A rerun saves no one-off.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="easy", steps_json=json.dumps(easy_run_steps(30)),
             planned_duration_seconds=1800, coros_name="Cadence · Easy run · 30 min"),
    )
    coros = FakeCorosCalendar()
    easy = coros.add_activity(base, minutes=31, distance_km=5.2, hour=7)
    walked = add_linked_added_walk(database, coros, user_id, today, workout_id="walk", minutes=40, distance_km=3.0, hour=17)
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=easy)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    for night in ("first", "rerun"):
        result = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

        out = capsys.readouterr().out.splitlines()
        assert "saved: 1 done, 0 missed, 1 added walk(s), 0 unplanned run(s), 0 walk(s)" in out, (night, backend_name)
        assert result.summary() == "1 full, 0 partial, 0 missed, 1 added walk(s), 0 extra; planner not needed", night
        assert result.comparison.unplanned_runs == []
        assert "run_nightly: everything matches, no planner call" in out
        rows = database.execute("SELECT id, type, status, coros_activity_id FROM workouts WHERE user_id = ?"
                                " ORDER BY id", (user_id,))
        assert [tuple(r.values()) for r in rows] == [
            ("easy", "run", "completed", easy), ("walk", "walk", "completed", walked)], night


def _a_planned_and_an_unplanned_run_today(database, monkeypatch):
    """Today's planned easy run done at 07:00 Melbourne (yesterday in UTC) and an unplanned run at 17:00.

    Returns (user_id, today, coros, easy run's activity id, unplanned run's activity id).
    """
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="easy", steps_json=json.dumps(easy_run_steps(30)),
             planned_duration_seconds=1800, coros_name="Cadence · Easy run · 30 min"),
    )
    coros = FakeCorosCalendar()
    easy = coros.add_activity(base, minutes=31, distance_km=5.2, hour=7)
    extra_run = coros.add_activity(base, sport_type=101, minutes=20, distance_km=3.1, hour=17)
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=easy)
    coros.install(monkeypatch)
    return user_id, today, coros, easy, extra_run


def _saved_by_activity(database, user_id, column):
    rows = database.execute(f"SELECT coros_activity_id, {column} AS value FROM workouts WHERE user_id = ?", (user_id,))
    return {r["coros_activity_id"]: r["value"] for r in rows}


def test_a_done_run_and_an_unplanned_run_are_saved_with_their_melbourne_start_time_and_a_rerun_keeps_it(
    backend_db, monkeypatch
):
    # The Activities screens show when each run started: Melbourne time, with its UTC offset.
    database, backend_name, _, _ = backend_db
    user_id, today, _, easy, extra_run = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    from backend.nightly import run_nightly

    def started_at():
        return _saved_by_activity(database, user_id, "actual_started_at")

    expected = {
        easy: datetime.combine(today, time(7), MELBOURNE).isoformat(),
        extra_run: datetime.combine(today, time(17), MELBOURNE).isoformat(),
    }

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert started_at() == expected, backend_name

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert started_at() == expected


def test_tonights_done_and_unplanned_runs_get_their_watch_rating_and_a_failed_read_never_fails_the_night(
    backend_db, monkeypatch, capsys
):
    # The watch's effort rating (feelType, lightest first) lands on tonight's runs before the coach is asked. A night
    # whose detail read fails still saves the runs (no rating) and ends normally; the next night fills them in.
    database, backend_name, _, _ = backend_db
    user_id, today, coros, easy, extra_run = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    from backend.nightly import run_nightly

    coros.activity_detail_error = RuntimeError(f"detail broke for {CREDS['COROS_PASSWORD']}")
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert _saved_by_activity(database, user_id, "effort_rating") == {easy: None, extra_run: None}, backend_name
    assert _saved_by_activity(database, user_id, "status") == {easy: "completed", extra_run: "completed"}

    coros.activity_detail_error = None
    coros.activity_details[easy] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 4}}
    coros.activity_details[extra_run] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 2}}
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert _saved_by_activity(database, user_id, "effort_rating") == {easy: "hard", extra_run: "light"}

    out, err = capsys.readouterr()
    assert "watch ratings" in out
    assert "hard" not in out + err and "detail broke" not in out + err


def test_a_sunday_coach_hears_tonights_watch_rating_and_a_practice_night_only_counts_an_earlier_one(
    backend_db, monkeypatch, capsys
):
    # [A1] The rating is saved before the coach is asked, so a run rated only on the watch (no feedback row) is in its
    # recent_feedback. [A2] A practice night reads an earlier unrated run's rating but writes nothing.
    database, backend_name, _, _ = backend_db
    user_id, today, coros, easy, _ = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    yesterday = (today - timedelta(days=1)).isoformat()
    base = (today - datetime.now(MELBOURNE).date()).days
    earlier = coros.add_activity(base - 1, minutes=25, distance_km=4.0, hour=7)
    database.execute(*workout_row(user_id, None, day=yesterday, status="completed", workout_id="earlier",
                                  coros_activity_id=str(earlier), title="Run"))
    coros.activity_details[str(earlier)] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 5}}
    coros.activity_details[easy] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 4}}
    from backend.nightly import run_nightly

    before = _all_rows(database)
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), practice=True, limits_exempt=True)
    assert "watch ratings: would save 1, no rating 0, unknown 0, not read 0" in capsys.readouterr().out.splitlines()
    assert _all_rows(database) == before, backend_name

    _with_the_sunday_review(monkeypatch)
    client = _no_change_coach()
    run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                limits_exempt=True)
    [request] = client.calls
    feedback = json.loads(tagged_block(request["messages"][0]["content"], "nightly_data"))["recent_feedback"]
    assert {(row["date"], row["effort_rating"]) for row in feedback} == {
        (yesterday, "max_effort"), (today.isoformat(), "hard")}
    assert database.execute("SELECT workout_id FROM feedback") == []  # the import writes no feedback row


def test_done_and_unplanned_runs_get_their_per_km_splits_and_a_failed_lap_read_never_loses_them(
    backend_db, monkeypatch, capsys
):
    # A night whose lap read fails still saves the run (no splits) and finishes; a rerun that reads
    # the laps fills the splits in, and a later failed read keeps them. No lap data reaches the logs.
    database, backend_name, _, _ = backend_db
    user_id, today, coros, easy, extra_run = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    from backend.nightly import run_nightly

    def splits():
        saved = _saved_by_activity(database, user_id, "actual_splits_json")
        return {activity_id: value and json.loads(value) for activity_id, value in saved.items()}

    coros.activity_detail_error = RuntimeError("lap read failed: 845.95")
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: None, extra_run: None}, backend_name
    assert _saved_by_activity(database, user_id, "status") == {easy: "completed", extra_run: "completed"}
    out = capsys.readouterr().out
    assert out.count("splits: not available for one run") == 2
    assert "845.95" not in out

    coros.activity_detail_error = None
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: RUN_LAP_SPLITS, extra_run: RUN_LAP_SPLITS}
    assert sorted(coros.detail_calls[-2:]) == sorted([(easy, 100), (extra_run, 101)])

    coros.activity_detail_error = RuntimeError("lap read failed")
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: RUN_LAP_SPLITS, extra_run: RUN_LAP_SPLITS}


def test_one_runs_failed_lap_read_keeps_the_other_runs_splits_and_a_run_without_km_laps_keeps_saved_ones(
    backend_db, monkeypatch, capsys
):
    # Each run's lap read stands alone: one failing doesn't drop the other's splits.
    # A rerun that finds no 1 km laps (empty splits) never clears splits saved before.
    database, backend_name, _, _ = backend_db
    user_id, today, coros, easy, extra_run = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    from backend.nightly import run_nightly

    def splits():
        saved = _saved_by_activity(database, user_id, "actual_splits_json")
        return {activity_id: value and json.loads(value) for activity_id, value in saved.items()}

    coros.activity_details[easy] = RuntimeError("lap read failed")
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: None, extra_run: RUN_LAP_SPLITS}, backend_name
    assert capsys.readouterr().out.count("splits: not available for one run") == 1

    whole_run_only = {"lapList": [{"lapDistance": 220000, "type": -1, "lapItemList": [{"distance": 220000, "time": 1}]}]}
    coros.activity_details = {extra_run: whole_run_only}
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: RUN_LAP_SPLITS, extra_run: RUN_LAP_SPLITS}

    coros.activity_details = {easy: whole_run_only}
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert splits() == {easy: RUN_LAP_SPLITS, extra_run: RUN_LAP_SPLITS}


def test_a_done_benchmark_gets_its_5_minute_distance_saved_once_and_a_failed_lap_read_never_clears_it(
    backend_db, monkeypatch, capsys
):
    # Only a done benchmark gets a distance: a done easy run that day doesn't. A rerun saves the same value,
    # a practice run writes nothing, and a night whose lap read fails keeps the saved value and still syncs.
    # The distance itself never reaches the output.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="benchmark", title="5-min benchmark", session_type="benchmark",
             steps_json=BENCHMARK_STEPS_JSON, planned_duration_seconds=1260, coros_name="Cadence · 5-min benchmark · 21 min"),
    )
    database.execute(*workout_row(user_id, None, day=today.isoformat(), workout_id="easy",
                                  steps_json=json.dumps(easy_run_steps(20)), planned_duration_seconds=1200,
                                  coros_name="Cadence · Easy run · 20 min"))
    coros = FakeCorosCalendar()
    benchmark = coros.add_activity(base, minutes=21, distance_km=2.4, hour=7)
    easy = coros.add_activity(base, minutes=20, distance_km=2.5, hour=17)
    coros.add_existing(base, "Cadence · 5-min benchmark · 21 min", 1260, activity_id=benchmark)
    coros.add_existing(base, "Cadence · Easy run · 20 min", 1200, activity_id=easy)
    coros.activity_details = {benchmark: BENCHMARK_LAP_DETAIL, easy: BENCHMARK_LAP_DETAIL}
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def saved():
        return _saved_by_activity(database, user_id, "benchmark_distance_metres")

    def assert_no_distance_in(out):
        for digits in (str(BENCHMARK_EFFORT_M), str(BENCHMARK_EFFORT_CM), "812.6"):
            assert digits not in out

    run_nightly(database, CREDS, user_id, today, practice=True, limits_exempt=True)
    out = capsys.readouterr().out
    assert "benchmark: would save" in out.splitlines(), backend_name
    assert database.execute("SELECT COUNT(*) AS n FROM workouts WHERE user_id = ? AND benchmark_distance_metres IS NOT NULL",
                            (user_id,)) == [{"n": 0}]  # practice saves no activity ids either, so count directly

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    out = capsys.readouterr().out
    assert saved() == {benchmark: BENCHMARK_EFFORT_M, easy: None}, backend_name
    assert out.splitlines().count("benchmark: saved") == 1
    assert_no_distance_in(out)

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)
    capsys.readouterr()
    assert saved() == {benchmark: BENCHMARK_EFFORT_M, easy: None}
    assert database.execute("SELECT COUNT(*) AS n FROM workouts WHERE user_id = ?", (user_id,)) == [{"n": 2}]

    coros.activity_detail_error = RuntimeError(f"lap read failed: {BENCHMARK_EFFORT_CM}")
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(),
                limits_exempt=True)  # doesn't raise: the night goes on
    out = capsys.readouterr().out
    assert "benchmark: not available (RuntimeError)" in out.splitlines()
    assert "nothing to change" in out.splitlines()  # the watch sync still ran after the failed read
    assert saved() == {benchmark: BENCHMARK_EFFORT_M, easy: None}
    assert_no_distance_in(out)


@pytest.mark.parametrize(
    "lap_detail, expected_lines",
    [
        (None, []),  # no activity: the benchmark is missed, no lap read, no benchmark line
        ("ordinary", ["benchmark: no 5-minute lap"]),  # an ordinary run's laps: nothing saved
        # a lap reply COROS shaped unexpectedly: the night still goes on, the failure named by its type only
        ({"lapList": [None]}, ["benchmark: not available (AttributeError)"]),
    ],
    ids=["missed benchmark", "mismatching layout", "malformed lap reply"],
)
def test_a_benchmark_night_without_a_5_minute_lap_saves_no_distance_and_still_syncs_the_coming_week(
    backend_db, monkeypatch, capsys, lap_detail, expected_lines
):
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="benchmark", title="5-min benchmark", session_type="benchmark",
             steps_json=BENCHMARK_STEPS_JSON, planned_duration_seconds=1260, coros_name="Cadence · 5-min benchmark · 21 min"),
        dict(day=(today + timedelta(days=1)).isoformat(), workout_id="tomorrow", title="Easy run",
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
    )
    coros = FakeCorosCalendar()
    coros.add_existing(base, "Cadence · 5-min benchmark · 21 min", 1260,
                       activity_id=None if lap_detail is None else "bench")
    if lap_detail is not None:
        coros.add_activity(base, activity_id="bench", minutes=21, distance_km=2.4, hour=7)
        coros.activity_details["bench"] = RUN_LAP_DETAIL if lap_detail == "ordinary" else lap_detail
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out.splitlines()
    benchmark_lines = [line for line in out if line.startswith("benchmark: ")]
    assert benchmark_lines == expected_lines, backend_name
    assert "benchmark: saved" not in out
    assert database.execute("SELECT status, benchmark_distance_metres AS m FROM workouts WHERE id = 'benchmark'") == [
        {"status": "missed" if lap_detail is None else "completed", "m": None}]
    assert "Cadence · Easy run · 30 min" in [e["name"] for e in coros.entries]


def test_a_normal_night_puts_the_coming_week_on_coros_with_one_sign_in_and_a_rerun_writes_nothing(
    backend_db, monkeypatch, capsys
):
    # Every night that isn't paused ends with the calendar sync: tomorrow plus 6 days, nothing further out.
    database, backend_name, _, _ = backend_db

    _without_the_sunday_review(monkeypatch)
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=melbourne_day(1), workout_id="tomorrow", title="Easy run",
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
        dict(day=melbourne_day(7), workout_id="seventh", title="Long run",
             steps_json=json.dumps(easy_run_steps(45)), planned_duration_seconds=2700),
        dict(day=melbourne_day(8), workout_id="eighth", title="Tempo",
             steps_json=json.dumps(easy_run_steps(40)), planned_duration_seconds=2400),
    )
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def calendar():
        return sorted((e["happenDay"], e["name"]) for e in coros.entries)

    run_nightly(database, CREDS, user_id, melbourne_today(), limits_exempt=True)

    expected = [
        (melbourne_happen_day(1), "Cadence · Easy run · 30 min"),
        (melbourne_happen_day(7), "Cadence · Long run · 45 min"),
    ]
    assert calendar() == expected, backend_name
    assert len(coros.login_calls) == 1  # the sync reuses the check's sign-in
    capsys.readouterr()
    writes = (len(coros.add_calls), len(coros.remove_calls))

    # A rerun the same night: same calendar, no COROS writes.
    run_nightly(database, CREDS, user_id, melbourne_today(), limits_exempt=True)

    assert calendar() == expected
    assert (len(coros.add_calls), len(coros.remove_calls)) == writes
    assert "nothing to change" in capsys.readouterr().out.splitlines()


def _saved_daily_signals(database, user_id):
    rows = database.execute(
        "SELECT date, sleep_hrv, hrv_baseline, hrv_range_json, rhr, training_load, load_ratio"
        " FROM daily_signals WHERE user_id = ? ORDER BY date",
        (user_id,),
    )
    return [dict(row, hrv_range_json=None if row["hrv_range_json"] is None else json.loads(row["hrv_range_json"]))
            for row in rows]


def test_every_night_saves_the_last_7_days_recovery_signals_a_rerun_overwrites_and_none_are_printed(
    backend_db, monkeypatch, capsys
):
    # One row per day (a day without the watch keeps its empty values); a practice run only counts them; a
    # failed read is noted by its type only and the night carries on.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    user_id, _ = seed_user_with_plan(database)
    no_watch = today - timedelta(days=2)
    coros = FakeCorosCalendar()
    coros.daily_records = [
        daily_record(today - timedelta(days=back)) for back in range(6, -1, -1) if today - timedelta(days=back) != no_watch
    ] + [daily_record(no_watch, sleep_hrv=None, baseline=None, interval_list=None, rhr=None, training_load=None,
                      training_load_ratio=None)]
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def expected(day, **values):
        row = dict(date=day.isoformat(), sleep_hrv=31.7, hrv_baseline=30.4, hrv_range_json=[24, 27, 33, 37], rhr=57,
                   training_load=42, load_ratio=1.23)
        return dict(row, **values)

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), practice=True, limits_exempt=True)

    assert "would save daily signals for 7 days" in capsys.readouterr().out.splitlines(), backend_name
    assert _saved_daily_signals(database, user_id) == []

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out
    assert ((today - timedelta(days=6)).strftime("%Y%m%d"), today.strftime("%Y%m%d")) in coros.daily_calls
    week = [expected(today - timedelta(days=back)) for back in range(6, -1, -1)]
    week[4] = expected(no_watch, sleep_hrv=None, hrv_baseline=None, hrv_range_json=None, rhr=None,
                       training_load=None, load_ratio=None)
    assert _saved_daily_signals(database, user_id) == week
    assert not any(value in out for value in ("31.7", "30.4", "1.23"))

    # A rerun the same night with today's numbers changed overwrites today's row, nothing added.
    coros.daily_records = [r for r in coros.daily_records if r.date != today.strftime("%Y%m%d")] + [
        daily_record(today, sleep_hrv=25.5, rhr=63, training_load_ratio=1.61)]
    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    week[6] = expected(today, sleep_hrv=25.5, rhr=63, load_ratio=1.61)
    assert _saved_daily_signals(database, user_id) == week
    capsys.readouterr()

    _fail_the_daily_read(monkeypatch)

    result = run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out
    assert result.needs_planner is False
    assert "daily signals: not available (ConnectionError)" in out.splitlines()
    assert CREDS["COROS_EMAIL"] not in out
    assert _saved_daily_signals(database, user_id) == week


def _fail_the_daily_read(monkeypatch):
    """COROS's daily-records read fails, with the account email in its text."""

    async def failing_daily_records(auth, start_day, end_day):
        raise ConnectionError(f"daily records refused for {CREDS['COROS_EMAIL']}")

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "fetch_daily_records", failing_daily_records)


def _fail_the_calendar_week_read(monkeypatch):
    """The sync's read of tomorrow plus 6 days fails, with the password in its text; today's reads still work."""
    api = sys.modules["coros_mcp.coros_api"]
    day_read = api.fetch_schedule_raw

    async def fetch_schedule_raw(auth, start_day, end_day):
        if start_day != end_day:
            raise RuntimeError(f"schedule refused for {CREDS['COROS_PASSWORD']}")
        return await day_read(auth, start_day, end_day)

    monkeypatch.setattr(api, "fetch_schedule_raw", fetch_schedule_raw)


@pytest.mark.parametrize(
    "sync_fails, message",
    [(False, "run_nightly: strength push failed (exit 1)"),
     (True, "run_nightly: COROS sync failed (RuntimeError)")],
    ids=["the push fails", "the watch sync fails too"],
)
def test_cli_a_failed_strength_push_still_updates_the_watch_then_fails_the_night_and_is_recorded_as_failed(
    backend_db, monkeypatch, capsys, tmp_path, sync_fails, message
):
    from tests.support.fake_speediance_cli import install_fake_tool

    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    name = _a_legs_day_tomorrow(database, user_id, plan_id)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    if sync_fails:
        _fail_the_calendar_week_read(monkeypatch)
    install_fake_tool(monkeypatch, tmp_path, script="exit 1\n")  # Speediance refuses the push
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == f"error: {message}"  # a sync failure outranks the push failure
    if not sync_fails:  # the watch got the week before the push was tried
        assert (melbourne_happen_day(2), "Cadence · Easy run · 30 min") in [
            (e["happenDay"], e["name"]) for e in coros.entries]
    # The push was still tried, and its record says it failed, so it's never re-sent blindly.
    assert _strength_pushes(database, user_id) == [(name, "failed")]


def _a_run_in_two_days(database):
    return seed_user_with_plan(
        database,
        dict(day=melbourne_day(2), workout_id="later", title="Easy run", planned_duration_seconds=1800,
             steps_json=json.dumps(easy_run_steps(30))),
    )


def _a_legs_day_tomorrow(database, user_id, plan_id):
    """Her shortlist saved, and tomorrow a planned legs day whose GM2 workout uses only it. Returns its name."""
    from tests.support.strength_replies import save_shortlist_and_strength_day

    save_shortlist_and_strength_day(database, user_id, plan_id, melbourne_day(1))
    return f"Cadence · {melbourne_day(1)} · Legs"


def _strength_pushes(database, user_id):
    """Her sends (name, status), the same in both tables."""
    return paired_sends(database, user_id, ("name", "status"))


def test_cli_a_practice_run_passes_tomorrows_strength_workout_through_the_tools_dry_run_and_records_nothing(
    backend_db, monkeypatch, capsys, tmp_path
):
    from tests.support.fake_speediance_cli import install_fake_tool

    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    name = _a_legs_day_tomorrow(database, user_id, plan_id)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    calls = tmp_path / "calls.txt"
    install_fake_tool(monkeypatch, tmp_path, script=f'echo "$*" >> "{calls}"\necho null\n')
    nightly = _install_cli(monkeypatch, database)

    nightly.main(["--practice"])

    [call] = calls.read_text().splitlines()
    assert call.split()[0] == "push" and "--dry-run" in call.split()
    assert f"would send {name}" in capsys.readouterr().out.splitlines()
    assert _strength_pushes(database, user_id) == []


def test_cli_a_strength_day_tomorrow_without_exercises_still_updates_the_watch_then_fails_the_night(
    backend_db, monkeypatch, capsys
):
    # The plan build's strength call failed: nothing can go to the GM2, so the alarm must email (refill, then rerun).
    from tests.support.strength_replies import save_shortlist_and_strength_day

    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, melbourne_day(1), steps_json=None)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: strength push failed (no exercises for tomorrow)"
    assert (melbourne_happen_day(2), "Cadence · Easy run · 30 min") in [
        (e["happenDay"], e["name"]) for e in coros.entries]
    assert _strength_pushes(database, user_id) == []


def test_cli_a_failed_planner_is_logged_even_when_the_watch_sync_fails_too(backend_db, monkeypatch, capsys):
    # The sync failure is the one reported; the coach's failure must still reach the logs.
    import anthropic

    database = backend_db[0]
    _, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    _fail_the_calendar_week_read(monkeypatch)
    client = FakeClient(text=json.dumps(dict(sample_adjustment(), no_change=True)))  # breaks the rules twice
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
    nightly = _install_cli(monkeypatch, database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"))
    report = FailureReport()

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([], report=report)

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: run_nightly: COROS sync failed (RuntimeError)"
    assert "run_nightly: planner failed (status=invalid)" in out.splitlines()
    # Who answered and both tries' tokens, in a line of fixed fields only (never the night's data or the reply).
    [call_line] = [line for line in out.splitlines() if line.startswith("run_nightly: coach call ")]
    assert re.fullmatch(r"run_nightly: coach call \d+ s \(claude claude-opus-5-5, tokens in/out 8400/3800\)",
                        call_line), call_line
    # The failure email names both, once each, never the password in the error's text.
    assert report.reasons == [(Reason.PLANNER, "status=invalid"), (Reason.COROS_SYNC, "RuntimeError")]


def test_cli_a_failed_planner_outranks_a_failed_strength_push_and_the_push_is_still_recorded_failed(
    backend_db, monkeypatch, capsys, tmp_path
):
    import anthropic

    from tests.support.fake_speediance_cli import install_fake_tool

    database = backend_db[0]
    user_id, plan_id, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    name = _a_legs_day_tomorrow(database, user_id, plan_id)
    coros.install(monkeypatch)
    client = FakeClient(text=json.dumps(dict(sample_adjustment(), no_change=True)))  # breaks the rules twice
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
    install_fake_tool(monkeypatch, tmp_path, script="exit 1\n")
    nightly = _install_cli(monkeypatch, database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"))

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: planner failed (status=invalid)"
    assert _strength_pushes(database, user_id) == [(name, "failed")]


@pytest.mark.parametrize("watch_or_coach", ["watch sync", "coach"])
def test_a_failed_night_reports_every_reason_in_order_and_a_strength_send_that_created_nothing_as_rerunnable(
    backend_db, monkeypatch, capsys, tmp_path, watch_or_coach
):
    # The failure email says why: every failure, not just the one raised, from the fixed reason list.
    import anthropic

    from backend.nightly import CorosSyncError, PlannerError, run_nightly
    from backend.nightly_failure_reasons import FailureReport, Reason
    from tests.support.fake_speediance_cli import install_fake_tool

    database = backend_db[0]
    if watch_or_coach == "coach":
        user_id, plan_id, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
        client = FakeClient(text=json.dumps(dict(sample_adjustment(), no_change=True)))  # breaks the rules twice
        monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
        expected = ([Reason.PLANNER, Reason.STRENGTH_SEND_RERUNNABLE], PlannerError)
    else:
        user_id, plan_id = _a_run_in_two_days(database)
        _without_the_sunday_review(monkeypatch)  # on a Sunday the coach would be asked (and fail) first
        coros, client = FakeCorosCalendar(), None
        expected = ([Reason.COROS_SYNC, Reason.STRENGTH_SEND_RERUNNABLE], CorosSyncError)
    _a_legs_day_tomorrow(database, user_id, plan_id)
    coros.install(monkeypatch)
    if watch_or_coach == "watch sync":
        _fail_the_calendar_week_read(monkeypatch)
    install_fake_tool(monkeypatch, tmp_path, script="exit 2\n")  # refused before anything reached the GM2
    report = FailureReport(user_id=user_id)

    with pytest.raises(expected[1]):  # the error raised (and so the log's error line) is unchanged
        run_nightly(database, CREDS, user_id, melbourne_today(), client=client, report=report, limits_exempt=True)

    assert [reason for reason, _detail in report.reasons] == expected[0]
    for _reason, detail in report.reasons:
        assert CREDS["COROS_PASSWORD"] not in (detail or "")


@pytest.mark.parametrize("machine_script, expected", [
    ("echo '[{\"title\": \"%s\", \"date\": \"2026-01-01\"}]'\n", "completed"),
], ids=["her session is on the machine"])
def test_cli_the_night_marks_yesterdays_sent_strength_day_done_from_the_machine_and_a_failed_read_never_fails_it(
    backend_db, monkeypatch, capsys, tmp_path, machine_script, expected
):
    from backend.strength_pushes import push_strength_workouts
    from tests.support.fake_speediance_cli import FakeSpeedianceCli, install_fake_tool
    from tests.support.strength_replies import save_shortlist_and_strength_day

    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, melbourne_day(-1), strength_id="yesterday")
    name = f"Cadence · {melbourne_day(-1)} · Legs"
    install_fake_tool(monkeypatch, tmp_path)
    push_strength_workouts(database, CREDS, user_id, melbourne_today() - timedelta(days=2),
                           run=FakeSpeedianceCli(stdout="null"))  # sent the night before
    FakeCorosCalendar().install(monkeypatch)
    install_fake_tool(monkeypatch, tmp_path, script=machine_script.replace("%s", name))
    nightly = _install_cli(monkeypatch, database)

    nightly.main([])  # never exits non-zero for the machine read

    out = capsys.readouterr().out
    [row] = database.execute("SELECT status FROM workouts WHERE type = 'strength' AND id = 'yesterday'")
    assert row["status"] == expected
    assert ("strength: 1 marked done from the machine" in out.splitlines()) == (expected == "completed")
    # No Speediance session to read its sets with: one line, and the night still ends well.
    assert "strength: results read failed (SpeedianceReadError)" in out.splitlines()
    assert name not in out


def test_what_she_lifted_is_saved_then_sets_the_next_weights_before_tomorrows_strength_workout_is_sent(
        backend_db, monkeypatch):
    database = backend_db[0]
    user_id, _plan_id = _a_run_in_two_days(database)
    FakeCorosCalendar().install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)
    calls = []
    monkeypatch.setattr(nightly, "save_strength_results",
                        lambda *args, **kwargs: calls.append("results") or SavedResults([], []))
    monkeypatch.setattr(nightly, "try_strength_progression", lambda *args: calls.append("weights") or [])
    monkeypatch.setattr(nightly, "push_strength_workouts", lambda *args, **kwargs: calls.append("push") or [])
    monkeypatch.setattr(nightly, "remove_stale_gym_workouts", lambda *args, **kwargs: calls.append("removal") or [])

    nightly.main([])

    assert calls == ["results", "weights", "push", "removal"]  # tonight's new version makes the old one stale


def test_a_failed_gym_workout_removal_is_printed_by_its_type_and_never_fails_the_night(
        backend_db, monkeypatch, capsys):
    database = backend_db[0]
    _a_run_in_two_days(database)
    FakeCorosCalendar().install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    def broken(*args, **kwargs):
        raise ValueError("held a workout name")

    monkeypatch.setattr(nightly, "remove_stale_gym_workouts", broken)
    report = FailureReport()

    nightly.main([], report=report)  # no SystemExit: the night ends well

    out = capsys.readouterr().out
    assert "run_nightly: gym workout removal failed (ValueError)" in out.splitlines()
    assert "held a workout name" not in out
    assert report.reasons == []


@pytest.mark.parametrize("argv", [[], ["--practice"]], ids=["real", "practice"])
def test_a_failed_next_weights_step_never_fails_a_real_night_nor_stops_the_push(backend_db, monkeypatch, capsys,
                                                                                 argv):
    """A real night prints the error's type and still sends tomorrow's workout; a practice run raises it."""
    database = backend_db[0]
    _a_run_in_two_days(database)
    FakeCorosCalendar().install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)
    pushed = []

    def broken(*args, **kwargs):
        raise ValueError("held her weights")

    for module in (nightly, strength_progression):  # the practice run calls it directly, the real night guarded
        monkeypatch.setattr(module, "apply_strength_progression", broken)
    monkeypatch.setattr(nightly, "push_strength_workouts", lambda *args, **kwargs: pushed.append(True) or [])
    report = FailureReport()

    if argv:
        with pytest.raises(SystemExit):
            nightly.main(argv, report=report)
        assert pushed == []
        return
    nightly.main(argv, report=report)  # no SystemExit: the night ends well

    out = capsys.readouterr().out
    assert "run_nightly: strength next weights failed (ValueError)" in out.splitlines()
    assert "held her weights" not in out
    assert pushed == [True] and report.reasons == []


# [A6] A practice night only counts them.
@pytest.mark.parametrize("argv, practice", [([], False), (["--practice"], True)], ids=["real", "practice"])
def test_achievements_are_looked_for_after_the_nights_results_with_the_sessions_saved_and_never_fail_it(
    backend_db, monkeypatch, capsys, argv, practice
):
    database = backend_db[0]
    user_id, _plan_id = _a_run_in_two_days(database)
    FakeCorosCalendar().install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)
    calls = []

    def saved_results(*args, **kwargs):
        calls.append("results")
        return SavedResults([], ["tonights-session"])

    save_achievements = nightly.save_new_achievements

    def recorded_achievements(database, user_id, today, workout_ids, dry_run=False):
        calls.append(("achievements", list(workout_ids), dry_run))
        return save_achievements(database, user_id, today, workout_ids, dry_run=dry_run)

    def broken_find(*args):
        raise ValueError("held her weights")

    monkeypatch.setattr(nightly, "save_strength_results", saved_results)
    monkeypatch.setattr(nightly, "save_new_achievements", recorded_achievements)
    monkeypatch.setattr(strength_achievements, "find_achievements", broken_find)
    report = FailureReport()

    nightly.main(argv, report=report)  # no SystemExit: the night ends well

    out = capsys.readouterr().out
    assert calls == ["results", ("achievements", ["tonights-session"], practice)]
    assert "strength: achievements check failed (ValueError)" in out.splitlines()
    assert "held her weights" not in out
    assert report.reasons == []


@pytest.mark.parametrize("sync_fails, message", [
    (False, "run_nightly: strength push failed (ValueError)"),
    (True, "run_nightly: COROS sync failed (RuntimeError)"),
], ids=["only the push breaks", "the watch sync failed first"])
def test_cli_an_unexpected_strength_push_error_names_the_push_and_never_hides_a_sync_failure(
    backend_db, monkeypatch, capsys, sync_fails, message
):
    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    FakeCorosCalendar().install(monkeypatch)
    if sync_fails:
        _fail_the_calendar_week_read(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    def broken_push(*args, **kwargs):
        raise ValueError("held her details")

    monkeypatch.setattr(nightly, "push_strength_workouts", broken_push)
    removals = []
    monkeypatch.setattr(nightly, "remove_stale_gym_workouts", lambda *args, **kwargs: removals.append(True) or [])
    report = FailureReport()

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([], report=report)

    assert removals == [True]  # a crashed send still lets the removal step run
    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == f"error: {message}"
    assert "held her details" not in out + err
    # The email names the push even when it's only printed behind a sync failure, by its type only.
    pushed = (Reason.UNEXPECTED, "strength push · ValueError")
    assert report.reasons == ([(Reason.COROS_SYNC, "RuntimeError"), pushed] if sync_fails else [pushed])


@pytest.mark.parametrize("failing", ["login", "fetch_activities"], ids=["COROS sign-in", "COROS activity read"])
def test_cli_a_failed_coros_read_still_sends_tomorrows_strength_workout_then_fails_the_night(
    backend_db, monkeypatch, capsys, tmp_path, failing
):
    from tests.support.fake_speediance_cli import install_fake_tool

    database = backend_db[0]
    user_id, plan_id = _a_run_in_two_days(database)
    name = _a_legs_day_tomorrow(database, user_id, plan_id)
    FakeCorosCalendar().install(monkeypatch)

    async def refused(*args, **kwargs):
        raise RuntimeError(f"refused for {CREDS['COROS_PASSWORD']}")

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], failing, refused)
    install_fake_tool(monkeypatch, tmp_path, script="echo null\n")
    nightly = _install_cli(monkeypatch, database)
    report = FailureReport()

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([], report=report)

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: run_nightly: COROS read failed (RuntimeError)"  # the COROS error, not the push
    assert report.reasons == [(Reason.STOPPED_BEFORE_SYNC, "RuntimeError")]  # once, though main sees it again
    assert report.user_id == user_id and report.night == melbourne_today()
    assert CREDS["COROS_PASSWORD"] not in out + err
    assert _strength_pushes(database, user_id) == [(name, "sent")]


MOVED_REASON = change("move")["reason"]


def _with_the_sunday_review(monkeypatch):
    """Tests on the real date: every night is judged like a Sunday, so the coach's weekly review is asked."""
    from backend import nightly

    real = nightly.needs_planner
    sunday = melbourne_today() + timedelta(days=6 - melbourne_today().weekday())
    monkeypatch.setattr(nightly, "needs_planner", lambda today: real(sunday))


def _missed_today_and_a_run_in_three_days(database, monkeypatch):
    """Today's 30-min easy run is on the watch but was never started (missed); a long easy run waits 3 days out. The
    plan started a week ago, so today begins a plan week and the next 6 days are all in it, whatever today's weekday.
    A miss alone never asks the coach: the night is judged like a Sunday, so the weekly review does, and the coach
    still sees today's miss."""
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(EASY_30, day=melbourne_day(0), workout_id="today", coros_name="Cadence · Easy run · 30 min"),
        dict(EASY_30, day=melbourne_day(3), workout_id="later", session_type="long_easy_run"),
        start_date=melbourne_day(-7),
    )
    _with_the_sunday_review(monkeypatch)
    coros = FakeCorosCalendar()
    coros.add_existing(0, "Cadence · Easy run · 30 min", 1800)
    return user_id, plan_id, coros


def test_a_missed_run_night_asks_the_coach_saves_its_move_then_puts_it_on_coros_and_a_rerun_asks_again_never(
    backend_db, monkeypatch, capsys
):
    # The coach moves today's missed run to tomorrow: saved (replace, don't edit) before the watch sync.
    database, backend_name, _, _ = backend_db

    user_id, plan_id, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    reply = sample_adjustment(change("move", workout_id="today", from_date=melbourne_day(0), date=melbourne_day(1)))
    client = FakeClient(text=json.dumps(reply))
    from backend.nightly import run_nightly

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(),
                         client=client, limits_exempt=True)

    out = capsys.readouterr().out
    assert len(client.calls) == 1, backend_name
    data = json.loads(tagged_block(client.calls[0]["messages"][0]["content"], "nightly_data"))
    assert [o["workout_id"] for o in data["today_outcomes"]] == ["today"]
    assert [u["workout_id"] for u in data["upcoming"]] == ["later"]
    assert result.changes == 1
    assert f"adjusted: move missed {melbourne_day(0)} → {melbourne_day(1)}" in out.splitlines()
    assert MOVED_REASON not in out  # reasons stay out of the logs

    rows = database.execute(
        "SELECT id, scheduled_date, status, why_today, adjustment_id FROM workouts WHERE user_id = ?"
        " ORDER BY scheduled_date", (user_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        (melbourne_day(0), "missed"), (melbourne_day(1), "planned"), (melbourne_day(3), "planned")]
    moved = rows[1]
    assert moved["why_today"] == MOVED_REASON
    [adjustment] = database.execute(
        "SELECT id, plan_id, source, kind, reason, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert (adjustment["id"], adjustment["plan_id"], adjustment["source"], adjustment["kind"],
            adjustment["reason"], adjustment["used_ai"]) == (moved["adjustment_id"], plan_id, "nightly", "missed",
                                                             MOVED_REASON, 1)
    # The sync ran after the save: the watch has the moved run tomorrow and the later run.
    week = sorted((e["happenDay"], e["name"]) for e in coros.entries if e["happenDay"] > melbourne_happen_day(0))
    assert week == [(melbourne_happen_day(1), "Cadence · Easy run · 30 min"),
                    (melbourne_happen_day(3), "Cadence · Easy run · 30 min")]
    writes = (len(coros.add_calls), len(coros.remove_calls))

    # A rerun the same night: no second coach call, nothing new saved or written to COROS.
    run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(), client=client,
                limits_exempt=True)

    assert len(client.calls) == 1
    assert "run_nightly: already adjusted tonight, no planner call" in capsys.readouterr().out.splitlines()
    assert len(database.execute("SELECT id FROM workouts WHERE user_id = ?", (user_id,))) == 3
    assert len(database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,))) == 1
    assert (len(coros.add_calls), len(coros.remove_calls)) == writes

    # A practice run after tonight's adjustment prints the same skip a real run would, not "would ask".
    run_nightly(database, CREDS, user_id, melbourne_today(), client=client, practice=True, limits_exempt=True)

    out = capsys.readouterr().out.splitlines()
    assert "run_nightly: already adjusted tonight, no planner call" in out
    assert not any(line.startswith("would ask the planner") for line in out)
    assert len(client.calls) == 1


def test_a_night_whose_watch_update_fails_after_the_coach_moved_a_run_reruns_without_asking_again_or_doubling_a_run(
    backend_db, monkeypatch, capsys
):
    # The coach's move is saved, then the watch sync fails (COROS makes two copies). The rerun finishes the week
    # once: no second coach call, no second adjustment, one entry per run on the watch.
    database, backend_name, _, _ = backend_db
    from backend.coros_client import CorosWriteError
    from backend.nightly import run_nightly

    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.copies = 2
    coros.install(monkeypatch)
    reply = sample_adjustment(change("move", workout_id="today", from_date=melbourne_day(0), date=melbourne_day(1)))
    client = FakeClient(text=json.dumps(reply))
    creds = dict(CREDS, CLAUDE_API_KEY="sk-test-not-real")

    with pytest.raises(CorosWriteError):
        run_nightly(database, creds, user_id, melbourne_today(), client=client, limits_exempt=True)

    assert len(client.calls) == 1, backend_name
    assert len(database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,))) == 1
    assert [(r["scheduled_date"], r["status"]) for r in database.execute(
        "SELECT scheduled_date, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))] == [
        (melbourne_day(0), "missed"), (melbourne_day(1), "planned"), (melbourne_day(3), "planned")]
    capsys.readouterr()

    coros.copies = 1
    run_nightly(database, creds, user_id, melbourne_today(), client=client, limits_exempt=True)

    assert len(client.calls) == 1
    assert "run_nightly: already adjusted tonight, no planner call" in capsys.readouterr().out.splitlines()
    assert len(database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,))) == 1
    assert len(database.execute("SELECT id FROM workouts WHERE user_id = ?", (user_id,))) == 3
    week = sorted((e["happenDay"], e["name"]) for e in coros.entries if e["happenDay"] > melbourne_happen_day(0))
    assert week == [(melbourne_happen_day(1), "Cadence · Easy run · 30 min"),
                    (melbourne_happen_day(3), "Cadence · Easy run · 30 min")]
    writes = (len(coros.add_calls), len(coros.remove_calls))

    # A third run finds the watch right and writes nothing.
    run_nightly(database, creds, user_id, melbourne_today(), client=client, limits_exempt=True)

    assert (len(coros.add_calls), len(coros.remove_calls)) == writes
    assert len(client.calls) == 1


def _save_morning_check_in(database, user_id, plan_id, today):
    """A check-in change saved just after Melbourne midnight of `today`, stamped in UTC like the code's rows."""
    save_adjustment(database, user_id, plan_id, "check_in", datetime.combine(today, time(0, 0, 1), tzinfo=MELBOURNE))


def test_after_a_morning_check_in_the_night_still_asks_the_coach_about_todays_miss(
        backend_db, monkeypatch, capsys):
    # A check-in's change doesn't hold the night: today's miss still reaches the coach.
    database = backend_db[0]

    user_id, plan_id, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    _save_morning_check_in(database, user_id, plan_id, melbourne_today())
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))
    from backend.nightly import run_nightly

    # A practice run first previews the same ask a real run makes.
    run_nightly(database, CREDS, user_id, melbourne_today(), client=client, practice=True, limits_exempt=True)
    practice_out = capsys.readouterr().out.splitlines()
    assert any(line.startswith("would ask the planner") for line in practice_out)
    assert "run_nightly: already adjusted tonight, no planner call" not in practice_out
    assert client.calls == []

    run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(), client=client,
                limits_exempt=True)

    assert len(client.calls) == 1
    assert "run_nightly: already adjusted tonight, no planner call" not in capsys.readouterr().out.splitlines()
    assert database.execute("SELECT status FROM workouts WHERE id = 'today'")[0]["status"] == "missed"
    assert (melbourne_happen_day(3), "Cadence · Easy run · 30 min") in [
        (entry["happenDay"], entry["name"]) for entry in coros.entries]


def _all_rows(database):
    """Every row of the tables a nightly run writes: compared before and after a practice run."""
    return {table: sorted(json.dumps(dict(row), sort_keys=True, default=str)
                          for row in database.execute(f"SELECT * FROM {table}"))
            for table in ("workouts", "adjustments", "plans")}


def test_a_practice_run_on_a_missed_run_night_prints_every_change_but_saves_nothing_writes_nothing_to_coros_and_asks_no_planner(
    backend_db, monkeypatch, capsys
):
    # Today's run was missed (a real run saves it and asks the coach), the run 3 days out isn't on the watch
    # yet (a real run adds it) and a stray Cadence entry sits 2 days out (a real run removes it).
    database, backend_name, _, _ = backend_db

    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.add_existing(2, "Cadence · Strides · 10 min", 600)
    coros.install(monkeypatch)
    client = _no_change_coach()
    before = _all_rows(database)
    from backend import nightly

    result = nightly.run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id,
                                 melbourne_today(), client=client, practice=True, limits_exempt=True)

    out = capsys.readouterr().out.splitlines()
    assert result.needs_planner is True, backend_name
    assert any(line.startswith("would save: 0 done, 1 missed") for line in out)
    assert any(line.startswith("would ask the planner") for line in out)
    assert f"would remove {melbourne_day(2)} Cadence · Strides · 10 min" in out
    assert f"would add {melbourne_day(3)} Cadence · Easy run · 30 min" in out
    assert not any(line.startswith(("saved:", "added ", "removed ", "adjusted:")) for line in out)
    assert _all_rows(database) == before
    assert (coros.add_calls, coros.remove_calls, coros.calls) == ([], [], [])
    assert client.calls == []

    # From the command line: the banner comes first, and still nothing is saved or written.
    _install_cli(monkeypatch, database)
    nightly.main(["--practice"])

    out = capsys.readouterr().out.splitlines()
    assert out[0] == "PRACTICE RUN: nothing is saved and COROS isn't changed"
    assert _all_rows(database) == before
    assert (coros.add_calls, coros.remove_calls, coros.calls) == ([], [], [])


_MISSED = dict(status="planned")  # on the watch, never started: the night saves it missed
MISSED_OR_SKIPPED_NIGHTS = {
    # (today's plan run, extra plan runs as {days ahead: run}, a skip 3 days ago's reason (None: no such skip),
    #  poor recovery, the day it moves to (None: let go), the adjustment's kind)
    "missed_intervals_move_to_tomorrow": (dict(INTERVALS_30, **_MISSED), {}, None, False, 1, "missed"),
    "too_busy_skip_of_intervals_moves_like_a_miss": (
        dict(INTERVALS_30, status="skipped", skip_reason="too-busy"), {}, None, False, 1, "skip"),
    "injury_skip_of_intervals_is_let_go": (
        dict(INTERVALS_30, status="skipped", skip_reason="injury"), {}, None, False, None, None),
    "a_missed_easy_run_moves_too": (dict(EASY_30, **_MISSED), {}, None, False, 1, "missed"),
    "a_shift_that_makes_three_runs_in_a_row_is_let_go": (
        dict(INTERVALS_30, **_MISSED), {2: dict(EASY_30, title="Short run")}, None, False, None, None),
    "poor_recovery_lets_a_hard_run_go_rather_than_land_it_in_its_easy_days": (
        dict(INTERVALS_30, **_MISSED), {}, None, True, None, None),
    "a_key_run_after_a_recent_injury_skip_is_let_go": (
        dict(INTERVALS_30, **_MISSED), {}, "injury", False, None, None),
}


@pytest.mark.parametrize("today_run, extra_runs, earlier_skip, poor_recovery, moved_to, kind",
                         MISSED_OR_SKIPPED_NIGHTS.values(), ids=MISSED_OR_SKIPPED_NIGHTS)
def test_a_missed_or_skipped_plan_run_is_handled_in_plain_code_without_the_coach_and_moves_to_tomorrow_when_free(
    backend_db, monkeypatch, capsys, today_run, extra_runs, earlier_skip, poor_recovery, moved_to, kind
):
    # A miss or skip alone never asks the coach. A run missed or skipped as too busy moves to tomorrow, a rest day
    # here (the shift of the week back a day), when the moved week keeps its rules and no hard session lands in poor
    # recovery's easy days, saved (copy, not edit) as a no-AI nightly adjustment before the watch sync; else it's
    # let go. Other skip reasons let it go. The skip reason is never printed or copied.
    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    # The plan started a week ago, so today begins a plan week: today + 1 … today + 6 are this week.
    runs = [dict(today_run, day=melbourne_day(0), workout_id="today",
                 coros_name=f"Cadence · {today_run['title']} · {today_run['planned_duration_seconds'] // 60} min"),
            dict(EASY_45, day=melbourne_day(3), workout_id="long")]
    runs += [dict(run, day=melbourne_day(offset)) for offset, run in extra_runs.items()]
    if earlier_skip is not None:
        runs.append(dict(EASY_30, day=melbourne_day(-3), status="skipped", skip_reason=earlier_skip))
    user_id, plan_id = seed_user_with_plan(database, *runs, start_date=melbourne_day(-7))
    coros = FakeCorosCalendar()
    coros.add_existing(0, runs[0]["coros_name"], today_run["planned_duration_seconds"])
    if poor_recovery:  # only easy runs in the next 3 days, so poor recovery alone doesn't ask the coach
        coros.daily_records = _week_of_daily_records(today, _POOR_HRV_WEEK)
    coros.install(monkeypatch)
    client = _no_change_coach()
    creds = dict(CREDS, CLAUDE_API_KEY="sk-test-not-real")
    from backend.nightly import run_nightly

    # A practice run first: decides the same way, asks no one, writes nothing.
    before = _all_rows(database)
    run_nightly(database, creds, user_id, today, client=client, practice=True, limits_exempt=True)
    practice_out = capsys.readouterr().out.splitlines()
    assert _all_rows(database) == before, backend_name
    assert not any(line.startswith("would ask the planner") for line in practice_out)

    result = run_nightly(database, creds, user_id, today, client=client, limits_exempt=True)

    out = capsys.readouterr().out
    assert (result.needs_planner, client.calls) == (False, []), backend_name
    for reason in ("too-busy", "not-up-to-it", "injury"):
        assert reason not in out, reason
    [original] = database.execute("SELECT status, skip_reason FROM workouts WHERE id = 'today'")
    assert original == {"status": today_run["status"] if today_run["status"] == "skipped" else "missed",
                        "skip_reason": today_run.get("skip_reason")}
    copies = database.execute(
        "SELECT scheduled_date, status, title, steps_json, skip_reason, why_today, adjustment_id FROM workouts"
        " WHERE user_id = ? AND adjustment_id IS NOT NULL", (user_id,))
    adjustments = database.execute(
        "SELECT id, plan_id, source, kind, reason, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    if moved_to is None:
        assert (copies, adjustments) == ([], [])
    else:
        [copy] = copies
        [adjustment] = adjustments
        assert (copy["scheduled_date"], copy["status"], copy["title"], copy["steps_json"], copy["skip_reason"]) == (
            melbourne_day(moved_to), "planned", today_run["title"], today_run["steps_json"], None)
        assert (adjustment["id"], adjustment["plan_id"], adjustment["source"], adjustment["kind"],
                adjustment["used_ai"]) == (copy["adjustment_id"], plan_id, "nightly", kind, 0)
        for reason in ("too-busy", "not-up-to-it", "injury"):
            assert reason not in (copy["why_today"] or "") + (adjustment["reason"] or ""), reason
        # Saved before the sync: the watch already has it on its new day.
        assert (melbourne_happen_day(moved_to), runs[0]["coros_name"]) in [
            (entry["happenDay"], entry["name"]) for entry in coros.entries]
    rows = len(database.execute("SELECT id FROM workouts WHERE user_id = ?", (user_id,)))

    # A rerun the same night moves nothing again.
    run_nightly(database, creds, user_id, today, client=client, limits_exempt=True)

    assert client.calls == []
    assert len(database.execute("SELECT id FROM workouts WHERE user_id = ?", (user_id,))) == rows
    assert len(database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,))) == len(adjustments)


def test_a_walk_linked_to_todays_key_run_leaves_it_missed_and_the_night_still_moves_it(backend_db, monkeypatch):
    # [A2] She started the intervals' watch entry but recorded a walk (COROS links it). The walk is saved as a watch
    # walk, never as the run: the run is missed and, as she didn't run, the missed-run rule moves it, not lets it go.
    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    name = "Cadence · Intervals · 30 min"
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=melbourne_day(0), workout_id="today", coros_name=name),
        dict(EASY_45, day=melbourne_day(3), workout_id="long"), start_date=melbourne_day(-7))
    coros = FakeCorosCalendar()
    walk = coros.add_activity(0, sport_type=900, minutes=30, distance_km=2.5, hour=7)
    coros.add_existing(0, name, 1800, activity_id=walk)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, melbourne_today(), client=_no_change_coach(), limits_exempt=True)

    [today_row] = database.execute("SELECT status, coros_activity_id FROM workouts WHERE id = 'today'")
    assert today_row == {"status": "missed", "coros_activity_id": None}, backend_name
    [saved_walk] = database.execute("SELECT plan_id, type FROM workouts WHERE coros_activity_id = ?", (walk,))
    assert saved_walk == {"plan_id": None, "type": "walk"}
    [copy] = database.execute("SELECT scheduled_date FROM workouts WHERE plan_id = ? AND adjustment_id IS NOT NULL",
                              (plan_id,))
    assert copy["scheduled_date"] == melbourne_day(1)


def test_a_practice_run_on_a_done_run_night_reports_would_save_one_done_and_reads_no_splits(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    user_id, today, coros, _, _ = _a_planned_and_an_unplanned_run_today(database, monkeypatch)
    before = _all_rows(database)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), practice=True, limits_exempt=True)

    assert "would save: 1 done, 0 missed, 1 unplanned run(s), 0 walk(s)" in capsys.readouterr().out.splitlines(), backend_name
    assert _all_rows(database) == before  # the planned run is still planned, no one-off row
    assert coros.detail_calls == []


@pytest.mark.parametrize("last_day_off, resumes", [(0, True), (1, False)], ids=["resume due", "not yet due"])
def test_a_practice_run_on_a_paused_night_writes_nothing_and_previews_the_watch_update_unless_it_resumes(
    backend_db, monkeypatch, capsys, last_day_off, resumes
):
    database, backend_name, _, _ = backend_db

    user_id, plan_id = seed_user_with_plan(
        database, dict(day=melbourne_day(1), workout_id="tomorrow", steps_json=json.dumps(easy_run_steps(30)))
    )
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (melbourne_day(-3), melbourne_day(last_day_off), plan_id))
    coros = FakeCorosCalendar()
    coros.add_existing(2, "Cadence · Old run · 30 min", 1800)  # a real resume night's sync would remove it
    coros.install(monkeypatch)
    before = _all_rows(database)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, melbourne_today(), practice=True, limits_exempt=True)

    out = capsys.readouterr().out.splitlines()
    assert (f"would resume the plan from {melbourne_day(1)}" in out) is resumes, backend_name
    assert ("calendar preview skipped: the runs would move first" in out) is resumes
    assert _all_rows(database) == before  # still paused, nothing moved
    today = str(melbourne_happen_day(0))
    # Resume due: the runs would move first, so the coming week isn't read. Still paused: the preview
    # shows the paused plan's entries leaving the watch (tomorrow plus 6 days).
    week = [] if resumes else [(str(melbourne_happen_day(1)), str(melbourne_happen_day(7)))]
    assert coros.raw_calls == [(today, today), *week]
    assert (f"would remove {melbourne_day(2)} Cadence · Old run · 30 min" in out) is not resumes
    assert (coros.schedule_calls, coros.add_calls, coros.remove_calls) == ([], [], [])


def test_cli_failed_planner_syncs_the_unchanged_week_then_exits_1_with_a_fixed_message(
    backend_db, monkeypatch, capsys
):
    # A reply that breaks the rules twice (one retry): nothing saved, the week still goes on COROS, the night fails.
    import anthropic

    database = backend_db[0]

    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    client = FakeClient(text=json.dumps(dict(sample_adjustment(), no_change=True)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)  # the Claude API boundary
    nightly = _install_cli(monkeypatch, database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"))

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: run_nightly: planner failed (status=invalid)"
    assert len(client.calls) == 2
    assert MOVED_REASON not in out + err
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,)) == []
    assert [(r["id"], r["status"]) for r in database.execute(
        "SELECT id, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))] == [
        ("today", "missed"), ("later", "planned")]
    assert (melbourne_happen_day(3), "Cadence · Easy run · 30 min") in [
        (e["happenDay"], e["name"]) for e in coros.entries]


@pytest.mark.parametrize("her_edit, line, later_status", [
    (lambda database, user_id: database.execute(
        "UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = 'later'"),
     "run_nightly: the plan changed while the coach answered; nothing saved", "skipped"),
    (lambda database, user_id: database.execute(
        "UPDATE plans SET status = 'paused', paused_on = date('now') WHERE user_id = ?", (user_id,)),
     "run_nightly: the plan was paused while the coach answered; nothing saved", "planned"),
], ids=["skipped_its_run", "paused_the_plan"])
def test_cli_coach_save_refused_after_she_edits_meanwhile_saves_nothing_and_still_syncs_the_week(
    backend_db, monkeypatch, capsys, her_edit, line, later_status
):
    # She skips the later run, or pauses, in the app while the coach moves it: her edit wins, the night is normal
    # (exit 0), nothing is saved and the watch still syncs, without the run.
    import anthropic

    database = backend_db[0]
    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    reply = sample_adjustment(change("move", workout_id="later", from_date=melbourne_day(3), date=melbourne_day(4)))
    client = RunsDuringCall(lambda: her_edit(database, user_id), json.dumps(reply))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)  # the Claude API boundary
    nightly = _install_cli(monkeypatch, database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"))

    nightly.main([])

    out, err = capsys.readouterr()
    assert len(client.calls) == 1
    assert line in out.splitlines(), out + err
    assert MOVED_REASON not in out + err
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,)) == []
    assert [(r["id"], r["status"]) for r in database.execute(
        "SELECT id, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))] == [
        ("today", "missed"), ("later", later_status)]
    # The sync ran (stamped) and put no run back on the watch.
    [user] = database.execute("SELECT coros_synced_at FROM users WHERE id = ?", (user_id,))
    assert user["coros_synced_at"] is not None
    assert [e for e in coros.entries if e["happenDay"] > melbourne_happen_day(0)] == []


def test_a_no_change_night_still_syncs_and_asks_again_next_run_and_a_drop_takes_the_run_off_coros(
    backend_db, monkeypatch, capsys
):
    # No change saves nothing (so a rerun may ask again); a remove replaces the row and the sync removes
    # its watch entry the same night.
    database = backend_db[0]

    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    later_day = melbourne_happen_day(3)
    creds = dict(CREDS, CLAUDE_API_KEY="sk-test-not-real")

    result = run_nightly(database, creds, user_id, melbourne_today(), client=_no_change_coach(), limits_exempt=True)

    assert "run_nightly: no change" in capsys.readouterr().out.splitlines()
    assert result.changes == 0 and result.summary().endswith("planner needed, 0 changes")
    assert (later_day, "Cadence · Easy run · 30 min") in [(e["happenDay"], e["name"]) for e in coros.entries]

    drop = FakeClient(text=json.dumps(sample_adjustment(
        change("remove", workout_id="later", from_date=melbourne_day(3), date=melbourne_day(3)))))
    result = run_nightly(database, creds, user_id, melbourne_today(), client=drop, limits_exempt=True)

    assert len(drop.calls) == 1
    assert f"adjusted: remove missed {melbourne_day(3)} → {melbourne_day(3)}" in capsys.readouterr().out.splitlines()
    assert result.changes == 1
    [later] = database.execute("SELECT status FROM workouts WHERE id = 'later'")
    assert later["status"] == "replaced"
    assert [e for e in coros.entries if e["happenDay"] == later_day] == []


def test_a_flagged_night_with_no_active_plan_asks_no_coach_and_doesnt_fail(backend_db, monkeypatch, capsys):
    # A finished plan and an unplanned run on a Sunday: the planner is flagged, but there's nothing to adjust.
    database = backend_db[0]
    _with_the_sunday_review(monkeypatch)

    user_id, plan_id = seed_user_with_plan(database)
    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    coros = FakeCorosCalendar()
    coros.add_activity(0, minutes=30)
    coros.install(monkeypatch)
    client = _no_change_coach()
    from backend.nightly import run_nightly

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(),
                         client=client, limits_exempt=True)

    out = capsys.readouterr().out.splitlines()
    assert result.needs_planner is True
    assert "run_nightly: no active plan, no planner call" in out
    assert client.calls == [] and result.changes is None


def _sunday_reviews(database, user_id):
    return database.execute(
        "SELECT night FROM coach_usage WHERE user_id = ? AND kind = 'sunday_review'", (user_id,))


def test_a_sunday_review_with_the_monthly_cap_reached_is_skipped_as_a_normal_night_with_the_missed_run_rule(
    backend_db, monkeypatch, capsys
):
    # Everyone not exempt has used this Melbourne month's places: her Sunday review isn't asked, and the night runs
    # as a weekday night would: today's missed intervals move to tomorrow in plain code, the watch is synced, and
    # nothing is reported as failed.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(INTERVALS_30, day=melbourne_day(0), workout_id="today", coros_name="Cadence · Intervals · 30 min"),
        dict(EASY_45, day=melbourne_day(3), workout_id="long"),
        start_date=melbourne_day(-7),
    )
    _with_the_sunday_review(monkeypatch)
    fill_the_month(database, datetime.now(MELBOURNE))
    coros = FakeCorosCalendar()
    coros.add_existing(0, "Cadence · Intervals · 30 min", INTERVALS_30["planned_duration_seconds"])
    coros.install(monkeypatch)
    client = _no_change_coach()
    report = FailureReport(user_id=user_id)
    from backend.nightly import run_nightly

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(),
                         client=client, report=report, limits_exempt=False)

    out = capsys.readouterr().out.splitlines()
    assert (result.needs_planner, client.calls, report.reasons) == (False, [], []), backend_name
    assert "run_nightly: weekly review skipped (monthly limit reached)" in out
    [adjustment] = database.execute(
        "SELECT plan_id, source, kind, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert adjustment == {"plan_id": plan_id, "source": "nightly", "kind": "missed", "used_ai": 0}
    assert (melbourne_happen_day(1), "Cadence · Intervals · 30 min") in [
        (entry["happenDay"], entry["name"]) for entry in coros.entries]
    assert _sunday_reviews(database, user_id) == []


@pytest.mark.parametrize("filled", ["one place left", "last month full"])
def test_a_sunday_review_is_asked_while_a_place_is_left_this_melbourne_month_and_its_place_counts_for_everyone(
    backend_db, monkeypatch, filled
):
    # The cap is this month's: a full last month never skips tonight's review, and the 30th place is still hers.
    # Her review's place is one of the 30 everyone not exempt shares: with it taken, someone's build is refused.
    from backend import coach_limits
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    now = datetime.now(MELBOURNE)
    if filled == "one place left":
        fill_the_month(database, now)
        [someone_place] = database.execute("SELECT id FROM coach_usage LIMIT 1")
        coach_limits.release_claim(database, someone_place["id"])
    else:
        fill_the_month(database, now - timedelta(days=32))
    client = _no_change_coach()

    run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(),
                client=client, limits_exempt=False)

    assert len(client.calls) == 1, backend_name
    assert _sunday_reviews(database, user_id) == [{"night": melbourne_day(0)}]
    newcomer = new_user(database)
    refusal = coach_limits.limit_refusal(database, newcomer, "plan_build", datetime.now(MELBOURNE))
    assert (refusal or {}).get("code") == ("monthly_limit" if filled == "one place left" else None)


SUNDAY_REVIEW_PLACES = {
    # (how the night runs, the coach calls, her sunday_review places afterwards)
    "asked_then_rerun_counts_once": ("rerun", 2, 1),
    "rerun_after_the_cap_filled_is_still_asked": ("rerun_full", 2, 1),  # her place is already paid for
    "practice_run": ("practice", 0, 0),
    "no_active_plan": ("finished", 0, 0),
    "already_adjusted_tonight": ("adjusted", 0, 0),
    "exempt": ("exempt", 1, 0),
}


@pytest.mark.parametrize("night, calls, places", SUNDAY_REVIEW_PLACES.values(), ids=SUNDAY_REVIEW_PLACES)
def test_a_sunday_review_takes_one_place_a_night_only_when_the_coach_is_really_asked(
    backend_db, monkeypatch, night, calls, places
):
    database, backend_name, _, _ = backend_db
    user_id, plan_id, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    if night == "finished":
        database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    if night == "adjusted":
        save_adjustment(database, user_id, plan_id, "nightly", datetime.now(MELBOURNE) - timedelta(minutes=5))
    client = _no_change_coach()  # a no-change reply: a rerun asks the coach again
    from backend.nightly import run_nightly

    for run in range(2 if night.startswith("rerun") else 1):
        if run and night == "rerun_full":
            fill_the_month(database, datetime.now(MELBOURNE))
        run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, melbourne_today(),
                    client=client, practice=night == "practice", limits_exempt=night == "exempt")

    assert len(client.calls) == calls, backend_name
    assert _sunday_reviews(database, user_id) == [{"night": melbourne_day(0)}] * places


def test_cli_database_failure_while_saving_the_changes_saves_nothing_and_exits_1(backend_db, monkeypatch, capsys):
    # The changes go in one transaction: a refused new row leaves no adjustment and no replaced row behind.
    import anthropic

    database = backend_db[0]
    user_id, _, coros = _missed_today_and_a_run_in_three_days(database, monkeypatch)
    coros.install(monkeypatch)
    database.execute(
        "CREATE TRIGGER refuse_adjusted_rows BEFORE INSERT ON workouts WHEN NEW.adjustment_id IS NOT NULL"
        " BEGIN SELECT RAISE(ABORT, 'database refused'); END"
    )
    client = FakeClient(text=json.dumps(sample_adjustment(
        change("move", workout_id="later", from_date=melbourne_day(3), date=melbourne_day(4)))))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
    nightly = _install_cli(monkeypatch, database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"))

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    assert (exit_info.value.code, capsys.readouterr().err.strip()) == (1, "error: run_nightly: database request failed")
    assert len(client.calls) == 1
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,)) == []
    assert [(r["id"], r["status"]) for r in database.execute(
        "SELECT id, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))] == [
        ("today", "missed"), ("later", "planned")]


def test_sunday_asks_the_planner_even_when_the_day_went_to_plan(backend_db, monkeypatch, capsys):
    # run_nightly reads the `today` it's given and applies the Sunday rule to it.
    database = backend_db[0]
    now = datetime.now(MELBOURNE).date()
    offset = (6 - now.weekday()) % 7
    sunday = now + timedelta(days=offset)
    user_id, _ = seed_user_with_plan(
        database, dict(day=sunday.isoformat(), workout_id="sun", steps_json=json.dumps(easy_run_steps(30)),
                       coros_name="Cadence · Easy run · 30 min")
    )
    coros = FakeCorosCalendar()
    run = coros.add_activity(offset, minutes=30)
    coros.add_existing(offset, "Cadence · Easy run · 30 min", 1800, activity_id=run)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, sunday, client=_no_change_coach(), limits_exempt=True)

    assert [(o.workout_id, o.status, o.activity_id) for o in result.comparison.outcomes] == [("sun", "full", run)]
    assert result.needs_planner is True
    assert "run_nightly: planner needed" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("paused_days_ago", [3, None], ids=["paused by the command", "paused by hand"])
def test_a_paused_plan_never_asks_the_planner_and_its_runs_leave_the_watch(
    backend_db, monkeypatch, capsys, paused_days_ago
):
    database = backend_db[0]
    now = datetime.now(MELBOURNE).date()
    offset = (6 - now.weekday()) % 7
    sunday = now + timedelta(days=offset)
    user_id, plan_id = seed_user_with_plan(
        database, dict(day=sunday.isoformat(), workout_id="sun", steps_json=json.dumps(easy_run_steps(30)))
    )
    database.execute("UPDATE plans SET status = 'paused', paused_until = NULL WHERE id = ?", (plan_id,))
    if paused_days_ago is not None:
        paused_on = (sunday - timedelta(days=paused_days_ago)).isoformat()
        database.execute("UPDATE plans SET paused_on = ? WHERE id = ?", (paused_on, plan_id))
    coros = FakeCorosCalendar()
    coros.add_activity(offset, minutes=40)  # a holiday run: an extra activity
    # The paused plan's entry on the watch: the night's watch update takes it off (the app's server can't).
    coros.add_existing(offset + 2, "Cadence · Old run · 30 min", 1800)
    coros.daily_records = [daily_record(sunday)]
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, sunday, limits_exempt=True)

    # A paused night still saves the recovery signals: every night, not only planned ones.
    assert [row["date"] for row in _saved_daily_signals(database, user_id)] == [sunday.isoformat()]

    assert result.needs_planner is False
    assert result.comparison.outcomes == []
    out = capsys.readouterr().out
    assert any(line.startswith("run_nightly: plan paused") for line in out.splitlines())
    assert "planner needed" not in out
    assert coros.names() == []
    assert coros.calls == [("remove", "Cadence · Old run · 30 min")]
    [run] = database.execute("SELECT status FROM workouts WHERE id = 'sun'")
    assert run["status"] == "planned"


def test_the_night_before_the_return_date_resumes_the_plan_and_puts_the_moved_runs_on_coros(
    backend_db, monkeypatch, capsys
):
    # Paused 3 days ago, back tomorrow (last day off = today). The night before changes nothing.
    database, backend_name, _, _ = backend_db

    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(day=melbourne_day(-2), workout_id="holiday", title="Easy run",
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
        dict(day=melbourne_day(1), workout_id="tomorrow", title="Long run",
             steps_json=json.dumps(easy_run_steps(45)), planned_duration_seconds=2700),
        start_date=melbourne_day(-7),  # a short break: 9 days from the plan's start to the first run back
    )
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (melbourne_day(-3), melbourne_day(0), plan_id))
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def calendar():
        return sorted((e["happenDay"], e["name"]) for e in coros.entries)

    run_nightly(database, CREDS, user_id, today - timedelta(days=1), limits_exempt=True)

    assert pause_state(database, plan_id) == ("paused", melbourne_day(-3), melbourne_day(0)), backend_name
    assert database.execute("SELECT id FROM adjustments") == []
    assert calendar() == []
    capsys.readouterr()

    # The night before the return date: resumed from tomorrow, every remaining run moved 4 days later.
    result = run_nightly(database, CREDS, user_id, today, limits_exempt=True)

    assert result.needs_planner is False
    assert pause_state(database, plan_id) == ("active", None, None)
    rows = database.execute("SELECT id, scheduled_date, status, adjustment_id FROM workouts WHERE plan_id = ?", (plan_id,))
    by_id = {r["id"]: r for r in rows}
    assert (by_id["holiday"]["status"], by_id["tomorrow"]["status"]) == ("replaced", "replaced")
    moved = [r for i, r in by_id.items() if i not in ("holiday", "tomorrow")]
    assert sorted((r["scheduled_date"], r["status"]) for r in moved) == [
        (melbourne_day(2), "planned"), (melbourne_day(5), "planned"),
    ]
    [adjustment] = database.execute("SELECT id, kind, used_ai FROM adjustments WHERE plan_id = ?", (plan_id,))
    assert (adjustment["kind"], adjustment["used_ai"]) == ("pause", 0)
    assert {r["adjustment_id"] for r in moved} == {adjustment["id"]}

    # COROS has the moved runs straight away, and no planner was asked.
    assert calendar() == [
        (melbourne_happen_day(2), "Cadence · Easy run · 30 min"),
        (melbourne_happen_day(5), "Cadence · Long run · 45 min"),
    ]
    out = capsys.readouterr().out
    assert f"run_nightly: plan resumed from {melbourne_day(1)}: 2 runs moved 4 days later" in out
    assert "planner needed" not in out


def test_pausing_today_back_tomorrow_resumes_tonight_once_and_a_rerun_adds_nothing(backend_db, monkeypatch, capsys):
    # The stored return date and the nightly's due check agree: back tomorrow → resumed tonight, 1 day later.
    # A retried run that night finds the plan active: no second move, adjustment or COROS entry.
    database = backend_db[0]
    from backend.plan_pause import pause_plan

    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(day=melbourne_day(0), workout_id="today", title="Easy run",
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
        dict(day=melbourne_day(1), workout_id="tomorrow", title="Long run",
             steps_json=json.dumps(easy_run_steps(45)), planned_duration_seconds=2700),
        start_date=melbourne_day(-7),  # a short break: 8 days from the plan's start to the first run back
    )
    pause_plan(database, user_id, today, today + timedelta(days=1))
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def state():
        adjustments = database.execute("SELECT id FROM adjustments WHERE plan_id = ?", (plan_id,))
        entries = sorted((e["happenDay"], e["name"]) for e in coros.entries)
        return pause_state(database, plan_id)[0], planned_dates(database, plan_id), len(adjustments), entries

    expected = ("active", [melbourne_day(1), melbourne_day(2)], 1, [
        (melbourne_happen_day(1), "Cadence · Easy run · 30 min"),
        (melbourne_happen_day(2), "Cadence · Long run · 45 min"),
    ])
    for _ in range(2):
        run_nightly(database, CREDS, user_id, today, limits_exempt=True)
        assert state() == expected
    out = capsys.readouterr().out
    assert out.count("run_nightly: plan resumed from") == 1
    # Today's paused run wasn't marked missed: it moved to tomorrow instead.
    assert database.execute("SELECT id FROM workouts WHERE status = 'missed'") == []


@pytest.mark.parametrize("stale_read", ["pause state", "pause state and plan"],
                         ids=["app resumed before the nightly resume", "app resumed while the nightly resume saved"])
def test_a_return_date_night_after_the_apps_resume_ends_normally_with_the_runs_moved_once(
    backend_db, monkeypatch, capsys, stale_read
):
    # Paused 3 days ago, back tomorrow; she resumes in the app after 22:00 (from the day after tomorrow) after the
    # nightly check read the plan as paused. The night's own resume saves nothing and the night goes on.
    database, backend_name, _, _ = backend_db
    from backend import nightly, plan_pause

    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(day=melbourne_day(-2), workout_id="holiday", title="Easy run",
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
        dict(day=melbourne_day(1), workout_id="tomorrow", title="Long run",
             steps_json=json.dumps(easy_run_steps(45)), planned_duration_seconds=2700),
        start_date=melbourne_day(-7),
    )
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (melbourne_day(-3), melbourne_day(0), plan_id))
    stale_state = plan_pause.read_pause_state(database, user_id)
    if stale_read == "pause state and plan":
        freeze_plan_read(database, monkeypatch, plan_id)
    plan_pause.resume_plan(database, user_id, today, today + timedelta(days=2))  # the app's resume wins
    monkeypatch.setattr(nightly, "read_pause_state", lambda database, user_id: stale_state)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    result = nightly.run_nightly(database, CREDS, user_id, today, limits_exempt=True)

    assert result.needs_planner is False
    assert pause_state(database, plan_id) == ("active", None, None), backend_name
    assert planned_dates(database, plan_id) == [melbourne_day(3), melbourne_day(6)]
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 1
    assert sorted((e["happenDay"], e["name"]) for e in coros.entries) == [
        (melbourne_happen_day(3), "Cadence · Easy run · 30 min"),
        (melbourne_happen_day(6), "Cadence · Long run · 45 min"),
    ]
    out = capsys.readouterr().out
    assert "run_nightly: plan already resumed in the app" in out
    assert "run_nightly: plan resumed from" not in out


@pytest.mark.parametrize(
    "resumed_by, days_paused, eased",
    [("app", 20, True), ("return date", 20, True), ("app", 3, False)],
    ids=["app resume after a long break", "return date resumes tonight after a long break",
         "app resume after a short break"],
)
def test_the_first_week_back_after_a_long_break_is_eased_in_plain_code_once_and_capped_by_the_week_before_it(
    backend_db, monkeypatch, capsys, resumed_by, days_paused, eased
):
    # Her last run was 5 days before the pause; the first run back is 2 days after tonight, so the break is
    # days_paused + 7 days: 27 (long) or 10 (short). The break starts the day after that last run, in plan week 4;
    # the plan week before it (week 3) had a 25-min longest run, so every run in the first week back (the first run
    # back + 6 days) becomes easy and no longer than 25 min. Week 4's own 40-min run is not the cap. One nightly
    # change with no AI, saved before the watch sync; the coach is never asked, tonight or the next night.
    database, backend_name, _, _ = backend_db
    from backend.nightly import run_nightly
    from backend.plan_pause import resume_plan

    today = _monday_to_friday(datetime.now(MELBOURNE).date())
    paused_on = today - timedelta(days=days_paused)
    start = paused_on - timedelta(days=28)
    first_back = today + timedelta(days=2)

    def run(offset, minutes, session_type, **columns):
        return dict(timed_run("Easy run" if "easy" in session_type else "Intervals", session_type, minutes),
                    day=(start + timedelta(days=offset)).isoformat(), **columns)

    user_id, plan_id = seed_user_with_plan(
        database,
        run(15, 25, "easy_run", status="completed"),  # week 3: the week before the break, longest 25 min
        run(17, 20, "intervals", status="missed"),
        run(23, 40, "long_easy_run", status="completed"),  # week 4: her last run, the break starts the next day
        # After the pause: each moves days_paused + 1 days later on the resume.
        run(28 + 1, 30, "intervals", workout_id="first back"),  # → first_back
        run(28 + 5, 45, "long_easy_run", workout_id="long"),  # → first_back + 4
        run(28 + 7, 20, "easy_run", workout_id="short easy"),  # → first_back + 6: the week back's last day
        run(28 + 8, 45, "long_easy_run", workout_id="after"),  # → first_back + 7: past the week back
        start_date=start.isoformat(), weeks_total=16, status="paused", paused_on=paused_on.isoformat(),
        paused_until=today.isoformat() if resumed_by == "return date" else None,
    )
    if resumed_by == "app":
        resume_plan(database, user_id, today, today + timedelta(days=1))
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    creds = dict(CREDS, CLAUDE_API_KEY="sk-test-not-real")

    if resumed_by == "app":  # a practice run first: never asks the coach and saves nothing
        practice_client = _no_change_coach()
        run_nightly(database, creds, user_id, today, client=practice_client, practice=True, limits_exempt=True)

        assert practice_client.calls == [], backend_name
        assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []

    client = _no_change_coach()
    result = run_nightly(database, creds, user_id, today, client=client, limits_exempt=True)

    assert pause_state(database, plan_id)[0] == "active", backend_name
    assert (result.needs_planner, client.calls) == (False, [])
    live = {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, session_type, planned_duration_seconds, steps_json, adjustment_id FROM workouts"
        " WHERE plan_id = ? AND status = 'planned'", (plan_id,))}
    week_back = {first_back: 30, first_back + timedelta(days=4): 45}
    unchanged = {first_back + timedelta(days=6): ("easy_run", 20), first_back + timedelta(days=7): ("long_easy_run", 45)}
    adjustments = database.execute(
        "SELECT id, used_ai FROM adjustments WHERE plan_id = ? AND source = 'nightly'", (plan_id,))
    if not eased:
        assert adjustments == []
        assert live[first_back.isoformat()]["session_type"] == "intervals"
        assert live[(first_back + timedelta(days=4)).isoformat()]["planned_duration_seconds"] == 45 * 60
        return
    [adjustment] = adjustments
    assert adjustment["used_ai"] == 0
    for day in week_back:
        row = live[day.isoformat()]
        assert row["session_type"] in ("easy_run", "long_easy_run"), day
        assert row["adjustment_id"] == adjustment["id"], day
        assert row["planned_duration_seconds"] == 25 * 60, day  # capped by week 3's longest run, never week 4's 40 min
        assert [step["name"] for step in json.loads(row["steps_json"])] == ["Easy run"]
    for day, (session_type, minutes) in unchanged.items():
        row = live[day.isoformat()]
        assert (row["session_type"], row["planned_duration_seconds"]) == (session_type, minutes * 60), day
        assert row["adjustment_id"] != adjustment["id"], day  # still the resume's copy
    # Saved before the sync: the first run back is already the eased run on the watch.
    assert (first_back.strftime("%Y%m%d"), "Cadence · Easy run · 25 min") in [
        (str(entry["happenDay"]), entry["name"]) for entry in coros.entries]

    # Once per resume: the next night before the first run back changes nothing more and asks no coach.
    next_client = _no_change_coach()
    result = run_nightly(database, creds, user_id, today + timedelta(days=1), client=next_client, limits_exempt=True)

    assert (result.needs_planner, next_client.calls) == (False, [])
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND source = 'nightly'",
                                (plan_id,))) == 1


def test_the_sunday_coach_cant_turn_a_first_week_back_eased_tonight_into_intervals_again(backend_db, monkeypatch):
    # Resumed after 27 days without a run, first run back in 2 days: plain code eases it, then the weekly review's
    # coach (every night judged like a Sunday) sees the whole week back as eased and its intervals reply is refused.
    database, backend_name, _, _ = backend_db
    from backend.nightly import PlannerError, run_nightly
    from backend.plan_pause import resume_plan
    from tests.support.plan_replies import easy_run_workout

    _with_the_sunday_review(monkeypatch)
    today = _monday_to_friday(datetime.now(MELBOURNE).date())
    paused_on, first_back = today - timedelta(days=20), today + timedelta(days=2)
    start = paused_on - timedelta(days=28)
    user_id, plan_id = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 25), day=(paused_on - timedelta(days=5)).isoformat(),
                       status="completed"),
        dict(timed_run("Intervals", "intervals", 30), day=(paused_on + timedelta(days=1)).isoformat()),
        start_date=start.isoformat(), weeks_total=16, status="paused", paused_on=paused_on.isoformat())
    resume_plan(database, user_id, today, today + timedelta(days=1))
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient()
    ask = client.beta.messages.create

    def reply_with_intervals(**kwargs):  # the eased run's id exists only once plain code has saved it
        [eased] = database.execute("SELECT id FROM workouts WHERE scheduled_date = ? AND status = 'planned'",
                                   (first_back.isoformat(),))
        intervals = dict(easy_run_workout(first_back, (first_back - start).days // 7 + 1, 15),
                         session_type="intervals", title="Intervals")
        client.text = json.dumps(sample_adjustment(change(
            "modify", eased["id"], first_back.isoformat(), first_back.isoformat(), workout=intervals, kind="fatigue")))
        return ask(**kwargs)

    client.beta.messages.create = reply_with_intervals

    with pytest.raises(PlannerError):
        run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                    limits_exempt=True)

    data = json.loads(tagged_block(client.calls[0]["messages"][0]["content"], "nightly_data"))
    assert data["eased_until"] == (first_back + timedelta(days=6)).isoformat(), backend_name
    assert "in the eased days, no intervals sessions" in json.dumps(client.calls[1]["messages"])  # the retry's problems
    assert _live_session_type(database, first_back.isoformat()) == "easy_run"  # the plain-code ease stands


@pytest.mark.parametrize(
    "paused_on, expected_day",
    [(-3, 3)],
    ids=["overdue after a missed night: resumes from tomorrow, moved a day further"],
)
def test_a_past_return_date_resumes_from_tomorrow_unless_the_plan_has_no_pause_day(
    backend_db, monkeypatch, paused_on, expected_day
):
    database = backend_db[0]

    user_id, plan_id = seed_user_with_plan(
        database, dict(day=melbourne_day(-2), workout_id="holiday", steps_json=json.dumps(easy_run_steps(30))),
        start_date=melbourne_day(-7),  # a short break: 9 days from the plan's start to the first run back
    )
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (paused_on and melbourne_day(paused_on), melbourne_day(-1), plan_id))
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, melbourne_today(), limits_exempt=True)

    planned = database.execute("SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status = 'planned'", (plan_id,))
    [plan] = database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,))
    if expected_day is None:
        assert (plan["status"], [r["scheduled_date"] for r in planned]) == ("paused", [melbourne_day(-2)])
        assert coros.entries == []
    else:  # paused 3 days ago, back tomorrow instead of today: moved 4 days, not 3
        assert (plan["status"], [r["scheduled_date"] for r in planned]) == ("active", [melbourne_day(2)])
        assert [e["happenDay"] for e in coros.entries] == [melbourne_happen_day(2)]


@pytest.mark.parametrize(
    "failure, message",
    [("duplicate", "run_nightly: COROS write failed"),
     ("calendar read", "run_nightly: COROS sync failed (RuntimeError)")],
    ids=["COROS makes two copies", "the sync's calendar read fails"],
)
def test_cli_coros_failure_on_a_resume_night_exits_1_with_a_fixed_message_after_resuming(
    backend_db, monkeypatch, capsys, failure, message
):
    database = backend_db[0]

    _, plan_id = seed_user_with_plan(database, dict(day=melbourne_day(-1), steps_json=json.dumps(easy_run_steps(30))))
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (melbourne_day(-2), melbourne_day(0), plan_id))
    coros = FakeCorosCalendar(copies=2 if failure == "duplicate" else 1)
    coros.install(monkeypatch)
    if failure == "calendar read":
        _fail_the_calendar_week_read(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == f"error: {message}"
    assert CREDS["COROS_PASSWORD"] not in out + err
    # The database is already resumed: a manual calendar sync puts the runs on COROS.
    [plan] = database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,))
    assert plan["status"] == "active"


def _install_cli(monkeypatch, database, store_logins=True):
    """The command reads `CREDS` as the secret and, with `store_logins`, every user has its logins stored."""
    from backend import nightly

    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS))
    _without_the_sunday_review(monkeypatch)
    if store_logins:
        store_logins_from(database, CREDS)
    return nightly


def test_cli_prints_the_back_end_then_each_outcome_for_melbournes_today(backend_db, monkeypatch, capsys):
    # `python -m backend.nightly`: the only user, Melbourne's today.
    database, backend_name, _, _ = backend_db
    today = datetime.now(MELBOURNE).date()
    seed_user_with_plan(database, dict(day=today.isoformat(), title="Easy run", planned_duration_seconds=1800,
                                       coros_name="Cadence · Easy run · 30 min"))
    coros = FakeCorosCalendar()
    run = coros.add_activity(0, minutes=31)
    coros.add_existing(0, "Cadence · Easy run · 30 min", 1800, activity_id=run)
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    nightly.main([])

    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == [
        f"database: {backend_name}",
        "weekly split: 4 run, 0 strength, 3 rest",
        "full Easy run (30 → 31 min)",
    ]
    assert "run_nightly: everything matches, no planner call" in lines


@pytest.mark.parametrize("listed, exempt", [
    (lambda email: f"jas@example.test, {email.upper()}", True),
    (lambda email: "jas@example.test", False),
    (None, False),
], ids=["listed in another case", "not listed", "no key"])
def test_cli_exempts_her_from_the_monthly_cap_only_when_the_secret_lists_her_email(
    backend_db, monkeypatch, listed, exempt
):
    database = backend_db[0]
    user_id, _ = _a_run_in_two_days(database)
    [user] = database.execute("SELECT email FROM users WHERE id = ?", (user_id,))
    nightly = _install_cli(monkeypatch, database)
    secret = dict(CREDS) if listed is None else dict(CREDS, CADENCE_INVITED_EMAILS=listed(user["email"]))
    monkeypatch.setattr(nightly, "get_secrets", lambda: secret)
    seen = []
    monkeypatch.setattr(nightly, "run_nightly", lambda *args, limits_exempt, **kwargs: seen.append(limits_exempt))

    nightly.main([])

    assert seen == [exempt]


@pytest.mark.parametrize("stored", [True, False], ids=["her login is stored", "nothing stored"])
def test_cli_signs_in_to_coros_only_with_her_stored_login_and_exits_1_without_one(
    backend_db, monkeypatch, capsys, stored
):
    from tests.support.account_logins import STORED_COROS, store_login

    database = backend_db[0]
    user_id, _ = _a_run_in_two_days(database)  # nothing today: the night asks no planner
    if stored:
        store_login(database, user_id, "coros", STORED_COROS)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database, store_logins=False)  # the secret still holds the old shared login

    if stored:
        nightly.main([])
        assert [(c["email"], c["region"]) for c in coros.login_calls] == [
            (STORED_COROS["email"], STORED_COROS["region"])]
        out, err = capsys.readouterr()
        assert STORED_COROS["password"] not in out + err
    else:
        with pytest.raises(SystemExit) as exit_info:
            nightly.main([])
        assert exit_info.value.code == 1
        assert capsys.readouterr().err.strip() == "error: run_nightly: COROS credentials missing"
        assert coros.login_calls == []  # no fallback to the secret's login


@pytest.mark.parametrize("stored", [True, False], ids=["her GM2 login is stored", "no GM2 login stored"])
def test_cli_gives_the_night_her_stored_speediance_login_never_the_secrets(backend_db, monkeypatch, stored):
    # the GM2 push and the machine read use the night's creds: a shared GM2 must never reach Jas's account
    from tests.support.account_logins import STORED_COROS, STORED_SPEEDIANCE, store_login

    database = backend_db[0]
    user_id, _ = _a_run_in_two_days(database)
    store_login(database, user_id, "coros", STORED_COROS)
    if stored:
        store_login(database, user_id, "speediance", STORED_SPEEDIANCE)
    nightly = _install_cli(monkeypatch, database, store_logins=False)
    old_gm2 = {"SPEEDIANCE_EMAIL": "jas.gm2@example.com", "SPEEDIANCE_PASSWORD": "old-gm2-pw",
               "SPEEDIANCE_REGION": "Global"}
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS, **old_gm2))
    seen = []
    monkeypatch.setattr(nightly, "run_nightly", lambda database, creds, *args, **kwargs: seen.append(creds))

    nightly.main([])

    [creds] = seen
    gm2 = {k: v for k, v in creds.items() if k.startswith("SPEEDIANCE_")}
    stored_gm2 = {"SPEEDIANCE_EMAIL": STORED_SPEEDIANCE["email"], "SPEEDIANCE_PASSWORD": STORED_SPEEDIANCE["password"],
                  "SPEEDIANCE_REGION": STORED_SPEEDIANCE["region"]}
    assert gm2 == (stored_gm2 if stored else {})


@pytest.mark.parametrize("two_users", [False, True], ids=["no users", "two users"])
def test_cli_without_exactly_one_user_exits_1_before_reading_coros(backend_db, monkeypatch, capsys, two_users):
    #
    database = backend_db[0]
    seed_user_with_plan(database)
    if two_users:
        database.batch([user_row(new_id())])
    else:
        database.batch([("DELETE FROM plans", ()), ("DELETE FROM users", ())])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database, store_logins=False)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: expected exactly one user"
    assert coros.login_calls == []


def test_nightly_reads_the_current_plans_weekly_split_and_stops_on_a_week_with_no_rest_day(
    backend_db, monkeypatch, capsys
):
    # The split is stored with the plan (`days_per_week` = run days); a finished plan isn't the current one.
    database = backend_db[0]
    today = _weekday_today()
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([
        ("UPDATE plans SET days_per_week = 3, strength_days_per_week = 2 WHERE id = ?", (plan_id,)),
        plan_row(new_id(), user_id, status="finished"),
    ])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly
    from backend.weekly_split import WeeklySplit

    result = run_nightly(database, CREDS, user_id, today, limits_exempt=True)

    assert result.weekly_split == WeeklySplit(run_days=3, strength_days=2)
    assert "weekly split: 3 run, 2 strength, 2 rest" in capsys.readouterr().out.splitlines()

    # No current plan: the run goes on and says so.
    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    result = run_nightly(database, CREDS, user_id, today, limits_exempt=True)
    assert result.weekly_split is None
    assert "weekly split: no active plan" in capsys.readouterr().out.splitlines()

    # A stored 7-run week (the database allows it) stops `python -m backend.nightly` before COROS is read.
    database.execute(
        "UPDATE plans SET status = 'active', days_per_week = 7, strength_days_per_week = 0 WHERE id = ?", (plan_id,)
    )
    coros.login_calls.clear()
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    err = capsys.readouterr().err.strip()
    assert exit_info.value.code == 1
    assert err.startswith("error: run_nightly: weekly split: ")
    assert "rest day" in err
    assert coros.login_calls == []


def test_cli_coros_failure_exits_1_without_showing_the_error_text(backend_db, monkeypatch, capsys):
    # coros-mcp errors may carry credentials: only the stage and the error type are shown.
    database = backend_db[0]
    seed_user_with_plan(database)
    FakeCorosCalendar().install(monkeypatch)

    async def failing_login(email, password, *args, **kwargs):
        raise RuntimeError(f"login refused for {email} / {password}")

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "login", failing_login)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: run_nightly: COROS read failed (RuntimeError)"
    assert CREDS["COROS_EMAIL"] not in out + err and CREDS["COROS_PASSWORD"] not in out + err


def test_cli_database_failure_exits_1_with_a_fixed_message(backend_db, monkeypatch, capsys):
    # An unmigrated database makes the first query fail.
    database = backend_db[0]
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database, store_logins=False)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: database request failed"
    assert coros.login_calls == []


@pytest.mark.parametrize(
    ("error", "message"),
    [
        # Every other SecretsError reads the same, whatever its own text says.
        (SecretsError("secret is not valid JSON"), "error: run_nightly: could not read secret"),
        # Anything else is masked like any other unexpected error: type only, no text.
        (RuntimeError(f"token {CREDS['COROS_PASSWORD']} rejected"), "error: run_nightly: database failed (RuntimeError)"),
    ],
)
def test_cli_unreadable_secret_exits_1_with_a_fixed_message(backend_db, monkeypatch, capsys, error, message):
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, backend_db[0], store_logins=False)

    def unreadable_secret():
        raise error

    monkeypatch.setattr(nightly, "get_secrets", unreadable_secret)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main([])

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == message
    assert CREDS["COROS_PASSWORD"] not in out + err
    assert coros.login_calls == []


def test_cli_with_no_env_or_secret_exits_1_with_a_fixed_message_and_no_traceback(tmp_path):
    # A real `python -m backend.nightly` run with no .env and no AWS secret: fixed message, no traceback.
    env = {k: v for k, v in os.environ.items() if k not in PARAMETER_ENV}
    env["PYTHONPATH"] = str(REPO_ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "backend.nightly"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 1, result.stderr
    assert result.stderr.startswith("error: run_nightly: ")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("added_run_skipped_too", [False, True],
                         ids=["only the plan run", "an added run skipped the same day too"])
def test_a_night_whose_only_run_she_skipped_lets_it_go_in_plain_code_and_never_logs_the_reason(
    backend_db, monkeypatch, capsys, added_run_skipped_too
):
    # A skip alone never asks the coach: an injury skip is let go (never moved) and the row stays skipped with its
    # reason. The reason never reaches stdout. An added run she removed the same day changes nothing.
    database, backend_name, _, _ = backend_db
    reason = "injury"
    today = _weekday_today()
    added = [dict(plan_id=None, day=today.isoformat(), workout_id="added", status="skipped",
                  skip_reason="too-busy", planned_duration_seconds=1800, title="Added run",
                  coros_name="Cadence · Added run · 30 min")] if added_run_skipped_too else []
    user_id, _ = seed_user_with_plan(
        database,
        dict(day=today.isoformat(), workout_id="skipped", status="skipped", skip_reason=reason,
             steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800),
        *added,
    )
    FakeCorosCalendar().install(monkeypatch)
    client = _no_change_coach()
    from backend.nightly import run_nightly

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                         limits_exempt=True)

    assert (result.needs_planner, client.calls) == (False, []), backend_name
    assert result.comparison.outcomes == []
    out = capsys.readouterr().out
    assert "run_nightly: skipped session let go, no planner call" in out.splitlines()
    for logged in ("injury", "too-busy", "not-up-to-it"):
        assert logged not in out, logged
    [row] = database.execute("SELECT status, skip_reason FROM workouts WHERE id = 'skipped'")
    assert row == {"status": "skipped", "skip_reason": reason}
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,)) == []


@pytest.mark.parametrize("case", ["ahead"],
                         ids=["a skip made ahead, for tomorrow"])
def test_a_skip_made_ahead_of_a_finished_plan_or_of_an_added_run_is_left_alone_tonight(
        backend_db, monkeypatch, capsys, case):
    # Only today's skip of an active plan's run is handled tonight: otherwise a night with nothing planned still
    # matches and nobody is asked. Skipping is how she removes a run she added (no plan), and that's never made up.
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    user_id, plan_id = seed_user_with_plan(database)
    if case == "finished plan":
        plan_id = new_id()
        database.batch([plan_row(plan_id, user_id, status="finished")])
    if case == "added run":
        database.batch([workout_row(user_id, None, day=today.isoformat(), status="skipped", skip_reason="too-busy",
                                    planned_duration_seconds=1800, title="Added run",
                                    coros_name="Cadence · Added run · 30 min")])
    else:
        day_offset = 1 if case == "ahead" else 0
        database.batch([workout_row(user_id, plan_id, day=(today + timedelta(days=day_offset)).isoformat(),
                                    status="skipped", skip_reason="injury", planned_duration_seconds=1800)])
    FakeCorosCalendar().install(monkeypatch)
    client = _no_change_coach()
    from backend.nightly import run_nightly

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                         limits_exempt=True)

    assert (result.needs_planner, client.calls) == (False, []), backend_name
    assert "run_nightly: everything matches, no planner call" in capsys.readouterr().out


_POOR_HRV = dict(sleep_hrv=21.3, baseline=30.4)  # more than 10% under her own baseline
_POOR_HRV_WEEK = [{}] * 4 + [_POOR_HRV] * 3  # the last 3 of 7 nights low


def _week_of_daily_records(today, nights):
    """COROS daily records for the 7 days to `today`, one per entry of `nights` (oldest first)."""
    return [daily_record(today - timedelta(days=6 - index), **values) for index, values in enumerate(nights)]


def _save_poor_hrv_nights(database, user_id, today):
    """Low HRV saved for the last 3 nights to `today`, as earlier nights' checks would have saved it."""
    from backend.recovery_signals import save_daily_signals

    save_daily_signals(database, user_id, [
        {"date": (today - timedelta(days=back)).isoformat(), "sleep_hrv": _POOR_HRV["sleep_hrv"],
         "hrv_baseline": _POOR_HRV["baseline"]} for back in (2, 1, 0)], datetime.now(MELBOURNE))

_NO_WATCH = dict(sleep_hrv=None, baseline=None, interval_list=None, rhr=None, training_load=None,
                 training_load_ratio=None)
RECOVERY_NIGHTS = {
    # (each of the last 7 days' numbers, oldest first; the plan's workout to ease: days ahead and session type
    #  (a None plan makes it her own added run); whether it's eased)
    "hrv_low_3_nights_with_intervals_in_2_days": (_POOR_HRV_WEEK, (2, "intervals", True), True),
    "hrv_low_with_a_long_run_in_3_days": (_POOR_HRV_WEEK, (3, "long_easy_run", True), True),
    "load_ratio_high_with_a_benchmark_tomorrow": ([{}] * 6 + [dict(training_load_ratio=1.6)],
                                                  (1, "benchmark", True), True),
    "hrv_low_with_only_an_easy_run_ahead": (_POOR_HRV_WEEK, (1, "easy_run", True), False),
    "hrv_low_with_intervals_4_days_away": (_POOR_HRV_WEEK, (4, "intervals", True), False),
    "hrv_low_with_only_her_own_added_run_ahead": (_POOR_HRV_WEEK, (1, "intervals", False), False),
    "her_normal_numbers_with_intervals_tomorrow": ([{}] * 7, (1, "intervals", True), False),
    "no_watch_all_week_with_intervals_tomorrow": ([_NO_WATCH] * 7, (1, "intervals", True), False),
}


def _poor_recovery_night(database, monkeypatch, nights, ahead):
    """A weekday night with `nights` of COROS recovery numbers (oldest first) and the plan's `ahead` workout
    (days ahead, session type, in the plan). Returns (today, the workout's day, user_id, plan_id)."""
    today = _weekday_today()
    days_ahead, session_type, in_plan = ahead
    hard_day = (today + timedelta(days=days_ahead)).isoformat()
    user_id, plan_id = seed_user_with_plan(database, dict(
        day=hard_day, workout_id="hard", title="Hard run", session_type=session_type, planned_duration_seconds=1800,
        steps_json=json.dumps(easy_run_steps(30)), **({} if in_plan else {"plan_id": None})))
    coros = FakeCorosCalendar()
    coros.daily_records = _week_of_daily_records(today, nights)
    coros.install(monkeypatch)
    return today, hard_day, user_id, plan_id


@pytest.mark.parametrize("nights, ahead, eased", RECOVERY_NIGHTS.values(), ids=RECOVERY_NIGHTS)
def test_poor_recovery_eases_a_hard_session_or_long_run_in_the_next_3_days_in_plain_code(
    backend_db, monkeypatch, capsys, nights, ahead, eased
):
    # Poor recovery (any one sign) eases the plan's hard session, benchmark or long run in the next 3 days to an easy
    # run, saved as kind `fatigue` with no coach. Missing signals never ease, her own added runs are left alone, and no
    # health number is printed.
    database = backend_db[0]
    today, hard_day, user_id, _ = _poor_recovery_night(database, monkeypatch, nights, ahead)
    from backend.nightly import run_nightly

    coach = _no_change_coach()
    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=coach,
                         limits_exempt=True)

    out = capsys.readouterr().out
    assert not any(value in out for value in ("21.3", "30.4"))
    assert (result.needs_planner, coach.calls) == (False, [])
    kinds = [row["kind"] for row in database.execute("SELECT kind FROM adjustments WHERE user_id = ?", (user_id,))]
    assert kinds == (["fatigue"] if eased else [])
    assert _live_session_type(database, hard_day) == ("easy_run" if eased else ahead[1])


# [A1] The whole night: the swap is saved before tomorrow's GM2 send, so the machine gets upper body & core.
def test_poor_recovery_sends_tomorrows_leg_day_to_the_gm2_as_the_plans_upper_body_workout(backend_db, monkeypatch):
    from tests.support.core_rows import strength_workout_row

    database = backend_db[0]
    nights, ahead, _ = RECOVERY_NIGHTS["hrv_low_3_nights_with_intervals_in_2_days"]
    today, _, user_id, plan_id = _poor_recovery_night(database, monkeypatch, nights, ahead)
    tomorrow = (today + timedelta(days=1)).isoformat()
    _a_legs_day_tomorrow(database, user_id, plan_id)
    database.execute(*strength_workout_row(user_id, plan_id, day=(today - timedelta(days=1)).isoformat(),
                                           focus="upper_core", title="Upper body & core strength",
                                           steps_json='{"upper": true}', status="completed"))
    from backend import nightly

    sent = []

    def recorded_push(database, creds, user_id, today, dry_run=False):
        sent.extend(database.execute(
            "SELECT session_type, title, steps_json FROM workouts WHERE type = 'strength' AND status = 'planned'"
            " AND scheduled_date = ?", (tomorrow,)))
        return []

    monkeypatch.setattr(nightly, "push_strength_workouts", recorded_push)

    nightly.run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today,
                        client=_no_change_coach(), limits_exempt=True)

    assert sent == [{"session_type": "upper_core", "title": "Upper body & core strength",
                     "steps_json": '{"upper": true}'}]


def test_a_morning_check_in_doesnt_stop_that_nights_poor_recovery_easing(backend_db, monkeypatch, capsys):
    # Check-ins never see recovery: a check-in this morning mustn't stop the night easing intervals in 2 days.
    database = backend_db[0]
    nights, ahead, _ = RECOVERY_NIGHTS["hrv_low_3_nights_with_intervals_in_2_days"]
    today, hard_day, user_id, plan_id = _poor_recovery_night(database, monkeypatch, nights, ahead)
    _save_morning_check_in(database, user_id, plan_id, today)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    assert "run_nightly: eased 1 run(s) to easy runs" in capsys.readouterr().out.splitlines()
    assert [row["kind"] for row in database.execute(
        "SELECT kind FROM adjustments WHERE user_id = ? AND source = 'nightly'", (user_id,))] == ["fatigue"]


def test_a_failed_daily_read_judges_recovery_from_the_days_saved_on_earlier_nights(backend_db, monkeypatch, capsys):
    # Tonight's COROS read fails, but the last nights saved low HRV: intervals tomorrow are still eased (from the
    # saved days), and the read's text (the account email) never shows.
    database = backend_db[0]
    today = _weekday_today()
    tomorrow = (today + timedelta(days=1)).isoformat()
    user_id, _ = seed_user_with_plan(database, dict(
        day=tomorrow, workout_id="hard", title="Intervals", session_type="intervals", planned_duration_seconds=1800,
        steps_json=json.dumps(easy_run_steps(30))))
    _save_poor_hrv_nights(database, user_id, today)
    FakeCorosCalendar().install(monkeypatch)
    _fail_the_daily_read(monkeypatch)
    from backend.nightly import run_nightly

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    out = capsys.readouterr().out
    assert "daily signals: not available (ConnectionError)" in out.splitlines()
    assert CREDS["COROS_EMAIL"] not in out
    assert [row["kind"] for row in database.execute("SELECT kind FROM adjustments WHERE user_id = ?", (user_id,))] == [
        "fatigue"]
    assert _live_session_type(database, tomorrow) == "easy_run"


def _period_night(database, monkeypatch, days_since_start, ahead):
    """A quiet weekday night with her last period start `days_since_start` days back (None: none logged), one 30-min
    plan run `ahead` (days ahead, session type) and a coach that must not be asked.
    Returns (user_id, today, the run's day, the start day or None, the coach)."""
    from backend.menstrual_cycle import add_period_start

    today = _weekday_today()
    monday = today - timedelta(days=today.weekday())
    days_ahead, session_type = ahead
    hard_day = today + timedelta(days=days_ahead)
    user_id, _ = seed_user_with_plan(database, dict(
        day=hard_day.isoformat(), workout_id="hard", title="Hard run", session_type=session_type,
        planned_duration_seconds=1800, steps_json=json.dumps(easy_run_steps(30))), start_date=monday.isoformat())
    start = None if days_since_start is None else today - timedelta(days=days_since_start)
    if start is not None:
        add_period_start(database, user_id, start, datetime.now(MELBOURNE))
    FakeCorosCalendar().install(monkeypatch)
    return user_id, today, hard_day, start, _no_change_coach()


PERIOD_NIGHTS = {
    # (days since her last logged start, or None for none logged; the plan's run: days ahead and session type;
    #  whether it's eased)
    "period_expected_in_3_days_with_intervals_tomorrow": (25, (1, "intervals"), True),
    "period_day_1_with_a_benchmark_in_3_days": (0, (3, "benchmark"), True),
    "period_expected_in_8_days_with_intervals_tomorrow": (20, (1, "intervals"), False),
    "period_expected_in_3_days_with_only_a_long_run_ahead": (25, (1, "long_easy_run"), False),
    "no_period_logged_with_intervals_tomorrow": (None, (1, "intervals"), False),
}


@pytest.mark.parametrize("days_since_start, ahead, eased", PERIOD_NIGHTS.values(), ids=PERIOD_NIGHTS)
def test_late_luteal_or_period_days_1_2_ease_a_hard_session_in_the_next_3_days_and_print_no_cycle_data(
    backend_db, monkeypatch, capsys, days_since_start, ahead, eased
):
    # Around her period (expected in 3 days or fewer, or its first 2 days) a hard session in the next 3 days is
    # eased to an easy run in plain code, saved as kind `period`, with no coach. Outside that window, with only a long
    # run ahead, or with nothing logged, nothing changes. Nothing about her cycle (phase, the word period, the start
    # date) is ever printed.
    from backend.nightly import run_nightly

    database = backend_db[0]
    user_id, today, hard_day, start, coach = _period_night(database, monkeypatch, days_since_start, ahead)

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=coach,
                         limits_exempt=True)

    assert (result.needs_planner, coach.calls) == (False, [])
    kinds = [row["kind"] for row in database.execute("SELECT kind FROM adjustments WHERE user_id = ?", (user_id,))]
    assert kinds == (["period"] if eased else [])
    assert _live_session_type(database, hard_day.isoformat()) == ("easy_run" if eased else ahead[1])
    out = capsys.readouterr().out.lower()
    for logged in ("period", "luteal", "follicular", "cycle"):
        assert logged not in out, logged
    if start is not None:
        assert start.isoformat() not in out


def test_a_practice_run_in_the_easing_window_previews_the_ease_saves_nothing_and_prints_no_cycle_data(
    backend_db, monkeypatch, capsys
):
    # A practice run on a period night with intervals tomorrow says it would ease them, asks no one, writes no
    # adjustment and prints nothing about her cycle.
    from backend.nightly import run_nightly

    database = backend_db[0]
    user_id, today, _, start, coach = _period_night(database, monkeypatch, 25, (1, "intervals"))

    result = run_nightly(database, CREDS, user_id, today, client=coach, practice=True, limits_exempt=True)

    assert (result.needs_planner, coach.calls) == (False, [])
    assert database.execute("SELECT kind FROM adjustments WHERE user_id = ?", (user_id,)) == []
    out = capsys.readouterr().out.lower()
    assert "run_nightly: would ease 1 run(s) to easy runs" in out
    for logged in ("period", "luteal", "follicular", "cycle", start.isoformat()):
        assert logged not in out, logged


_INTERVALS_TOMORROW = dict(INTERVALS_30, workout_id="intervals")
_LONG_RUN_IN_3_DAYS = dict(timed_run("Long run", "long_easy_run", 45), workout_id="long")
EASED_NIGHTS = {
    # (today's plan run, poor recovery, days since her last period start (None: none logged),
    #  the runs eased to easy runs, the adjustment's kind (None: nothing saved))
    "poor_recovery_eases_intervals_and_the_long_run_and_lets_todays_missed_intervals_go": (
        dict(INTERVALS_30, **_MISSED), True, None, {"intervals", "long"}, "fatigue"),
    "the_cycle_window_eases_intervals_but_never_the_long_run": (
        dict(INTERVALS_30, **_MISSED), False, 25, {"intervals"}, "period"),
    "a_not_up_to_it_skip_eases_the_hard_session_but_not_the_long_run": (
        dict(INTERVALS_30, status="skipped", skip_reason="not-up-to-it"), False, None, {"intervals"}, "fatigue"),
    "an_injury_skip_eases_the_hard_session_but_not_the_long_run": (
        dict(INTERVALS_30, status="skipped", skip_reason="injury"), False, None, {"intervals"}, "fatigue"),
    "a_too_busy_skip_of_an_easy_run_eases_nothing": (
        dict(EASY_30, status="skipped", skip_reason="too-busy"), False, None, set(), None),
    # [A4] the cycle isn't the only reason, so the change isn't filed as `period`
    "the_cycle_window_and_a_not_up_to_it_skip_save_as_fatigue": (
        dict(INTERVALS_30, status="skipped", skip_reason="not-up-to-it"), False, 25, {"intervals"}, "fatigue"),
    # [A5] only a skip of a plan run eases: her own added run skipped as injured doesn't
    "her_own_added_run_skipped_as_injured_eases_nothing": (
        dict(EASY_30, plan_id=None, status="skipped", skip_reason="injury"), False, None, set(), None),
}


@pytest.mark.parametrize("today_run, poor_recovery, days_since_period, eased, kind",
                         EASED_NIGHTS.values(), ids=EASED_NIGHTS)
def test_recovery_cycle_and_not_up_to_it_nights_ease_the_next_3_days_in_plain_code_without_the_coach(
    backend_db, monkeypatch, capsys, today_run, poor_recovery, days_since_period, eased, kind
):
    # Poor recovery, her cycle's easing window, or today's run skipped as "not up to it" or "injury" turn the next
    # 3 days' hard sessions (on recovery nights, long runs too) into easy runs on the same day, never longer than
    # planned nor than the week's longest easy run. Today's missed or skipped run is let go, not shifted into
    # the eased days. It's all one nightly change with no AI, saved before the watch sync, and the coach is never
    # asked. Nothing about her health is printed or written into the eased runs.
    from backend.menstrual_cycle import add_period_start
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    runs = [dict(today_run, day=melbourne_day(0), workout_id="today"),
            dict(_INTERVALS_TOMORROW, day=melbourne_day(1)),
            dict(_LONG_RUN_IN_3_DAYS, day=melbourne_day(3)),
            dict(EASY_30, day=melbourne_day(5), workout_id="easy")]  # the week's longest easy run
    # The plan started a week ago, so today begins a plan week: today + 1 … today + 6 are this week.
    user_id, plan_id = seed_user_with_plan(database, *runs, start_date=melbourne_day(-7))
    if days_since_period is not None:
        add_period_start(database, user_id, today - timedelta(days=days_since_period), datetime.now(MELBOURNE))
    coros = FakeCorosCalendar()
    if poor_recovery:
        coros.daily_records = _week_of_daily_records(today, _POOR_HRV_WEEK)
    coros.install(monkeypatch)
    client = _no_change_coach()

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                         limits_exempt=True)

    assert (result.needs_planner, client.calls) == (False, []), backend_name
    adjustments = database.execute(
        "SELECT id, plan_id, source, kind, reason, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    live = {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, title, session_type, steps_json, planned_duration_seconds, why_today, adjustment_id"
        " FROM workouts WHERE user_id = ? AND status = 'planned'", (user_id,))}
    # Today's run is never moved: it keeps its own row, missed or skipped.
    [original] = database.execute("SELECT status FROM workouts WHERE id = 'today'")
    assert original["status"] == ("missed" if today_run["status"] == "planned" else "skipped")
    assert melbourne_day(0) not in live
    if kind is None:
        assert adjustments == []
        assert live[melbourne_day(1)]["session_type"] == "intervals"
        return
    [adjustment] = adjustments
    assert (adjustment["plan_id"], adjustment["source"], adjustment["kind"], adjustment["used_ai"]) == (
        plan_id, "nightly", kind, 0)
    eased_days = {"intervals": melbourne_day(1), "long": melbourne_day(3)}
    for workout_id, day in eased_days.items():
        row = live[day]
        if workout_id not in eased:
            assert (row["session_type"], row["adjustment_id"]) == ("long_easy_run", None)
            continue
        assert (row["session_type"], row["title"], row["adjustment_id"]) == ("easy_run", "Easy run", adjustment["id"])
        assert 0 < row["planned_duration_seconds"] <= 30 * 60  # no longer than planned, nor than the week's 30-min easy run
        steps = json.loads(row["steps_json"])
        assert [step["name"] for step in steps] == ["Easy run"]
        # Her heart-rate values aren't saved, so the eased steps carry no heart-rate target.
        assert not any(key.startswith("intensity") for step in steps for key in step)
        for word in ("period", "cycle", "luteal", "recovery", "hrv", "injury", "not-up-to-it"):
            assert word not in (row["why_today"] or "").lower() + (adjustment["reason"] or "").lower(), word
    [replaced] = database.execute("SELECT status FROM workouts WHERE id = 'intervals'")
    assert replaced["status"] == "replaced"
    assert live[melbourne_day(5)]["adjustment_id"] is None  # outside the 3 days: untouched
    # Saved before the sync: tomorrow's watch entry is already the easy run.
    assert (melbourne_happen_day(1), "Cadence · Easy run · 30 min") in [
        (entry["happenDay"], entry["name"]) for entry in coros.entries]
    out = capsys.readouterr().out.lower()
    for word in ("period", "cycle", "luteal", "injury", "not-up-to-it", "21.3", "30.4"):
        assert word not in out, word


def test_on_a_sunday_plain_code_eases_first_then_the_coach_reviews_the_eased_week_and_its_change_still_saves(
    backend_db, monkeypatch
):
    # A not-up-to-it skip of today's intervals on the Sunday review: tomorrow's intervals are eased in plain code
    # before the coach is asked; the coach sees the easy run and the eased days, and its own change (dropping the
    # day-5 run) is saved too: tonight's plain-code change doesn't count as the coach already having acted.
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _with_the_sunday_review(monkeypatch)
    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=melbourne_day(0), workout_id="today", status="skipped",
                       skip_reason="not-up-to-it"),
        dict(_INTERVALS_TOMORROW, day=melbourne_day(1)), dict(EASY_30, day=melbourne_day(5), workout_id="easy"),
        start_date=melbourne_day(-7))
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(text=json.dumps(sample_adjustment(
        change("remove", "easy", melbourne_day(5), melbourne_day(5), kind="skip"))))

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                         limits_exempt=True)

    assert (result.needs_planner, len(client.calls)) == (True, 1), backend_name
    data = json.loads(tagged_block(client.calls[0]["messages"][0]["content"], "nightly_data"))
    assert [(item["date"], item["session_type"]) for item in data["upcoming"]] == [
        (melbourne_day(1), "easy_run"), (melbourne_day(5), "easy_run")]
    assert data["eased_until"] == melbourne_day(3)
    assert [(row["used_ai"], row["kind"]) for row in database.execute(
        "SELECT used_ai, kind FROM adjustments WHERE user_id = ? AND source = 'nightly' ORDER BY used_ai",
        (user_id,))] == [(0, "fatigue"), (1, "skip")]
    assert planned_dates(database, plan_id) == [melbourne_day(1)]


# B1: the night her plan's last run (resumed past its target date) is saved done, nothing is left planned, so the plan
# is marked finished: Today shows no plan and a new goal can be built. A practice run only says it would.
def test_the_night_after_the_last_run_of_a_plan_past_its_target_marks_it_finished(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    today = _weekday_today()
    base = (today - datetime.now(MELBOURNE).date()).days
    user_id, plan_id = seed_user_with_plan(
        database, dict(day=today.isoformat(), steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800,
                       coros_name="Cadence · Easy run · 30 min"),
        target_date=(today - timedelta(days=1)).isoformat())
    coros = FakeCorosCalendar()
    run = coros.add_activity(base, minutes=30, hour=7)
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=run)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    def plan_status():
        return database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,))[0]["status"]

    run_nightly(database, CREDS, user_id, today, practice=True, limits_exempt=True)
    assert plan_status() == "active", backend_name  # practice: today's run isn't saved, so it's still planned
    capsys.readouterr()

    run_nightly(database, CREDS, user_id, today, client=_no_change_coach(), limits_exempt=True)

    assert plan_status() == "finished"
    assert "run_nightly: marked the plan finished (past its target date)" in capsys.readouterr().out.splitlines()


def test_a_rerun_the_same_night_never_lets_the_coach_move_a_missed_run_plain_code_already_moved(
    backend_db, monkeypatch
):
    # [A1] 22:00: today's 45-min easy run was missed on a quiet weeknight,
    # so plain code moved it to tomorrow. A manual rerun later that night sees a run she did outside the plan (synced
    # late), so the night is now flagged. The coach must not get to move today's missed run again: it would be made up
    # twice.
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database, dict(EASY_45, day=melbourne_day(0), workout_id="today", coros_name="Cadence · Easy run · 45 min"),
        dict(EASY_45, day=melbourne_day(3), workout_id="long"), start_date=melbourne_day(-7))
    coros = FakeCorosCalendar()
    coros.add_existing(0, "Cadence · Easy run · 45 min", 2700)
    coros.install(monkeypatch)
    creds = dict(CREDS, CLAUDE_API_KEY="sk-test-not-real")
    run_nightly(database, creds, user_id, today, client=_no_change_coach(), limits_exempt=True)
    assert planned_dates(database, plan_id) == [melbourne_day(1), melbourne_day(3)], backend_name

    coros.add_activity(0, sport_type=100, minutes=20, distance_km=3.1, hour=21)  # synced after 22:00
    client = FakeClient(text=json.dumps(sample_adjustment(
        change("move", workout_id="today", from_date=melbourne_day(0), date=melbourne_day(5)))))
    run_nightly(database, creds, user_id, today, client=client, limits_exempt=True)

    assert planned_dates(database, plan_id) == [melbourne_day(1), melbourne_day(3)]


def test_a_rerun_after_an_eased_night_eases_and_saves_nothing_again(backend_db, monkeypatch, capsys):
    # [A2] Poor recovery eased tomorrow's intervals and the long run in 3 days at 22:00; a rerun the same night
    # changes no row and saves no second adjustment (and the coach is still never asked).
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database, dict(_INTERVALS_TOMORROW, day=melbourne_day(1)), dict(_LONG_RUN_IN_3_DAYS, day=melbourne_day(3)),
        dict(EASY_30, day=melbourne_day(5), workout_id="easy"), start_date=melbourne_day(-7))
    coros = FakeCorosCalendar()
    coros.daily_records = _week_of_daily_records(today, _POOR_HRV_WEEK)
    coros.install(monkeypatch)
    client = _no_change_coach()
    run_nightly(database, CREDS, user_id, today, client=client, limits_exempt=True)
    assert "run_nightly: eased 2 run(s) to easy runs" in capsys.readouterr().out.splitlines(), backend_name
    rows = _all_rows(database)

    run_nightly(database, CREDS, user_id, today, client=client, limits_exempt=True)

    assert client.calls == []
    assert _all_rows(database) == rows
    assert len(database.execute("SELECT id FROM adjustments WHERE user_id = ?", (user_id,))) == 1


@pytest.mark.parametrize("last_day_off, eased", [(0, True), (1, False)], ids=["resumed tonight", "still paused"])
def test_a_resume_night_eases_the_resumed_plan_and_a_paused_night_eases_nothing(
    backend_db, monkeypatch, last_day_off, eased
):
    # [A3] With poor recovery, the night a short pause ends eases the resumed plan's intervals in the next 3 days in
    # plain code (no long break: she ran just before the pause, so the coach isn't asked). A night still paused
    # changes nothing.
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    user_id, plan_id = seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(-3), workout_id="before", status="completed"),
        dict(_INTERVALS_TOMORROW, day=melbourne_day(1)), start_date=melbourne_day(-14))
    database.execute("UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ?",
                     (melbourne_day(-1), melbourne_day(last_day_off), plan_id))
    coros = FakeCorosCalendar()
    coros.daily_records = _week_of_daily_records(today, _POOR_HRV_WEEK)
    coros.install(monkeypatch)
    client = _no_change_coach()

    run_nightly(database, CREDS, user_id, today, client=client, limits_exempt=True)

    assert client.calls == [], backend_name
    [live] = database.execute("SELECT scheduled_date, session_type FROM workouts WHERE plan_id = ?"
                              " AND status = 'planned'", (plan_id,))
    assert live["scheduled_date"] <= melbourne_day(3)  # inside the 3 eased days after the resume
    assert live["session_type"] == ("easy_run" if eased else "intervals")
    assert [row["kind"] for row in database.execute(
        "SELECT kind FROM adjustments WHERE plan_id = ? AND source = 'nightly'", (plan_id,))] == (
        ["fatigue"] if eased else [])


OFF_PLAN_NIGHTS = {
    "an_unplanned_run_inside_the_missed_runs_minutes_changes_nothing": (30, 20, 0, False),  # 30 + 60 + 20 = 110
    "an_unplanned_run_taking_the_week_over_its_level_holds_the_rest": (30, 40, 0, True),  # 30 + 60 + 40 = 130
    # [A3] Yesterday's 40-min walk from the watch is never running time: still 110, nothing held.
    "a_watch_walk_earlier_in_the_week_isnt_running": (30, 20, 40, False),
}


@pytest.mark.parametrize("done_min, unplanned_min, earlier_walk_min, held", OFF_PLAN_NIGHTS.values(), ids=OFF_PLAN_NIGHTS)
def test_a_partly_done_or_unplanned_run_never_asks_the_coach_and_a_week_over_its_level_holds_the_rest_of_it(
    backend_db, monkeypatch, done_min, unplanned_min, earlier_walk_min, held
):
    # Only Sundays ask the coach at night. A run done partly changes nothing; an unplanned run changes nothing unless
    # the plan week's running goes over its planned level: then the plan's still-planned runs from tomorrow are held
    # so the week lands back on its level, as one nightly no-AI change saved before the watch sync.
    from backend.nightly import run_nightly

    database, backend_name, _, _ = backend_db
    _without_the_sunday_review(monkeypatch)
    today = melbourne_today()
    # The plan started 9 days ago, so this plan week runs from 2 days ago to 4 days ahead.
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(EASY_30, day=melbourne_day(-2), workout_id="missed", status="missed"),
        dict(EASY_30, day=melbourne_day(0), workout_id="today", coros_name="Cadence · Easy run · 30 min"),
        dict(EASY_30, day=melbourne_day(2), workout_id="later"),
        dict(EASY_30, day=melbourne_day(4), workout_id="last"),
        start_date=melbourne_day(-9))
    if earlier_walk_min:
        database.execute(*watch_walk_row(user_id, day=melbourne_day(-1), actual_duration_seconds=earlier_walk_min * 60))
    coros = FakeCorosCalendar()
    done = coros.add_activity(0, minutes=done_min, hour=7)
    coros.add_existing(0, "Cadence · Easy run · 30 min", 1800, activity_id=done)
    if unplanned_min:
        coros.add_activity(0, sport_type=100, minutes=unplanned_min, hour=17)
    coros.install(monkeypatch)
    client = _no_change_coach()

    result = run_nightly(database, dict(CREDS, CLAUDE_API_KEY="sk-test-not-real"), user_id, today, client=client,
                         limits_exempt=True)

    assert (result.needs_planner, client.calls) == (False, []), backend_name
    adjustments = database.execute(
        "SELECT id, source, kind, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    live = {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, steps_json, adjustment_id FROM workouts"
        " WHERE plan_id = ? AND status = 'planned'", (plan_id,))}
    assert sorted(live) == [melbourne_day(2), melbourne_day(4)]  # nothing removed, added or moved
    if not held:
        assert adjustments == []
        assert all(row["adjustment_id"] is None for row in live.values())
        return
    [adjustment] = adjustments
    assert (adjustment["source"], adjustment["kind"], adjustment["used_ai"]) == ("nightly", "fatigue", 0)
    assert {row["adjustment_id"] for row in live.values()} == {adjustment["id"]}
    from backend.planned_workouts import whole_minutes

    # 30 done today + 40 unplanned leaves 50 of the week's 120 for the two runs still to come.
    assert sum(whole_minutes(row).running for row in live.values()) == 50
    assert all(whole_minutes(row).running > 0 for row in live.values())


@pytest.fixture
def results_check(backend_db, monkeypatch):
    """`nightly.main --results-only` at an hour of Melbourne's today; (database, coros, check(hour), user_id, plan_id).
    Her 30-min easy run is planned today and on the watch."""
    from tests.support.frozen_clock import frozen_datetime

    database = backend_db[0]
    coros, user_id, plan_id = seed_easy_run_on_watch(database, monkeypatch, 0, "today")
    nightly = _install_cli(monkeypatch, database)

    def check(hour):
        at = datetime.combine(melbourne_today(), time(hour, 5), tzinfo=MELBOURNE)
        monkeypatch.setattr(nightly, "datetime", frozen_datetime(at))
        assert nightly.main(["--user-id", user_id, "--results-only"]) is None

    return database, coros, check, user_id, plan_id


def test_the_results_check_only_marks_a_finished_run_done_and_leaves_the_rest_of_the_day_to_the_night(
    results_check, monkeypatch, capsys
):
    from backend import nightly

    database, coros, check, user_id, _ = results_check
    names = [entry["name"] for entry in coros.entries]

    check(9)  # not run yet: never missed, nothing moved
    assert day_statuses(database) == {"today": "planned", "later": "planned"}

    linked = coros.add_activity(0, sport_type=101, minutes=30, distance_km=4.0, hour=7)
    coros.entries[0]["activity_id"] = linked
    coros.activity_details[str(linked)] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 3}}  # rated on the watch
    coros.add_activity(0, minutes=20, distance_km=3.0, hour=8)  # outside her plan: waits for 22:00
    # [A3] An earlier done run still unrated waits for 22:00 too: the hourly check rates only the runs it just marked.
    earlier = coros.add_activity(-1, minutes=25, distance_km=4.0, hour=7)
    coros.activity_details[str(earlier)] = {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": 4}}
    database.execute(*workout_row(user_id, None, day=melbourne_day(-1), status="completed", workout_id="earlier",
                                  coros_activity_id=str(earlier), title="Run"))
    check(18)
    assert database.execute("SELECT effort_rating FROM workouts WHERE id = 'earlier'") == [{"effort_rating": None}]
    assert day_statuses(database) == {"today": "completed", "later": "planned", "earlier": "completed"}
    [row] = database.execute("SELECT coros_activity_id, actual_duration_seconds, effort_rating FROM workouts"
                             " WHERE id = 'today'")
    assert row == {"coros_activity_id": str(linked), "actual_duration_seconds": 1800, "effort_rating": "moderate"}
    assert database.execute("SELECT id FROM adjustments") == []
    assert [entry["name"] for entry in coros.entries] == names
    assert "results check: saved 1 done today" in capsys.readouterr().out

    with monkeypatch.context() as patch:  # all done: COROS isn't contacted
        patch.setattr(nightly, "CorosSession", lambda creds: pytest.fail("nothing to look for"))
        check(19)
    assert "results check: nothing to look for" in capsys.readouterr().out

    result = nightly.run_nightly(database, SECRET_WITH_OLD_LOGINS, user_id, melbourne_today(), limits_exempt=True)
    assert [o.status for o in result.comparison.outcomes] == ["full"]  # the night agrees, and saves the other run once
    assert list(day_statuses(database).values()).count("completed") == 3  # today's, the unplanned one, earlier
    # The night looks back: the earlier run gets its watch rating now.
    assert database.execute("SELECT effort_rating FROM workouts WHERE id = 'earlier'") == [{"effort_rating": "hard"}]


def test_the_results_check_fixes_last_nights_late_run_by_morning_and_drops_its_moved_copy(results_check):
    database, coros, check, user_id, plan_id = results_check
    database.execute("UPDATE workouts SET scheduled_date = ?, status = 'missed' WHERE id = 'today'", (melbourne_day(-1),))
    database.execute(*adjustment_row("moved", user_id, plan_id, source="nightly", kind="missed"))
    database.execute("UPDATE workouts SET scheduled_date = ?, adjustment_id = 'moved' WHERE id = 'later'",
                     (melbourne_day(0),))
    coros.entries.clear()
    coros.add_existing(-1, EASY_RUN_NAME, 1800, activity_id=coros.add_activity(-1, minutes=30, hour=18))

    check(6)

    assert day_statuses(database) == {"today": "completed", "later": "replaced"}


def test_the_results_check_does_nothing_from_22_00_when_a_missed_runs_copy_may_be_on_tomorrow(
    results_check, monkeypatch, capsys
):
    from backend import nightly

    database, coros, check, *_ = results_check
    coros.entries[0]["activity_id"] = coros.add_activity(0, minutes=30)
    monkeypatch.setattr(nightly, "CorosSession", lambda creds: pytest.fail("the night's job now"))

    check(22)

    assert day_statuses(database)["today"] == "planned"
    assert "results check: skipped" in capsys.readouterr().out
