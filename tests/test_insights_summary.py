"""The Insights screen's reply (`backend/insights_summary.py`), read-only from saved runs.

Seam: `build_insights(database, user_id, today)`. Only the database is a real boundary here
(`backend_db`: local SQLite and fake Turso).
"""

from datetime import date, datetime, timezone

import pytest

from backend.insights_summary import build_insights
from backend.recovery_signals import save_daily_signals
from tests.support.core_rows import new_id, seed_user_with_plan, set_heart_rate, strength_workout_row, user_row
from tests.support.core_rows import plan_row, watch_walk_row, workout_row
from tests.support.strength_sets import save_session, save_sets

TODAY = date(2026, 12, 3)  # a Thursday: this week is Mon 30 Nov to Sun 6 Dec


def test_consistency_counts_this_weeks_plan_runs_and_the_run_streak_and_volume_sums_every_done_run_per_week(
    backend_db,
):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database,
        # Two weeks ago (16–22 Nov): 5.0 km. The missed run ends the streak.
        dict(day="2026-11-17", status="completed", actual_distance_km=3.0),
        dict(day="2026-11-19", status="missed"),
        dict(day="2026-11-21", status="completed", actual_distance_km=2.0),
        # Last week (23–29 Nov): 10.0 km, a one-off included. Skipped runs don't break the streak.
        dict(day="2026-11-24", status="completed", actual_distance_km=4.0),
        dict(day="2026-11-26", status="skipped"),
        dict(plan_id=None, day="2026-11-28", status="completed", title="Added run", actual_distance_km=2.0),
        dict(day="2026-11-29", status="completed", actual_distance_km=4.0),  # Sunday: still last week
        # This week: 7.0 km. Plan runs: 2 done of 4 (the skipped one is a rest day, the one-off is outside).
        dict(day="2026-11-30", status="completed", actual_distance_km=3.0),  # Monday: this week
        dict(day="2026-12-01", status="skipped"),
        dict(plan_id=None, day="2026-12-01", status="completed", title="Added run", actual_distance_km=1.5),
        dict(day="2026-12-02", status="completed", actual_distance_km=2.5),
        dict(day="2026-12-03"),  # today, still planned: passed over by the streak
        dict(day="2026-12-05"),
    )
    stranger = new_id()
    database.batch([
        user_row(stranger),
        workout_row(stranger, None, day="2026-12-02", status="completed", actual_distance_km=9.0),
    ])

    insights = build_insights(database, user_id, TODAY)

    consistency = insights["consistency"]
    assert consistency["dataReady"] is True, backend_name
    assert (consistency["done"], consistency["total"]) == (2, 4)
    assert consistency["streak"] == 5  # 2 Dec, 30 Nov, 29 Nov, 24 Nov, 21 Nov; the 19 Nov miss stops it
    assert consistency["doneInPlan"] == 6  # every plan run done so far (17 Nov too), one-offs left out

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
        workout_row(newcomer, None, day="2026-12-01", status="completed", title="Added run", actual_distance_km=2.0),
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
        database, *[dict(day=day, status="completed", actual_distance_km=km) for day, km in runs])

    volume = build_insights(database, user_id, TODAY)["weeklyVolume"]

    assert volume == {"dataReady": True, **expected}


@pytest.mark.parametrize("plan_status, rows, expected", [
    # [A1] A past run still planned (never saved) is passed over like a skip, not a break.
    ("active", [dict(day="2026-11-24", status="completed"), dict(day="2026-11-26"),
                dict(day="2026-12-01", status="completed")], {"done": 1, "total": 1, "streak": 2, "doneInPlan": 2}),
    # [A2] A replaced row (a plan change) is neither counted in the week nor breaks the streak.
    ("active", [dict(day="2026-11-30", status="completed"), dict(day="2026-12-01", status="replaced"),
                dict(day="2026-12-02", status="completed")], {"done": 2, "total": 2, "streak": 2, "doneInPlan": 2}),
    # [A3] A missed run as the newest past row: streak 0, still counted in the week's total.
    ("active", [dict(day="2026-11-30", status="completed"), dict(day="2026-12-02", status="missed")],
     {"done": 1, "total": 2, "streak": 0, "doneInPlan": 1}),
])
def test_consistency_passes_over_unsaved_and_replaced_runs_and_shows_a_paused_plan(
    backend_db, plan_status, rows, expected,
):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database, *rows, status=plan_status)

    assert build_insights(database, user_id, TODAY)["consistency"] == {"dataReady": True, **expected}


