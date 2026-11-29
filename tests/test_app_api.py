"""The app's server addresses (`backend/app_api.py`), with no AWS involved.

Seam: `handle_request(database, method, path, claims, body, allowed_email)`. Only the
database is a real boundary here (`backend_db`: local SQLite and fake Turso).
"""

from datetime import datetime, timezone

from backend import app_api, db
from backend.app_api import Response, handle_request
from tests.support.core_rows import adjustment_row, new_id, plan_row, plan_week_row, user_row, workout_row
from tests.support.frozen_clock import frozen_datetime

JAS_EMAIL = "jas@example.test"


def _claims(sub, email=JAS_EMAIL, verified="true"):
    return {"sub": sub, "email": email, "email_verified": verified}


def _users(database):
    return database.execute("SELECT id, email FROM users ORDER BY id")


def test_only_the_allowed_verified_login_gets_its_profile_and_the_user_comes_from_the_login(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()

    refused = [
        # (what's wrong, claims, allowed_email, expected status, expected body)
        ("no sub", {"email": JAS_EMAIL, "email_verified": "true"}, JAS_EMAIL, 401, None),
        ("stranger", _claims(new_id(), email="stranger@example.test"), JAS_EMAIL, 403, {"error": "not allowed"}),
        ("unverified email", _claims(sub, verified="false"), JAS_EMAIL, 403, {"error": "not allowed"}),
        ("empty allow-list", _claims(sub), "", 403, {"error": "not allowed"}),
    ]
    for case, claims, allowed, status, body in refused:
        response = handle_request(database, "GET", "/me", claims, None, allowed)
        assert response.status == status, case
        if body is not None:
            assert response.body == body, case
    assert _users(database) == []

    assert handle_request(database, "GET", "/nowhere", _claims(sub), None, JAS_EMAIL).status == 404

    expected = {
        "id": sub,
        "email": JAS_EMAIL,
        "timezone": "Australia/Melbourne",
        "units": "km",
        "reminderTime": None,
        "shoeThresholdKm": None,
        "age": None,
        "weightKg": None,
        "heightCm": None,
        "sex": None,
    }
    # The allow-list match ignores case; a user_id sent by the app is ignored.
    first = handle_request(
        database, "GET", "/me", _claims(sub), {"user_id": "someone-else"}, "JAS@example.test"
    )
    assert (first.status, first.body) == (200, expected)
    second = handle_request(database, "GET", "/me", _claims(sub), None, JAS_EMAIL)
    assert (second.status, second.body) == (200, expected)
    assert _users(database) == [{"id": sub, "email": JAS_EMAIL}]

    # A new login with the same email (e.g. an old hand-made row) is refused and changes nothing.
    other_sub = new_id()
    conflict = handle_request(database, "GET", "/me", _claims(other_sub), None, JAS_EMAIL)
    assert (conflict.status, conflict.body) == (409, {"error": "profile conflict"})
    assert _users(database) == [{"id": sub, "email": JAS_EMAIL}]


def test_a_route_with_a_named_segment_gets_it_as_a_path_param(backend_db, monkeypatch):
    database = backend_db[0]
    seen = []

    def get_workout(database, request):
        seen.append((request.path_params, request.user_id))
        return Response(200, {"ok": True})

    monkeypatch.setitem(app_api.ROUTES, "GET /workouts/{id}", get_workout)
    sub = new_id()

    assert handle_request(database, "GET", "/workouts/w-42", _claims(sub), None, JAS_EMAIL).status == 200
    assert seen == [({"id": "w-42"}, sub)]
    for path in ("/workouts", "/workouts/w-42/skip", "/workouts/"):
        assert handle_request(database, "GET", path, _claims(sub), None, JAS_EMAIL).status == 404, path


def test_a_hand_made_row_whose_email_differs_only_in_case_gives_409_and_the_nightly_job_keeps_one_user(backend_db):
    # [A1] SQLite's UNIQUE is case-sensitive, so only the clash check stops a second user here.
    database = backend_db[0]
    db.apply_migrations(database)
    database.execute(
        "INSERT INTO users (id, email, created_at) VALUES ('jas', ?, '2026-11-19T10:00:00+00:00')",
        ("Jas@Example.Test",),
    )

    response = handle_request(database, "GET", "/me", _claims(new_id()), None, JAS_EMAIL)

    assert (response.status, response.body) == (409, {"error": "profile conflict"})
    assert db.only_user_id(database) == "jas"


def _jas_with_a_profile(database, monkeypatch, instant):
    """Freeze the server's clock at `instant` and create Jas's user row through GET /me; returns her sub."""
    db.apply_migrations(database)
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, JAS_EMAIL).status == 200
    return sub