def test_consistency_stays_locked_after_the_plan_is_finished(backend_db):
    # [A5] Only an active or paused plan counts: a finished plan's runs show no consistency.
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database, dict(day="2026-11-30", status="completed"), status="finished")

    assert build_insights(database, user_id, TODAY)["consistency"] == {"dataReady": False}


@pytest.mark.parametrize("today, runs, weeks", [
    # [A6] On Sunday the week is still the Monday before: Sunday's and Monday's runs are this week.
    (date(2026, 12, 6), [("2026-11-29", 1.0), ("2026-11-30", 2.0), ("2026-12-06", 3.0)], [0.0, 1.0, 5.0]),
    # [A8] A done run saved without a distance adds nothing instead of failing the screen.
    (TODAY, [("2026-11-24", 4.0), ("2026-12-01", None), ("2026-12-02", 2.0)], [0.0, 4.0, 2.0]),
])
def test_weekly_volume_puts_runs_in_monday_to_sunday_weeks_and_skips_missing_distances(
    backend_db, today, runs, weeks,
):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(
        database, *[dict(day=day, status="completed", actual_distance_km=km) for day, km in runs])

    volume = build_insights(database, user_id, today)["weeklyVolume"]

    assert volume["dataReady"] is True
    assert volume["weeks"] == pytest.approx(weeks)


def test_weekly_volume_leaves_out_runs_that_were_not_done(backend_db):
    # [A9] Missed, skipped and still-planned runs, and walks from the watch, neither unlock the card nor add distance.
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(
        database,
        dict(day="2026-11-24", status="missed", actual_distance_km=5.0),
        dict(day="2026-11-25", status="skipped", actual_distance_km=5.0),
        dict(day="2026-12-01", status="completed", actual_distance_km=2.0),
        dict(day="2026-12-02", status="missed", actual_distance_km=5.0),
    )
    database.batch([watch_walk_row(user_id, day="2026-11-23", actual_distance_km=5.0),
                    watch_walk_row(user_id, day="2026-12-02", actual_distance_km=4.0)])
    assert build_insights(database, user_id, TODAY)["weeklyVolume"] == {"dataReady": False}

    database.execute(*workout_row(user_id, None, day="2026-11-26", status="completed", title="Added run",
                                  actual_distance_km=3.0))
    volume = build_insights(database, user_id, TODAY)["weeklyVolume"]
    assert (volume["km"], volume["lastWeekKm"], volume["deltaPct"]) == (2.0, 3.0, -33)