def _today(database, sub):
    response = handle_request(database, "GET", "/today", _claims(sub), None, JAS_EMAIL)
    assert response.status == 200
    return response.body


def test_today_says_no_plan_when_there_is_no_user_row_or_no_active_or_paused_plan_and_writes_nothing(
    backend_db, monkeypatch
):
    database = backend_db[0]
    db.apply_migrations(database)
    instant = datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))

    # Before GET /me has made her row, Today doesn't create one.
    assert _today(database, new_id()) == {"state": "empty"}
    assert _users(database) == []

    sub = _jas_with_a_profile(database, monkeypatch, instant)
    assert _today(database, sub) == {"state": "empty"}

    old_plan = new_id()
    database.batch([plan_row(old_plan, sub, status="finished"), workout_row(sub, old_plan, day="2026-11-25")])
    assert _today(database, sub) == {"state": "empty"}
    assert _users(database) == [{"id": sub, "email": JAS_EMAIL}]


def test_today_shows_todays_run_with_its_why_today_the_week_strip_and_totals_on_her_local_date(
    backend_db, monkeypatch
):
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is already Wed 25 Nov in Melbourne (her default time zone).
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, adjustment_id = new_id(), new_id()
    easy_id, tempo_id, done_id = new_id(), new_id(), new_id()
    # The plan starts Mon 16 Nov and runs 8 weeks, so plan week 2 is Mon 23 – Sun 29 Nov.
    database.batch(
        [
            plan_row(plan_id, sub),
            adjustment_row(adjustment_id, sub, plan_id),
            workout_row(sub, plan_id, day="2026-11-23", workout_id=done_id, status="done", planned_duration_s=1800,
                        actual_duration_s=1800, actual_distance_km=2.5),
            workout_row(sub, plan_id, day="2026-11-24", status="missed", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-25", status="replaced", planned_duration_s=3600),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=easy_id, title="Easy run",
                        session_type="easy_run", planned_duration_s=2400,
                        why_today="Easy aerobic minutes to build your base."),
            # Moved here by an adjustment: no why_today of its own, so the adjustment's reason is shown.
            workout_row(sub, plan_id, day="2026-11-27", workout_id=tempo_id, title="Tempo run",
                        session_type="tempo", planned_duration_s=1500, adjustment_id=adjustment_id),
            workout_row(sub, plan_id, day="2026-11-28", status="skipped", planned_duration_s=1200),
        ]
    )
    # Replaced rows are left out; done, missed, planned and skipped runs all count in the week.
    week = {"number": 2, "total": 8, "workoutsDone": 1, "workoutsTotal": 5, "minutesDone": 30,
            "minutesPlanned": 145}
    strip_dates = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28",
                   "2026-11-29"]

    cases = [
        # (her local day, UTC instant, expected state, expected workout, expected dot per strip day)
        # Done today: the dot says done, so today is marked by isToday, not the dot.
        ("Mon: today's run already done", datetime(2026, 11, 22, 14, 30, tzinfo=timezone.utc), "completed",
         {"id": done_id, "title": "Easy run", "sessionType": None, "date": "2026-11-23", "minutes": 30,
          "why": None, "status": "done"},
         ["done", None, "scheduled", None, "scheduled", None, None]),
        ("Wed: today's run", datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc), "planned",
         {"id": easy_id, "title": "Easy run", "sessionType": "easy_run", "date": "2026-11-25", "minutes": 40,
          "why": "Easy aerobic minutes to build your base.", "status": "planned"},
         ["done", None, "today", None, "scheduled", None, None]),
        ("Thu: a rest day", datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc), "planned",
         None,
         ["done", None, None, "today", "scheduled", None, None]),
        ("Fri: an adjusted run", datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc), "planned",
         {"id": tempo_id, "title": "Tempo run", "sessionType": "tempo", "date": "2026-11-27", "minutes": 25,
          "why": "Moved to rest after a short night.", "status": "planned"},
         ["done", None, None, None, "today", None, None]),
    ]
    for case, instant, state, workout, dots in cases:
        monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))
        body = _today(database, sub)
        assert body["state"] == state, case
        assert body.get("workout") == workout, case
        assert body["week"] == week, case
        assert [day["date"] for day in body["strip"]] == strip_dates, case
        assert [day.get("dot") for day in body["strip"]] == dots, case
        today = (workout or {"date": "2026-11-26"})["date"]  # the rest day is Thu 26 Nov
        assert [day["date"] for day in body["strip"] if day.get("isToday")] == [today], case