def test_easy_effort_is_the_share_of_easy_intent_running_time_with_an_average_heart_rate_in_the_easy_band(backend_db):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(
        database,
        # This week. Easy: 1800 s at 135 bpm (the band's top) and a one-off's 1200 s at 130 bpm.
        dict(day="2026-11-30", status="completed", session_type="easy_run", actual_avg_hr=135, actual_duration_seconds=1800),
        dict(plan_id=None, day="2026-12-01", status="completed", title="Added run", actual_avg_hr=130,
             actual_duration_seconds=1200),
        # Not easy: 1000 s at 136 bpm.
        dict(day="2026-12-02", status="completed", session_type="easy_run", actual_avg_hr=136, actual_duration_seconds=1000),
        # Left out: hard sessions and the benchmark (meant to be hard), and a run with no heart rate.
        # (One live plan run a day, so the no-HR run is an added run sharing the benchmark's day.)
        dict(day="2026-12-01", status="completed", session_type="intervals", actual_avg_hr=150, actual_duration_seconds=2000),
        dict(day="2026-12-03", status="completed", session_type="benchmark", actual_avg_hr=160, actual_duration_seconds=300),
        dict(plan_id=None, day="2026-12-03", status="completed", title="Added run", actual_avg_hr=None,
             actual_duration_seconds=900),
        # Last week: not counted.
        dict(day="2026-11-26", status="completed", session_type="easy_run", actual_avg_hr=170, actual_duration_seconds=5000),
    )
    set_heart_rate(database, user_id)  # Jas's values: an easy band up to 135 bpm

    easy = build_insights(database, user_id, TODAY)["easyEffort"]

    assert easy["dataReady"] is True
    assert easy["pct"] == 75  # 3000 of 4000 s

    # Without her heart-rate values there's no easy band to judge by: locked. Another person's values set her own.
    database.execute("UPDATE users SET lthr_bpm = NULL, max_hr_bpm = NULL WHERE id = ?", (user_id,))
    assert build_insights(database, user_id, TODAY)["easyEffort"] == {"dataReady": False, "reason": "no_heart_rate"}
    set_heart_rate(database, user_id, {"lthr_bpm": 155, "max_hr_bpm": 175})  # easy band up to 136 bpm
    assert build_insights(database, user_id, TODAY)["easyEffort"]["pct"] == 100

    # Only a hard session this week and an easy run last week: nothing easy-intent this week to judge yet.
    hard_only, _ = seed_user_with_plan(
        database,
        dict(day="2026-12-01", status="completed", session_type="intervals", actual_avg_hr=150, actual_duration_seconds=2000),
        dict(day="2026-11-26", status="completed", session_type="easy_run", actual_avg_hr=130, actual_duration_seconds=1800),
    )
    set_heart_rate(database, hard_only)
    assert build_insights(database, hard_only, TODAY)["easyEffort"] == {"dataReady": False, "reason": "no_runs"}


def _night(day, sleep_hrv=31.6, rhr=57):
    return {"date": day, "sleep_hrv": sleep_hrv, "hrv_baseline": 30.4, "hrv_range": [24, 27, 33, 37], "rhr": rhr,
            "training_load": 42, "load_ratio": 1.0}


@pytest.mark.parametrize("nights, expected", [
    # Two nights of watch data: still locked.
    ([_night("2026-12-02"), _night("2026-12-03")], {"dataReady": False}),
    # Three nights: unlocked. Resting HR falls back to the latest night that has one; HRV is today's, rounded.
    ([_night("2026-12-01", rhr=55), _night("2026-12-02", rhr=58), _night("2026-12-03", sleep_hrv=32.4, rhr=None)],
     {"dataReady": True, "restHr": 58, "hrv": 32, "readiness": "good_to_go"}),
    # Two low-HRV nights (under 90% of the baseline): the coach's own rule says poor, so take it easy.
    ([_night("2026-12-01"), _night("2026-12-02", sleep_hrv=25.0), _night("2026-12-03", sleep_hrv=26.0)],
     {"dataReady": True, "restHr": 57, "hrv": 26, "readiness": "take_it_easy"}),
    # Three nights, but none today or yesterday: no readiness rather than a stale "good to go".
    ([_night("2026-11-27"), _night("2026-11-28"), _night("2026-11-29")],
     {"dataReady": True, "restHr": 57, "hrv": 32, "readiness": None}),
])
def test_recovery_unlocks_after_three_nights_and_reads_readiness_from_the_coachs_recovery_rule(
    backend_db, nights, expected,
):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database)
    save_daily_signals(database, user_id, nights, datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc))

    assert build_insights(database, user_id, TODAY)["recovery"] == expected


@pytest.mark.parametrize("runs, expected", [
    # Long runs and walk-run sessions are easy-intent; 90 bpm sits under the band.
    ([dict(session_type="long_easy_run", actual_avg_hr=140, actual_duration_seconds=3000),
      dict(session_type="walk_run", actual_avg_hr=90, actual_duration_seconds=1000)],
     {"dataReady": True, "pct": 25}),
    # A run with no duration says nothing about time kept easy.
    ([dict(session_type="easy_run", actual_avg_hr=170, actual_duration_seconds=None),
      dict(session_type="easy_run", actual_avg_hr=120, actual_duration_seconds=1200)],
     {"dataReady": True, "pct": 100}),
])
def test_easy_effort_counts_only_easy_intent_runs_with_a_heart_rate_and_a_duration(backend_db, runs, expected):
    database = backend_db[0]
    days = ["2026-11-30", "2026-12-01", "2026-12-02"]
    user_id, _ = seed_user_with_plan(
        database, *[dict(run, day=day, status="completed") for run, day in zip(runs, days)])
    set_heart_rate(database, user_id)

    assert build_insights(database, user_id, TODAY)["easyEffort"] == expected