def test_today_before_a_plan_starts_next_monday_is_a_rest_day_in_week_1_with_a_strip_holding_today(
    backend_db, monkeypatch
):
    database = backend_db[0]
    # Tue 24 Nov in Melbourne; the plan starts Mon 30 Nov.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30"),
                    workout_row(sub, plan_id, day="2026-11-30", planned_duration_s=1800)])

    body = _today(database, sub)

    assert body.get("workout") is None
    assert body["week"] == {"number": 1, "total": 8, "workoutsDone": 0, "workoutsTotal": 0, "minutesDone": 0,
                            "minutesPlanned": 0}
    assert [day["date"] for day in body["strip"]][0] == "2026-11-23"
    assert [day.get("dot") for day in body["strip"]] == [None, "today", None, None, None, None, None]


def test_today_with_an_unknown_time_zone_on_her_profile_uses_melbourne(backend_db, monkeypatch):
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    database.execute("UPDATE users SET timezone = 'Not/AZone' WHERE id = ?", (sub,))
    database.execute(*plan_row(new_id(), sub))

    strip = _today(database, sub)["strip"]

    assert [day["date"] for day in strip if day.get("dot") == "today"] == ["2026-11-25"]


def test_today_refuses_a_strangers_login_and_writes_no_row(backend_db):
    # [A1] The user comes from the login; a stranger gets 403 and no user row is made.
    database = backend_db[0]
    db.apply_migrations(database)

    for case, claims in [
        ("stranger", _claims(new_id(), email="stranger@example.test")),
        ("unverified email", _claims(new_id(), verified="false")),
    ]:
        for path in ("/today", "/plan"):  # [A1] GET /plan refuses the same logins
            response = handle_request(database, "GET", path, claims, None, JAS_EMAIL)
            assert (response.status, response.body) == (403, {"error": "not allowed"}), (case, path)
    assert _users(database) == []


def test_today_counts_only_her_plans_runs_and_shows_a_planned_run_over_a_missed_one_the_same_day(
    backend_db, monkeypatch
):
    # [A2] Another user's plan and her unplanned one-off runs stay out of the run, strip and totals.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, other_plan, planned_id = new_id(), new_id(), new_id()
    database.batch(
        [
            user_row("someone-else"),
            plan_row(other_plan, "someone-else"),
            workout_row("someone-else", other_plan, day="2026-11-26", planned_duration_s=600),
            workout_row("someone-else", other_plan, day="2026-11-23", status="done", actual_duration_s=600),
            plan_row(plan_id, sub),
            workout_row(sub, None, day="2026-11-23", status="done", title="Run", actual_duration_s=900),
            # Wed 25 Nov (today): the missed run was moved on to a fresh planned row the same day.
            workout_row(sub, plan_id, day="2026-11-25", status="missed", title="Old run", planned_duration_s=600),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=planned_id, title="Easy run",
                        steps_json='[{"duration_minutes": 20}, {"repeat": 2, "steps": [{"duration_minutes": 5}]}]'),
        ]
    )

    body = _today(database, sub)

    assert (body["workout"]["id"], body["workout"]["status"], body["workout"]["minutes"]) == (
        planned_id, "planned", 30)
    assert [day.get("dot") for day in body["strip"]] == [None, None, "today", None, None, None, None]
    assert body["week"] == {"number": 2, "total": 8, "workoutsDone": 0, "workoutsTotal": 2, "minutesDone": 0,
                            "minutesPlanned": 40}


def test_today_with_a_run_done_today_is_completed_with_the_distance_time_and_pace_coros_recorded(
    backend_db, monkeypatch
):
    # [A3] A done run today is today's run (not the missed one) and its actual minutes count.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, done_id = new_id(), new_id()
    database.batch(
        [
            plan_row(plan_id, sub),
            workout_row(sub, plan_id, day="2026-11-25", status="missed", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=done_id, status="done",
                        planned_duration_s=1800, actual_duration_s=1530, actual_distance_km=2.55),
            # Done without actuals saved: counts as done, adds no minutes.
            workout_row(sub, plan_id, day="2026-11-24", status="done", planned_duration_s=1200),
        ]
    )

    body = _today(database, sub)

    assert (body["workout"]["id"], body["workout"]["status"]) == (done_id, "done")
    assert [day.get("dot") for day in body["strip"]][1:3] == ["done", "done"]
    assert body["week"]["workoutsDone"] == 2
    assert body["week"]["minutesDone"] == 26  # 1530 s rounds to 26 min
    assert body["week"]["minutesPlanned"] == 80
    # 1530 s over 2.55 km is 600 s (10:00) per km.
    assert body["state"] == "completed"
    assert body["result"] == {"distanceKm": 2.55, "durationS": 1530, "avgPaceSPerKm": 600}

    # A run with no distance recorded (e.g. an indoor run) has no pace.
    database.execute("UPDATE workouts SET actual_distance_km = 0 WHERE id = ?", (done_id,))
    result = _today(database, sub)["result"]
    assert (result["distanceKm"], result["durationS"], result.get("avgPaceSPerKm")) == (0, 1530, None)


def test_today_uses_her_saved_time_zone_for_her_date(backend_db, monkeypatch):
    # [A4] users.timezone decides her date: 14:30 UTC on Tue 24 Nov is still Tuesday in UTC.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    database.execute("UPDATE users SET timezone = 'UTC' WHERE id = ?", (sub,))
    database.execute(*plan_row(new_id(), sub))

    body = _today(database, sub)

    assert [day["date"] for day in body["strip"] if day.get("dot") == "today"] == ["2026-11-24"]