@pytest.mark.parametrize("nights, expected", [
    # A night 7 days back is outside the window: two nights inside it, still locked.
    ([_night("2026-11-26"), _night("2026-12-02"), _night("2026-12-03")], {"dataReady": False}),
    # The window's first day (6 days back) counts.
    ([_night("2026-11-27"), _night("2026-12-02"), _night("2026-12-03")],
     {"dataReady": True, "restHr": 57, "hrv": 32, "readiness": "good_to_go"}),
    # A day with only training load isn't a night of recovery data.
    ([_night("2026-12-01", sleep_hrv=None, rhr=None), _night("2026-12-02"), _night("2026-12-03")],
     {"dataReady": False}),
    # Data up to yesterday (none today yet) still gives a readiness.
    ([_night("2026-11-30"), _night("2026-12-01"), _night("2026-12-02")],
     {"dataReady": True, "restHr": 57, "hrv": 32, "readiness": "good_to_go"}),
    # Only HRV saved: resting HR shows as missing, not 0.
    ([_night("2026-12-01", rhr=None), _night("2026-12-02", rhr=None), _night("2026-12-03", rhr=None)],
     {"dataReady": True, "restHr": None, "hrv": 32, "readiness": "good_to_go"}),
])
def test_recovery_counts_nights_with_resting_hr_or_hrv_inside_the_last_seven_days(backend_db, nights, expected):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database)
    stranger = new_id()
    database.batch([user_row(stranger)])
    # Another user's nights never unlock hers.
    save_daily_signals(database, stranger, [_night("2026-12-01"), _night("2026-12-02"), _night("2026-12-03")],
                       datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc))
    save_daily_signals(database, user_id, nights, datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc))

    assert build_insights(database, user_id, TODAY)["recovery"] == expected


def test_benchmark_shows_her_latest_saved_result_and_the_one_before_it_and_stays_locked_without_one(backend_db):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(
        database,
        # Oldest result: only the newest two count.
        dict(day="2026-11-05", status="completed", session_type="benchmark", benchmark_distance_metres=700),
        dict(day="2026-11-19", status="completed", session_type="benchmark", benchmark_distance_metres=740),
        # A benchmark with no saved result (layout didn't match) is passed over.
        dict(day="2026-11-26", status="completed", session_type="benchmark"),
        dict(day="2026-12-03", status="completed", session_type="benchmark", benchmark_distance_metres=780),
    )
    stranger = new_id()
    database.batch([
        user_row(stranger),
        workout_row(stranger, None, day="2026-12-02", status="completed", session_type="benchmark",
                    benchmark_distance_metres=999),
        # A row dated after `today` never counts.
        workout_row(user_id, plan_id, day="2026-12-17", status="completed", session_type="benchmark",
                    benchmark_distance_metres=900),
    ])

    assert build_insights(database, user_id, TODAY)["benchmark"] == {
        "dataReady": True, "metres": 780, "previousMetres": 740}

    # Her first result only: no previous one to compare with.
    first, _ = seed_user_with_plan(
        database, dict(day="2026-12-01", status="completed", session_type="benchmark", benchmark_distance_metres=650))
    assert build_insights(database, first, TODAY)["benchmark"] == {
        "dataReady": True, "metres": 650, "previousMetres": None}

    # A done benchmark with nothing saved keeps the card locked.
    none_yet, _ = seed_user_with_plan(database, dict(day="2026-12-01", status="completed", session_type="benchmark"))
    assert build_insights(database, none_yet, TODAY)["benchmark"] == {"dataReady": False}


def test_strength_is_locked_before_her_first_saved_session_then_counts_sessions_needed_then_shows_kg_and_gains(
    backend_db, monkeypatch,
):
    database, backend_name, _, _ = backend_db
    # Speediance's unit is unconfirmed: every kg comes through the one factor, never a hard-coded kg.
    monkeypatch.setattr("backend.strength_results.SPEEDIANCE_WEIGHT_TO_KG", 0.5)
    user_id, plan_id = seed_user_with_plan(database)

    # No saved session yet (a planned strength day doesn't count): locked, with the reason.
    database.batch([strength_workout_row(user_id, plan_id, day="2026-12-05", strength_id=new_id())])
    assert build_insights(database, user_id, TODAY)["strength"] == {"dataReady": False, "reason": "no_sessions"}, (
        backend_name)

    def session(day, volume_raw, sets):
        save_session(database, user_id, plan_id, day, [
            (0, 0, 201, "Jumping Jack", 20, None, 0, 0),  # bodyweight, reps not counted: never unlocks a gain
            *sets,
        ], volume_raw)

    # Her first session: one of Seated Row. The card says how many more it needs, no gain yet.
    session("2026-10-27", 160, [(1, 0, 202, "Seated Row", 10, 10, 8, 80), (1, 1, 202, "Seated Row", 10, 10, 8, 80)])
    first = build_insights(database, user_id, TODAY)["strength"]
    assert first["dataReady"] is True
    assert (first["sessionsNeeded"], first["gains"]) == (2, [])

    session("2026-11-01", 100, [(1, 0, 202, "Seated Row", 10, 10, 10, 100)])  # a Sunday: still the week of 26 Oct
    session("2026-11-24", 216, [(1, 0, 202, "Seated Row", 10, 8, 12, 96), (1, 1, 202, "Seated Row", 10, 10, 12, 120)])
    # This week, a lighter row (her best since stays the gain) and a first Goblet Squat (1 session: no gain).
    session("2026-12-01", 296, [(1, 0, 202, "Seated Row", 12, 12, 8, 96),
                                (2, 0, 203, "Goblet Squat", 10, 10, 20, 200)])
    # Someone else's heavier rows never mix in.
    stranger = new_id()
    stranger_plan = new_id()
    database.batch([user_row(stranger), plan_row(stranger_plan, stranger),
                    strength_workout_row(stranger, stranger_plan, day="2026-11-25", strength_id="theirs",
                                         status="completed", strength_volume_raw=999)])
    save_sets(database, stranger, "theirs", "2026-11-25", [(0, 0, 202, "Seated Row", 10, 10, 60, 600)])

    strength = build_insights(database, user_id, TODAY)["strength"]

    assert strength["dataReady"] is True
    assert (strength["sessionsThisWeek"], strength["volumeKgThisWeek"]) == (1, 148)
    # Eight Mondays, oldest first: kg lifted and sessions in each Mon–Sun week.
    assert strength["weeks"] == [
        {"start": "2026-10-12", "volumeKg": 0, "sessions": 0},
        {"start": "2026-10-19", "volumeKg": 0, "sessions": 0},
        {"start": "2026-10-26", "volumeKg": 130, "sessions": 2},
        {"start": "2026-11-02", "volumeKg": 0, "sessions": 0},
        {"start": "2026-11-09", "volumeKg": 0, "sessions": 0},
        {"start": "2026-11-16", "volumeKg": 0, "sessions": 0},
        {"start": "2026-11-23", "volumeKg": 108, "sessions": 1},
        {"start": "2026-11-30", "volumeKg": 148, "sessions": 1},
    ]
    # Six calendar months to this one: the 1 Nov Sunday counts in November.
    assert strength["months"] == [
        {"month": "2026-07", "volumeKg": 0, "sessions": 0},
        {"month": "2026-08", "volumeKg": 0, "sessions": 0},
        {"month": "2026-09", "volumeKg": 0, "sessions": 0},
        {"month": "2026-10", "volumeKg": 80, "sessions": 1},
        {"month": "2026-11", "volumeKg": 158, "sessions": 2},
        {"month": "2026-12", "volumeKg": 148, "sessions": 1},
    ]
    # First session (4 kg × 10) against her best set since (6 kg × 10, first on 24 Nov: 4 weeks later).
    assert strength["gains"] == [{"exerciseId": 202, "title": "Seated Row", "from": {"weightKg": 4, "reps": 10},
                                  "to": {"weightKg": 6, "reps": 10}, "weeks": 4}]
    assert strength["sessionsNeeded"] == 0