def test_today_with_a_paused_plan_shows_where_she_left_off_with_her_streak_of_runs_done_in_a_row(
    backend_db, monkeypatch
):
    database = backend_db[0]
    # Mon 23 Nov in Melbourne (plan week 2); she paused on Fri 20 Nov (plan week 1).
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 22, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch(
        [
            plan_row(plan_id, sub, status="paused"),
            ("UPDATE plans SET paused_on = '2026-11-20' WHERE id = ?", (plan_id,)),
            workout_row(sub, plan_id, day="2026-11-16", status="done", actual_duration_s=1800),
            # A missed run ends the streak before it.
            workout_row(sub, plan_id, day="2026-11-17", status="missed", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-18", status="done", actual_duration_s=1800),
            # A replaced row isn't a run: it neither counts nor breaks the streak.
            workout_row(sub, plan_id, day="2026-11-19", status="replaced", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-19", status="done", actual_duration_s=1800),
            # The runs left once the plan resumes.
            workout_row(sub, plan_id, day="2026-11-23", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-25", planned_duration_s=1800),
        ]
    )

    body = _today(database, sub)

    assert body["state"] == "paused"
    assert body.get("workout") is None
    # Week and counts are where she left off over the whole plan: done 3 of its 6 runs, 2 in a row.
    assert body["paused"] == {"pausedOn": "2026-11-20", "week": 1, "weeksTotal": 8, "planWorkoutsDone": 3,
                              "planWorkoutsTotal": 6, "streak": 2}


def test_today_paused_after_the_pause_command_agrees_on_the_week_and_runs_done_and_shows_no_dots(
    backend_db, monkeypatch
):
    # [A5] Paused through the real pause command: Today's "where you left off" matches what the command
    # reported, and the paused strip shows no dots even though planned runs sit in this week.
    from datetime import date

    from backend.plan_pause import pause_plan

    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch(
        [
            plan_row(plan_id, sub),
            workout_row(sub, plan_id, day="2026-11-16", status="done", actual_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-18", status="done", actual_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-24", status="done", actual_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-26", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-28", planned_duration_s=1800),
        ]
    )
    left_off = pause_plan(database, sub, date(2026, 11, 24)).left_off

    # Viewed the next day (Wed 25 Nov in Melbourne).
    body = _today(database, sub)

    assert body["state"] == "paused"
    assert body["paused"]["pausedOn"] == "2026-11-24"
    assert (body["paused"]["week"], body["paused"]["weeksTotal"], body["paused"]["planWorkoutsDone"]) == (
        left_off.week, left_off.weeks_total, left_off.done)
    assert (body["paused"]["planWorkoutsTotal"], body["paused"]["streak"]) == (5, 3)
    assert [day["dot"] for day in body["strip"]] == [None] * 7
    assert [day["isToday"] for day in body["strip"]] == [False, False, True, False, False, False, False]


def test_today_paused_streak_counts_done_runs_in_a_row_before_today(backend_db, monkeypatch):
    # [A6] Streak (decision 2): runs done in a row, newest first, before today; a missed or skipped run
    # ends it, runs still planned while paused neither count nor end it, and today's row isn't counted.
    database = backend_db[0]
    # Today is Wed 25 Nov in Melbourne.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))

    cases = [
        # (case, [(day, status)], expected streak)
        ("nothing done", [("2026-11-16", "planned")], 0),
        ("a skipped run ends it", [("2026-11-16", "done"), ("2026-11-17", "skipped"),
                                   ("2026-11-18", "done")], 1),
        ("the newest run missed", [("2026-11-16", "done"), ("2026-11-18", "done"), ("2026-11-20", "missed")], 0),
        ("planned runs while paused are passed over",
         [("2026-11-16", "done"), ("2026-11-18", "done"), ("2026-11-21", "planned"), ("2026-11-23", "planned")], 2),
        ("today and later rows don't count", [("2026-11-18", "done"), ("2026-11-25", "done"),
                                              ("2026-11-26", "missed")], 1),
    ]
    for case, runs, streak in cases:
        plan_id = new_id()
        database.execute("DELETE FROM workouts")
        database.execute("DELETE FROM plans")
        database.batch(
            [plan_row(plan_id, sub, status="paused")]
            + [workout_row(sub, plan_id, day=day, status=status, planned_duration_s=1800) for day, status in runs]
        )

        assert _today(database, sub)["paused"]["streak"] == streak, case


def test_today_paused_with_no_pause_date_counts_the_week_from_today(backend_db, monkeypatch):
    # [A7] No paused_on saved: pausedOn is null and the week is today's plan week (week 2 on 25 Nov).
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    database.execute(*plan_row(new_id(), sub, status="paused"))

    paused = _today(database, sub)["paused"]

    assert (paused["pausedOn"], paused["week"], paused["planWorkoutsTotal"], paused["streak"]) == (None, 2, 0, 0)


def test_today_completed_without_a_recorded_duration_has_no_pace(backend_db, monkeypatch):
    # [A8] A done run with a distance but no duration saved is still completed, with no pace.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch(
        [plan_row(plan_id, sub),
         workout_row(sub, plan_id, day="2026-11-25", status="done", planned_duration_s=1800, actual_distance_km=3.0)]
    )

    body = _today(database, sub)

    assert (body["state"], body["result"]) == ("completed", {"distanceKm": 3.0, "durationS": None})


def test_the_plan_reply_shows_every_day_of_the_plan_with_its_status_and_the_whole_plan_totals(backend_db, monkeypatch):
    # 10:00 on Wed 18 Nov in Melbourne (still the 17th in UTC): today comes from Jas's time zone.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    db.apply_migrations(database)
    sub, plan_id = new_id(), new_id()
    database.batch([user_row(sub)])

    assert handle_request(database, "GET", "/plan", _claims(sub), None, JAS_EMAIL).body == {"state": "none"}

    # A 2-week plan from Mon 16 Nov. Week 2 has no saved name, only its phase.
    database.batch(
        [
            plan_row(plan_id, sub, weeks_total=2),
            plan_week_row(plan_id, 1, title="Ease back in", phase="walk_run"),
            plan_week_row(plan_id, 2, phase="build"),
            workout_row(sub, plan_id, day="2026-11-16", status="done", title="Walk-run", planned_duration_s=1500,
                        actual_duration_s=1500, actual_distance_km=2.1, coros_activity_id="a-16"),
            workout_row(sub, plan_id, day="2026-11-16", status="replaced", title="Old run", planned_duration_s=900),
            workout_row(sub, plan_id, day="2026-11-17", status="missed", workout_type="walk", title="Brisk walk",
                        planned_duration_s=1200),
            workout_row(sub, plan_id, day="2026-11-18", title="Walk-run", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-20", status="replaced", title="Moved run", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-21", workout_type="long", title="Long walk-run",
                        planned_duration_s=2400),
            workout_row(sub, plan_id, day="2026-11-23", title="Easy run", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-26", title="Easy run", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-29", workout_type="long", title="Long run", planned_duration_s=2700),
        ]
    )

    def days(reply):
        """Each week's seven days as (date, kind, status), Mon to Sun."""
        return [[(d["date"], d["kind"], d["status"]) for d in week["days"]] for week in reply["weeks"]]

    rest = "rest"
    response = handle_request(database, "GET", "/plan", _claims(sub), {"user_id": "someone-else"}, JAS_EMAIL)
    assert response.status == 200
    reply = response.body
    assert (reply["goalType"], reply["status"], reply["pausedOn"], reply["today"], reply["currentWeek"]) == (
        "5k", "active", None, "2026-11-18", 1
    )
    assert reply["totals"] == {
        "weeksDone": 0,
        "weeksTotal": 2,
        "sessionsDone": 1,
        "sessionsTotal": 7,  # replaced rows are left out
        "minutesDone": 25,
        "minutesPlanned": 220,
    }
    assert [(w["number"], w["title"]) for w in reply["weeks"]] == [(1, "Ease back in"), (2, "Build")]
    week_1, week_2 = days(reply)
    assert [d for d, _, _ in week_1] == [f"2026-11-{n}" for n in range(16, 23)]
    assert [(d, k, s) for d, k, s in week_1 if k != rest] == [
        ("2026-11-16", "run", "done"),
        ("2026-11-17", "walk", "skipped"),
        ("2026-11-18", "run", "today"),
        ("2026-11-21", "long", "upcoming"),
    ]
    assert [d for d, _, _ in week_2] == [f"2026-11-{n}" for n in range(23, 30)]
    assert [(d, k, s) for d, k, s in week_2 if k != rest] == [
        ("2026-11-23", "run", "upcoming"),
        ("2026-11-26", "run", "upcoming"),
        ("2026-11-29", "long", "upcoming"),
    ]
    done_day, missed_day, today_day = reply["weeks"][0]["days"][:3]
    assert (done_day["title"], done_day["minutes"], done_day["distanceKm"]) == ("Walk-run", 25, 2.1)
    assert (missed_day["title"], missed_day["minutes"]) == ("Brisk walk", 20)
    assert (today_day["title"], today_day["minutes"], today_day["distanceKm"]) == ("Walk-run", 30, None)

    # Paused from today: today's run and every later one is on hold; done and missed stay as they were.
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-18' WHERE id = ?", (plan_id,))
    paused = handle_request(database, "GET", "/plan", _claims(sub), None, JAS_EMAIL).body
    assert (paused["status"], paused["pausedOn"]) == ("paused", "2026-11-18")
    assert [[(d, s) for d, k, s in week if k != rest] for week in days(paused)] == [
        [("2026-11-16", "done"), ("2026-11-17", "skipped"), ("2026-11-18", "onhold"), ("2026-11-21", "onhold")],
        [("2026-11-23", "onhold"), ("2026-11-26", "onhold"), ("2026-11-29", "onhold")],
    ]
    assert paused["totals"]["sessionsTotal"] == 7


def test_a_resumed_plan_that_runs_past_its_planned_weeks_shows_every_moved_run_in_extra_unnamed_weeks(
    backend_db, monkeypatch
):
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    db.apply_migrations(database)
    sub, plan_id = new_id(), new_id()
    # A 2-week plan from Mon 16 Nov; a resume moved week 2's runs 10 days later (old rows replaced).
    database.batch(
        [
            user_row(sub),
            plan_row(plan_id, sub, weeks_total=2),
            plan_week_row(plan_id, 1, title="Ease back in"),
            plan_week_row(plan_id, 2, title="Build the base"),
            workout_row(sub, plan_id, day="2026-11-16", status="done", planned_duration_s=1500, actual_duration_s=1500),
            workout_row(sub, plan_id, day="2026-11-18", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-23", status="replaced", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-29", status="replaced", planned_duration_s=2700),
            workout_row(sub, plan_id, day="2026-12-03", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-12-09", planned_duration_s=2700),
        ]
    )

    reply = handle_request(database, "GET", "/plan", _claims(sub), None, JAS_EMAIL).body

    assert [(w["number"], w["title"]) for w in reply["weeks"]] == [
        (1, "Ease back in"), (2, "Build the base"), (3, None), (4, None)
    ]
    run_dates = [d["date"] for w in reply["weeks"] for d in w["days"] if d["kind"] != "rest"]
    assert run_dates == ["2026-11-16", "2026-11-18", "2026-12-03", "2026-12-09"]
    assert (reply["totals"]["sessionsTotal"], reply["totals"]["weeksTotal"]) == (4, 2)


def test_the_plan_reply_clamps_the_current_week_and_weeks_done_to_the_plans_span(backend_db, monkeypatch):
    # [A2] Before the start, week 1 and nothing done; after the last run, the last week and every week done.
    # A plan with no saved weeks has no names; a saved name past weeks_total is ignored; a done run
    # wins over a missed row the same day; a finished plan is no plan.
    database = backend_db[0]
    db.apply_migrations(database)
    sub, plan_id = new_id(), new_id()
    database.batch(
        [
            user_row(sub),
            plan_row(plan_id, sub, weeks_total=2),
            plan_week_row(plan_id, 3, title="Stray week"),
            workout_row(sub, plan_id, day="2026-11-17", status="missed", planned_duration_s=1800),
            workout_row(sub, plan_id, day="2026-11-17", status="done", planned_duration_s=1800,
                        actual_duration_s=1740, actual_distance_km=2.6),
            workout_row(sub, plan_id, day="2026-12-02", planned_duration_s=1800),  # week 3, after a resume
        ]
    )

    cases = [
        # (case, instant in UTC, today in Melbourne, currentWeek, weeksDone)
        ("before the start", datetime(2026, 11, 1, 1, 0, tzinfo=timezone.utc), "2026-11-01", 1, 0),
        ("on the first Monday", datetime(2026, 11, 15, 13, 30, tzinfo=timezone.utc), "2026-11-16", 1, 0),
        ("first day of week 2", datetime(2026, 11, 22, 13, 30, tzinfo=timezone.utc), "2026-11-23", 2, 1),
        ("long after the last run", datetime(2027, 3, 1, 1, 0, tzinfo=timezone.utc), "2027-03-01", 3, 3),
    ]
    for case, instant, today, current_week, weeks_done in cases:
        monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))
        reply = handle_request(database, "GET", "/plan", _claims(sub), None, JAS_EMAIL).body
        assert (reply["today"], reply["currentWeek"], reply["totals"]["weeksDone"]) == (
            today, current_week, weeks_done), case
        assert [w["title"] for w in reply["weeks"]] == [None, None, None], case
        tuesday = reply["weeks"][0]["days"][1]
        assert (tuesday["status"], tuesday["distanceKm"]) == ("done", 2.6), case
        assert (reply["totals"]["sessionsDone"], reply["totals"]["minutesDone"]) == (1, 29), case

    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    assert handle_request(database, "GET", "/plan", _claims(sub), None, JAS_EMAIL).body == {"state": "none"}
