"""The app's server addresses (`backend/app_api.py`), with no AWS involved.

Seam: `handle_request(database, method, path, claims, body, exempt_emails)`. Only the
database is a real boundary here (`backend_db`: local SQLite and fake Turso).
"""

import http.client
import json
import logging
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import app_api, coach_limits, db, plan_generation_runs, workout_detail
from backend.account_logins import user_credentials
from backend.coros_client import MELBOURNE
from backend.nightly_plan_changes import apply_nightly_plan_changes
from backend.app_api import Response, handle_request
from backend.user_time_zone import utc_stamp
from backend.workout_comparison import DayComparison
from backend.workout_steps import coros_steps, easy_distance_steps, read_heart_rate
from tests.support.account_logins import KEY_SECRETS, STORED_COROS, STORED_SPEEDIANCE, TEST_CREDS_KEY, store_login
from tests.support.account_logins import STORED_LOGIN_KEYS, store_logins_from
from tests.support.coach_usage import take_places, usage_kinds
from tests.support.core_rows import adjustment_row, feedback_row, freeze_plan_read, new_id, pause_state, plan_row
from tests.support.core_rows import plan_week_row, push_tokens
from tests.support.core_rows import planned_dates, save_adjustment, seed_user_with_plan, strength_workout_row
from tests.support.core_rows import JAS_BANDS, set_heart_rate, set_timezone, user_row, watch_walk_row, workout_row
from tests.support.database import CountingDatabase
from tests.support.fake_open_meteo import open_meteo_hours
from tests.support.fake_coros_api import INTERVALS_30, timed_run
from tests.support.frozen_clock import frozen_datetime
from tests.support.health_summaries import POOR_RECOVERY
from tests.support.login_claims import login_claims
from tests.support.plan_goals import ONBOARDING_BODY, ONBOARDING_BODY_WITH_STRENGTH, onboarding_body
from tests.support.strength_replies import FULL_LEGS, LIGHT_LEGS, sample_strength_workout
from tests.support.strength_sets import save_session, save_sets

JAS_EMAIL = "jas@example.test"
INVITED = frozenset({JAS_EMAIL})


def _claims(sub, email=JAS_EMAIL, verified="true"):
    return login_claims(sub, email, verified)


def _unverified_claims():
    """A new login whose email was never confirmed."""
    return _claims(new_id(), email="stranger@example.test", verified="false")


def _users(database):
    return database.execute("SELECT id, email FROM users ORDER BY id")


def test_any_verified_login_gets_its_own_profile_on_first_visit_and_unverified_ones_are_refused(backend_db):
    # Open sign-up: the exempt list only lifts the usage limits, it no longer decides who is served.
    database = backend_db[0]
    db.apply_migrations(database)
    partner_email = "partner@example.test"
    # The secret's list: comma-separated, any case, stray spaces and blanks.
    invited = coach_limits.exempt_emails({"CADENCE_INVITED_EMAILS": " JAS@example.test, ,Partner@Example.Test ,"})
    assert invited == frozenset({JAS_EMAIL, partner_email})
    sub = new_id()

    refused = [
        # (what's wrong, claims, expected status, expected body)
        ("no sub", {"email": JAS_EMAIL, "email_verified": "true"}, 401, None),
        ("unverified email, even an exempt one", _claims(sub, verified="false"), 403, {"error": "not allowed"}),
    ]
    for case, claims, status, body in refused:
        response = handle_request(database, "GET", "/me", claims, None, exempt_emails=invited)
        assert response.status == status, case
        if body is not None:
            assert response.body == body, case
    assert _users(database) == []

    # A verified email on no list is served and gets its own row, keyed by its login; so is anyone
    # when the list is empty or missing.
    stranger_sub, newcomer_sub = new_id(), new_id()
    stranger = handle_request(database, "GET", "/me", _claims(stranger_sub, email="stranger@example.test"), None,
                              exempt_emails=invited)
    assert (stranger.status, stranger.body["id"], stranger.body["email"]) == (
        200, stranger_sub, "stranger@example.test")
    newcomer = handle_request(database, "GET", "/me", _claims(newcomer_sub, email="newcomer@example.test"), None,
                              exempt_emails=frozenset())
    assert (newcomer.status, newcomer.body["id"]) == (200, newcomer_sub)
    database.execute("DELETE FROM users WHERE id IN (?, ?)", (stranger_sub, newcomer_sub))

    assert handle_request(database, "GET", "/nowhere", _claims(sub), None, exempt_emails=invited).status == 404

    expected = {
        "id": sub,
        "email": JAS_EMAIL,
        "timezone": "Australia/Melbourne",
        "units": "km",
        "dailyReminder": False,
        "reminderTime": None,
        "shoeThresholdKm": None,
        "age": None,
        "weightKg": None,
        "heightCm": None,
        "sex": None,
        "runningBackground": None,
        "runsPerWeekNow": None,
        "injuries": None,
        "corosSyncedAt": None,  # no watch sync yet
        "watchSyncPending": False,  # no new plan's watch sync to come
        "lthrBpm": None,  # no heart rate yet: effort targets
        "maxHrBpm": None,
    }
    # The first visit creates the row; a user_id sent by the app is ignored.
    first = handle_request(
        database, "GET", "/me", _claims(sub), {"user_id": "someone-else"}, exempt_emails=invited
    )
    assert (first.status, first.body) == (200, expected)
    second = handle_request(database, "GET", "/me", _claims(sub), None, exempt_emails=invited)
    assert (second.status, second.body) == (200, expected)

    # A second person gets an empty profile of their own, keyed by their login.
    partner_sub = new_id()
    partner = handle_request(
        database, "GET", "/me", _claims(partner_sub, email=partner_email), None, exempt_emails=invited
    )
    assert (partner.status, partner.body) == (200, {**expected, "id": partner_sub, "email": partner_email})
    assert sorted((row["id"], row["email"]) for row in _users(database)) == sorted(
        [(sub, JAS_EMAIL), (partner_sub, partner_email)]
    )

    # A new login with an email already on a profile (e.g. an old hand-made row) is refused and changes nothing.
    conflict = handle_request(database, "GET", "/me", _claims(new_id()), None, exempt_emails=invited)
    assert (conflict.status, conflict.body) == (409, {"error": "profile conflict"})
    assert len(_users(database)) == 2


def test_a_route_with_a_named_segment_gets_it_as_a_path_param(backend_db, monkeypatch):
    database = backend_db[0]
    seen = []

    def get_workout(database, request):
        seen.append((request.path_params, request.user_id))
        return Response(200, {"ok": True})

    monkeypatch.setitem(app_api.ROUTES, "GET /workouts/{id}", get_workout)
    sub = new_id()

    assert handle_request(database, "GET", "/workouts/w-42", _claims(sub), None, INVITED).status == 200
    assert seen == [({"id": "w-42"}, sub)]
    for path in ("/workouts", "/workouts/w-42/skip", "/workouts/"):
        assert handle_request(database, "GET", path, _claims(sub), None, INVITED).status == 404, path


def test_a_hand_made_row_whose_email_differs_only_in_case_gives_409_and_the_nightly_job_keeps_one_user(backend_db):
    # [A1] SQLite's UNIQUE is case-sensitive, so only the clash check stops a second user here.
    database = backend_db[0]
    db.apply_migrations(database)
    database.execute(
        "INSERT INTO users (id, email, created_at) VALUES ('jas', ?, '2026-11-19T10:00:00+00:00')",
        ("Jas@Example.Test",),
    )

    response = handle_request(database, "GET", "/me", _claims(new_id()), None, INVITED)

    assert (response.status, response.body) == (409, {"error": "profile conflict"})
    assert db.only_user_id(database) == "jas"


def test_the_activities_list_and_a_runs_page_show_the_users_saved_done_runs_by_month_newest_first(backend_db):
    # Only done rows of the logged-in user show. Moving time is m:ss (h:mm:ss from an hour), pace is
    # m:ss per km, the summary's moving time is h:mm. Missing start time, distance or heart rate falls back.
    database, backend_name, _, _ = backend_db
    sub, plan_id = seed_user_with_plan(database)
    stranger = new_id()
    database.batch([
        user_row(stranger),
        workout_row(sub, plan_id, day="2026-08-03", status="completed", workout_id="aug-easy", title="Easy run",
                    coros_activity_id="act-1", actual_started_at="2026-08-03T06:05:00+10:00",
                    actual_duration_seconds=1950, actual_distance_km=3.0, actual_avg_hr=141),
        workout_row(sub, None, day="2026-07-15", status="completed", workout_id="jul-long", title="Long run",
                    session_type="long_easy_run", coros_activity_id="act-2", actual_started_at="2026-07-15T18:12:00+10:00",
                    actual_duration_seconds=3900, actual_distance_km=6.5, actual_avg_hr=150),
        watch_walk_row(sub, day="2026-07-13", workout_id="jul-walk", coros_activity_id="act-3",
                       actual_duration_seconds=930),  # saved before start times
        workout_row(sub, plan_id, day="2026-08-05", workout_id="planned"),
        workout_row(sub, plan_id, day="2026-08-04", status="missed", workout_id="missed"),
        workout_row(stranger, None, day="2026-08-02", status="completed", workout_id="theirs", coros_activity_id="act-9",
                    actual_started_at="2026-08-02T07:00:00+10:00", actual_duration_seconds=1800,
                    actual_distance_km=4.0, actual_avg_hr=140),
        feedback_row(sub, "aug-easy", "easy"),
        feedback_row(sub, "jul-long", "hard"),
    ])
    aug_easy = {
        "id": "aug-easy", "title": "Easy run", "type": "run", "dateLabel": "Mon 3 Aug · 6:05am",
        "distance": "3.00 km", "movingTime": "32:30", "avgPace": "10:50", "avgHr": "141", "effortRating": "light",
        "felt": "easy",
        "splits": [],
    }
    jul_long = {
        "id": "jul-long", "title": "Long run", "type": "run", "dateLabel": "Wed 15 Jul · 6:12pm",
        "distance": "6.50 km", "movingTime": "1:05:00", "avgPace": "10:00", "avgHr": "150", "effortRating": "hard",
        "felt": "hard",
        "splits": [],
    }

    listed = handle_request(database, "GET", "/activities", _claims(sub), None, INVITED)

    assert listed.status == 200, backend_name
    assert listed.body["units"] == "km"
    # The walk is listed but left out of the totals.
    assert listed.body["summary"] == {"runs": 2, "totalKm": "9.5", "totalDistance": "9.5", "movingTime": "1:38"}
    assert [m["label"] for m in listed.body["months"]] == ["August 2026", "July 2026"]
    august, july = (m["activities"] for m in listed.body["months"])
    assert august == [aug_easy]
    assert [a["id"] for a in july] == ["jul-long", "jul-walk"]
    assert july[0] == jul_long
    walk = july[1]
    assert "felt" not in walk
    assert {k: walk[k] for k in ("title", "type", "dateLabel", "movingTime", "avgPace", "avgHr", "splits")} == {
        "title": "Walking", "type": "walk", "dateLabel": "Mon 13 Jul", "movingTime": "15:30",
        "avgPace": "–", "avgHr": "–", "splits": [],
    }

    # A run's page: the same row. Another user's, a not-done or an unknown id is 404.
    detail = handle_request(database, "GET", "/activities/aug-easy", _claims(sub), None, INVITED)
    assert (detail.status, detail.body) == (200, {**aug_easy, "units": "km", "note": None, "hurts": False})
    for workout_id in ("theirs", "missed", "planned", "nope"):
        refused = handle_request(database, "GET", f"/activities/{workout_id}", _claims(sub), None, INVITED)
        assert (refused.status, refused.body) == (404, {"error": "not found"}), workout_id


def test_activities_label_a_watch_walk_as_a_walk_out_of_the_totals_and_a_done_walk_run_session_as_a_run(backend_db):
    # A walk saved from the watch shows in her units but isn't running; a walk-run plan session is.
    database = backend_db[0]
    sub, plan_id = seed_user_with_plan(database)
    database.batch([
        workout_row(sub, plan_id, day="2026-08-04", status="completed", workout_id="walk-run", title="Walk-run",
                    session_type="walk_run", coros_activity_id="act-1", actual_started_at="2026-08-04T06:00:00+10:00",
                    actual_duration_seconds=1800, actual_distance_km=3.0, actual_avg_hr=135),
        watch_walk_row(sub, day="2026-08-05", workout_id="watch-walk", coros_activity_id="act-2",
                       actual_started_at="2026-08-05T17:30:00+10:00", actual_duration_seconds=2400,
                       actual_distance_km=4.0, actual_avg_hr=110),
    ])

    listed = handle_request(database, "GET", "/activities", _claims(sub), None, INVITED)

    assert listed.status == 200
    assert listed.body["summary"] == {"runs": 1, "totalKm": "3.0", "totalDistance": "3.0", "movingTime": "0:30"}
    [august] = listed.body["months"]
    assert [(a["id"], a["type"]) for a in august["activities"]] == [("watch-walk", "walk"), ("walk-run", "run")]
    walk = august["activities"][0]
    assert {k: walk[k] for k in ("title", "dateLabel", "distance", "movingTime", "avgPace", "avgHr")} == {
        "title": "Walking", "dateLabel": "Wed 5 Aug · 5:30pm", "distance": "4.00 km", "movingTime": "40:00",
        "avgPace": "10:00", "avgHr": "110"}
    detail = handle_request(database, "GET", "/activities/watch-walk", _claims(sub), None, INVITED)
    assert (detail.status, detail.body["type"], detail.body["splits"]) == (200, "walk", [])


def test_a_user_with_no_done_runs_or_no_profile_row_gets_zero_totals_in_km_and_no_months(backend_db):
    # [A1] The app shows its empty state from this reply. With no users row, units fall back to km.
    database = backend_db[0]
    sub, plan_id = seed_user_with_plan(database)
    no_row = new_id()
    database.batch([workout_row(sub, plan_id, workout_id="planned")])
    empty = {
        "units": "km",
        "summary": {"runs": 0, "totalKm": "0.0", "totalDistance": "0.0", "movingTime": "0:00"},
        "months": [],
    }

    for user in (sub, no_row):
        listed = handle_request(database, "GET", "/activities", _claims(user), None, INVITED)
        assert (listed.status, listed.body) == (200, empty), user


def test_activity_times_paces_and_months_are_right_at_their_boundaries(backend_db):
    # [A2] 12am/12pm, exactly an hour, rounding to the second and minute, zero distance, a year boundary.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    rows = [
        # (id, started_at, seconds, km, hr, expected (dateLabel, distance, movingTime, avgPace, avgHr))
        ("new-year", "2027-01-01T00:00:00+11:00", 3600, 6.0, None,
         ("Fri 1 Jan · 12:00am", "6.00 km", "1:00:00", "10:00", "–")),
        ("noon", "2026-12-31T12:59:00+11:00", 3599, 4.0, 139,
         ("Thu 31 Dec · 12:59pm", "4.00 km", "59:59", "15:00", "139")),
        ("morning", "2026-12-31T09:07:00+11:00", 1830, 3.0, 130,
         ("Thu 31 Dec · 9:07am", "3.00 km", "30:30", "10:10", "130")),
        ("no-gps", "2026-12-30T18:00:00+11:00", 600, 0.0, 120,
         ("Wed 30 Dec · 6:00pm", "0.00 km", "10:00", "–", "120")),
    ]
    database.batch([user_row(sub)] + [
        workout_row(sub, None, day=started[:10], status="completed", workout_id=wid, coros_activity_id=f"act-{wid}",
                    actual_started_at=started, actual_duration_seconds=seconds, actual_distance_km=km, actual_avg_hr=hr)
        for wid, started, seconds, km, hr, _ in rows
    ])

    listed = handle_request(database, "GET", "/activities", _claims(sub), None, INVITED).body

    # 3600 + 3599 + 1830 + 600 s = 9629 s = 160.48 min, shown as 2:40.
    assert listed["summary"] == {"runs": 4, "totalKm": "13.0", "totalDistance": "13.0", "movingTime": "2:40"}
    assert [(m["label"], [a["id"] for a in m["activities"]]) for m in listed["months"]] == [
        ("January 2027", ["new-year"]), ("December 2026", ["noon", "morning", "no-gps"])]
    shown = {a["id"]: tuple(a[k] for k in ("dateLabel", "distance", "movingTime", "avgPace", "avgHr"))
             for m in listed["months"] for a in m["activities"]}
    assert shown == {wid: expected for wid, *_, expected in rows}


def test_a_runs_page_shows_its_saved_per_km_splits_with_a_short_last_split_marked_partial(backend_db):
    # Splits are saved by the nightly check as [{"km": that split's distance, "seconds": its time}].
    # Each bar shows that split's pace per km; its width is its pace over the slowest split's pace.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    saved_splits = [{"km": 1.0, "seconds": 620}, {"km": 1.0, "seconds": 650}, {"km": 0.04, "seconds": 24}]
    database.batch([
        user_row(sub),
        workout_row(sub, None, day="2026-07-15", status="completed", workout_id="split-run", coros_activity_id="act-1",
                    actual_started_at="2026-07-15T18:12:00+10:00", actual_duration_seconds=1294,
                    actual_distance_km=2.04, actual_avg_hr=142, actual_splits_json=json.dumps(saved_splits)),
    ])

    detail = handle_request(database, "GET", "/activities/split-run", _claims(sub), None, INVITED)

    assert detail.status == 200
    shown = [(s["label"], s["time"], s.get("partial", False)) for s in detail.body["splits"]]
    assert shown == [("1", "10:20", False), ("2", "10:50", False), (".04", "10:00", True)]
    assert [s["ratio"] for s in detail.body["splits"]] == pytest.approx([620 / 650, 1.0, 600 / 650], abs=0.01)

    # The list's rows stay light: splits are only on the run's page.
    listed = handle_request(database, "GET", "/activities", _claims(sub), None, INVITED).body
    assert listed["months"][0]["activities"][0]["splits"] == []


def test_with_units_set_to_miles_activities_show_miles_and_a_runs_page_is_re_cut_into_per_mile_splits(backend_db):
    # Saved splits stay per km; the reply re-cuts them per mile, assuming even pace inside each km.
    # Distances keep 2 decimals, paces and split times are per mile, the summary total has 1 decimal,
    # and totalKm stays in km for older app builds.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    long_splits = [{"km": 1.0, "seconds": 620}, {"km": 1.0, "seconds": 650}, {"km": 0.04, "seconds": 24}]
    # Under a mile; a zero and a missing entry are dropped before the cut.
    short_splits = [{"km": 1.0, "seconds": 620}, {"km": 0, "seconds": 5}, {"km": 0.2}, {"km": 0.2, "seconds": 130}]
    database.batch([
        user_row(sub),
        ("UPDATE users SET units = 'mi' WHERE id = ?", (sub,)),
        workout_row(sub, None, day="2026-07-15", status="completed", workout_id="long", coros_activity_id="act-1",
                    actual_started_at="2026-07-15T18:12:00+10:00", actual_duration_seconds=1294,
                    actual_distance_km=2.04, actual_avg_hr=142, actual_splits_json=json.dumps(long_splits)),
        workout_row(sub, None, day="2026-07-14", status="completed", workout_id="short", coros_activity_id="act-2",
                    actual_started_at="2026-07-14T18:12:00+10:00", actual_duration_seconds=750,
                    actual_distance_km=1.2, actual_avg_hr=138, actual_splits_json=json.dumps(short_splits)),
        workout_row(sub, None, day="2026-07-13", status="completed", workout_id="no-splits", coros_activity_id="act-3",
                    actual_started_at="2026-07-13T18:12:00+10:00", actual_duration_seconds=600,
                    actual_distance_km=1.0, actual_avg_hr=130),
    ])

    listed = handle_request(database, "GET", "/activities", _claims(sub), None, INVITED)

    assert listed.status == 200
    assert listed.body["units"] == "mi"
    # 4.24 km = 2.63 mi; 2644 s = 0:44.
    assert listed.body["summary"] == {"runs": 3, "totalKm": "4.2", "totalDistance": "2.6", "movingTime": "0:44"}
    long_row = listed.body["months"][0]["activities"][0]
    assert (long_row["id"], long_row["distance"], long_row["avgPace"]) == ("long", "1.27 mi", "17:01")

    pages = {}
    for workout_id in ("long", "short", "no-splits"):
        detail = handle_request(database, "GET", f"/activities/{workout_id}", _claims(sub), None, INVITED)
        assert detail.status == 200, workout_id
        assert detail.body["units"] == "mi", workout_id
        pages[workout_id] = detail.body

    assert (pages["long"]["distance"], pages["long"]["avgPace"]) == ("1.27 mi", "17:01")
    long_shown = [(s["label"], s["time"], s.get("partial", False)) for s in pages["long"]["splits"]]
    assert long_shown == [("1", "16:56", False), (".27", "17:19", True)]
    assert [s["ratio"] for s in pages["long"]["splits"]] == pytest.approx([1016 / 1039, 1.0], abs=0.01)
    short_shown = [(s["label"], s["time"], s.get("partial", False)) for s in pages["short"]["splits"]]
    assert short_shown == [(".75", "16:46", True)]
    assert pages["no-splits"]["splits"] == []


def test_activities_follow_the_units_saved_through_patch_me_and_switching_back_restores_the_km_reply(backend_db):
    # [A1] The Settings toggle is what changes the reply; another user's units never leak in.
    database = backend_db[0]
    db.apply_migrations(database)
    sub, stranger = new_id(), new_id()
    _me(database, sub)
    database.batch([user_row(stranger)])
    splits = [{"km": 1.0, "seconds": 620}, {"km": 1.0, "seconds": 650}, {"km": 0.04, "seconds": 24}]
    database.batch([
        workout_row(user, None, day="2026-07-15", status="completed", workout_id=f"run-{user}", coros_activity_id=f"a-{user}",
                    actual_started_at="2026-07-15T18:12:00+10:00", actual_duration_seconds=1294,
                    actual_distance_km=2.04, actual_avg_hr=142, actual_splits_json=json.dumps(splits))
        for user in (sub, stranger)
    ])

    def replies(user):
        listed = handle_request(database, "GET", "/activities", _claims(user), None, INVITED).body
        detail = handle_request(database, "GET", f"/activities/run-{user}", _claims(user), None, INVITED).body
        return listed, detail

    km_list, km_detail = replies(sub)
    assert _patch_me(database, _claims(sub), {"units": "mi"}).status == 200

    mi_list, mi_detail = replies(sub)
    assert (mi_list["units"], mi_list["summary"]["totalDistance"], mi_list["summary"]["totalKm"]) == ("mi", "1.3", "2.0")
    assert (mi_detail["units"], mi_detail["distance"], mi_detail["avgPace"]) == ("mi", "1.27 mi", "17:01")
    assert [s["label"] for s in mi_detail["splits"]] == ["1", ".27"]
    stranger_list, stranger_detail = replies(stranger)
    assert (stranger_list["units"], stranger_detail["distance"]) == ("km", "2.04 km")
    assert [s["label"] for s in stranger_detail["splits"]] == ["1", "2", ".04"]

    assert _patch_me(database, _claims(sub), {"units": "km"}).status == 200
    assert replies(sub) == (km_list, km_detail)
    assert (km_detail["distance"], km_detail["avgPace"]) == ("2.04 km", "10:34")


@pytest.mark.parametrize("saved_km, full_miles", [
    ((1.0, 0.615), 1),  # 0.0057 km past a mile = 0.0035 mi: would read ".00"
    ((1.0, 1.0, 1.0, 1.0, 0.82), 2),  # 4.82 km = 2.995 mi: the last 0.995 mi would read "1.00"
])
def test_a_mile_split_near_a_whole_mile_never_reads_dot_zero_zero_or_one_point_zero_zero(backend_db, saved_km, full_miles):
    # [A2] A partial split's label is its length in hundredths of a mile, so it must read ".01" to ".99".
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    splits = [{"km": km, "seconds": round(km * 600)} for km in saved_km]
    database.batch([
        user_row(sub),
        ("UPDATE users SET units = 'mi' WHERE id = ?", (sub,)),
        workout_row(sub, None, day="2026-07-15", status="completed", workout_id="run", coros_activity_id="act-1",
                    actual_duration_seconds=round(sum(saved_km) * 600), actual_distance_km=sum(saved_km),
                    actual_splits_json=json.dumps(splits)),
    ])

    shown = handle_request(database, "GET", "/activities/run", _claims(sub), None, INVITED).body["splits"]

    assert [s["label"] for s in shown[:full_miles]] == [str(n) for n in range(1, full_miles + 1)]
    assert not any(s["partial"] for s in shown[:full_miles])
    for partial in shown[full_miles:]:
        assert partial["partial"] and partial["label"] not in (".00", "1.00"), shown


def _jas_with_a_profile(database, monkeypatch, instant):
    """Freeze the server's clock at `instant` and create Jas's user row through GET /me, with her heart-rate
    values; returns her sub."""
    db.apply_migrations(database)
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    set_heart_rate(database, sub)
    return sub


def _today(database, sub):
    response = handle_request(database, "GET", "/today", _claims(sub), None, INVITED)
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


def test_me_and_today_reply_with_the_last_watch_sync_time(backend_db, monkeypatch):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    database.batch([plan_row(new_id(), sub)])
    assert _today(database, sub)["corosSyncedAt"] is None

    database.execute("UPDATE users SET coros_synced_at = ? WHERE id = ?", ("2026-11-24T11:04:00+00:00", sub))

    me = handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    assert me.body["corosSyncedAt"] == "2026-11-24T11:04:00+00:00"
    assert _today(database, sub)["corosSyncedAt"] == "2026-11-24T11:04:00+00:00"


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
            workout_row(sub, plan_id, day="2026-11-23", workout_id=done_id, status="completed", planned_duration_seconds=1800,
                        actual_duration_seconds=1800, actual_distance_km=2.5),
            workout_row(sub, plan_id, day="2026-11-24", status="missed", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-25", status="replaced", planned_duration_seconds=3600),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=easy_id, title="Easy run",
                        session_type="easy_run", planned_duration_seconds=2400,
                        why_today="Easy aerobic minutes to build your base."),
            # Moved here by an adjustment: no why_today of its own, so the adjustment's reason is shown.
            workout_row(sub, plan_id, day="2026-11-27", workout_id=tempo_id, title="Tempo run",
                        session_type="tempo", planned_duration_seconds=1500, adjustment_id=adjustment_id),
            workout_row(sub, plan_id, day="2026-11-28", status="skipped", planned_duration_seconds=1200),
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
         {"id": done_id, "type": "run", "title": "Easy run", "sessionType": None, "date": "2026-11-23", "minutes": 30,
          "distanceKm": None, "why": None, "status": "done", "blocks": [],
          "easySession": False},
         ["done", None, "scheduled", None, "scheduled", None, None]),
        ("Wed: today's run", datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc), "planned",
         {"id": easy_id, "type": "run", "title": "Easy run", "sessionType": "easy_run", "date": "2026-11-25", "minutes": 40,
          "distanceKm": None, "why": "Easy aerobic minutes to build your base.", "status": "planned", "blocks": [],
          "easySession": True},
         ["done", None, "today", None, "scheduled", None, None]),
        ("Thu: a rest day", datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc), "planned",
         None,
         ["done", None, None, None, "scheduled", None, None]),
        ("Fri: an adjusted run", datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc), "planned",
         {"id": tempo_id, "type": "run", "title": "Tempo run", "sessionType": "tempo", "date": "2026-11-27", "minutes": 25,
          "distanceKm": None, "why": "Moved to rest after a short night.", "status": "planned", "blocks": [],
          "easySession": False},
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


def test_today_with_an_unknown_time_zone_on_her_profile_uses_melbourne(backend_db, monkeypatch):
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    set_timezone(database, sub, "Not/AZone")
    database.execute(*plan_row(new_id(), sub))

    strip = _today(database, sub)["strip"]

    assert [day["date"] for day in strip if day["isToday"]] == ["2026-11-25"]


def test_today_refuses_an_unverified_login_and_writes_no_row(backend_db):
    # The user comes from the login; an unverified one gets 403 and no user row is made.
    database = backend_db[0]
    db.apply_migrations(database)

    for path in ("/today", "/plan"):
        response = handle_request(database, "GET", path, _unverified_claims(), None, INVITED)
        assert (response.status, response.body) == (403, {"error": "not allowed"}), path
    assert _users(database) == []


def test_today_counts_only_her_plans_runs_and_shows_a_planned_run_over_a_missed_one_the_same_day(
    backend_db, monkeypatch
):
    # [A2] Another user's plan stays out of the run, strip and totals; her unplanned one-off runs stay out of the
    # totals but show as a done dot on their day.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, other_plan, planned_id = new_id(), new_id(), new_id()
    database.batch(
        [
            user_row("someone-else"),
            plan_row(other_plan, "someone-else"),
            workout_row("someone-else", other_plan, day="2026-11-26", planned_duration_seconds=600),
            workout_row("someone-else", other_plan, day="2026-11-23", status="completed", actual_duration_seconds=600),
            plan_row(plan_id, sub),
            workout_row(sub, None, day="2026-11-23", status="completed", title="Run", actual_duration_seconds=900),
            # Wed 25 Nov (today): the missed run was moved on to a fresh planned row the same day.
            workout_row(sub, plan_id, day="2026-11-25", status="missed", title="Old run", planned_duration_seconds=600),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=planned_id, title="Easy run",
                        steps_json='[{"duration_minutes": 20}, {"repeat": 2, "steps": [{"duration_minutes": 5}]}]'),
        ]
    )

    body = _today(database, sub)

    assert (body["workout"]["id"], body["workout"]["status"], body["workout"]["minutes"]) == (
        planned_id, "planned", 30)
    assert [day.get("dot") for day in body["strip"]] == ["done", None, "today", None, None, None, None]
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
            workout_row(sub, plan_id, day="2026-11-25", status="missed", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=done_id, status="completed",
                        planned_duration_seconds=1800, actual_duration_seconds=1530, actual_distance_km=2.55),
            # Done without actuals saved: counts as done, adds no minutes.
            workout_row(sub, plan_id, day="2026-11-24", status="completed", planned_duration_seconds=1200),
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
    assert body["result"] | {"coachMessage": None} == {"distanceKm": 2.55, "durationS": 1530, "avgPaceSPerKm": 600,
                                                        "coachMessage": None}

    # A run with no distance recorded (e.g. an indoor run) has no pace.
    database.execute("UPDATE workouts SET actual_distance_km = 0 WHERE id = ?", (done_id,))
    result = _today(database, sub)["result"]
    assert (result["distanceKm"], result["durationS"], result.get("avgPaceSPerKm")) == (0, 1530, None)


def test_today_completed_carries_the_coachs_line_in_her_units_with_her_rating_and_next_session(
    backend_db, monkeypatch
):
    # Wed 25 Nov in Melbourne: today's run is done and rated, Thursday is a rest day, Friday has the next run.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, done_id = new_id(), new_id()
    database.batch(
        [
            ("UPDATE users SET units = 'mi' WHERE id = ?", (sub,)),
            plan_row(plan_id, sub),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=done_id, status="completed",
                        planned_duration_seconds=1800, actual_duration_seconds=1530, actual_distance_km=2.55),
            feedback_row(sub, done_id, "easy", note="left knee a bit sore"),
            workout_row(sub, plan_id, day="2026-11-27", title="Long run", planned_duration_seconds=3000),
        ]
    )
    planned_before = planned_dates(database, plan_id)

    message = _today(database, sub)["result"]["coachMessage"]

    # 2.55 km is 1.58 mi; 1530 s over it is 16:06 per mile.
    for fragment in ("1.58 mi", "25:30", "16:06 /mi", "It felt light", "rest tomorrow, then Long run on Friday"):
        assert fragment in message, (fragment, message)
    assert "km" not in message and "knee" not in message
    # Built on each load from saved data: the same reply again, and nothing written.
    assert _today(database, sub)["result"]["coachMessage"] == message
    assert planned_dates(database, plan_id) == planned_before

    # A day that isn't completed carries no message.
    database.execute("UPDATE workouts SET status = 'planned' WHERE id = ?", (done_id,))
    body = _today(database, sub)
    assert body["state"] == "planned" and "result" not in body


def test_the_app_server_loads_without_coros_or_claude_code():
    # A fresh interpreter, so modules other tests imported don't count: the server's cold start stays light.
    loaded = subprocess.run(
        [sys.executable, "-c", "import sys, backend.app_api; print(' '.join(sys.modules))"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True, timeout=30,
    ).stdout.split()
    assert [name for name in loaded if name.startswith(("backend.coros_client", "coros_mcp", "anthropic"))] == []


def test_today_completed_line_names_the_next_live_session_and_follows_a_changed_rating_in_km_by_default(
    backend_db, monkeypatch
):
    # [A5] Wed 25 Nov: tomorrow's replaced run isn't live, so the next session is Friday's long run, by its title.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, done_id = new_id(), new_id()
    database.batch(
        [
            plan_row(plan_id, sub),
            workout_row(sub, plan_id, day="2026-11-25", workout_id=done_id, status="completed",
                        planned_duration_seconds=1800, actual_duration_seconds=1800, actual_distance_km=3.0),
            workout_row(sub, plan_id, day="2026-11-26", status="replaced", title="Tempo run"),
            workout_row(sub, plan_id, day="2026-11-27", title="Long run", session_type="long_easy_run",
                        planned_duration_seconds=2400),
        ]
    )

    unrated = _today(database, sub)["result"]
    database.batch([feedback_row(sub, done_id, "hard")])
    rated = _today(database, sub)["result"]
    before, after = unrated["coachMessage"], rated["coachMessage"]

    # The app asks how it felt only while there's no rating.
    assert "felt" not in unrated and rated["felt"] == "hard"

    assert "3.00 km" in before and "10:00 /km" in before and "/mi" not in before
    assert before.endswith("Rest tomorrow, then Long run on Friday."), before
    assert "Tempo run" not in before
    assert after.endswith("It felt hard, so rest up well: rest tomorrow, then Long run on Friday."), after


def test_today_uses_her_saved_time_zone_for_her_date(backend_db, monkeypatch):
    # [A4] users.timezone decides her date: 14:30 UTC on Tue 24 Nov is still Tuesday in UTC.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    set_timezone(database, sub, "UTC")
    database.execute(*plan_row(new_id(), sub))

    body = _today(database, sub)

    assert [day["date"] for day in body["strip"] if day["isToday"]] == ["2026-11-24"]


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
            workout_row(sub, plan_id, day="2026-11-16", status="completed", actual_duration_seconds=1800),
            # A missed run ends the streak before it.
            workout_row(sub, plan_id, day="2026-11-17", status="missed", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-18", status="completed", actual_duration_seconds=1800),
            # A replaced row isn't a run: it neither counts nor breaks the streak.
            workout_row(sub, plan_id, day="2026-11-19", status="replaced", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-19", status="completed", actual_duration_seconds=1800),
            # The runs left once the plan resumes.
            workout_row(sub, plan_id, day="2026-11-23", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-25", planned_duration_seconds=1800),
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
            workout_row(sub, plan_id, day="2026-11-16", status="completed", actual_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-18", status="completed", actual_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-24", status="completed", actual_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-26", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-28", planned_duration_seconds=1800),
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
        ("a skipped run ends it", [("2026-11-16", "completed"), ("2026-11-17", "skipped"),
                                   ("2026-11-18", "completed")], 1),
        ("the newest run missed", [("2026-11-16", "completed"), ("2026-11-18", "completed"),
                                   ("2026-11-20", "missed")], 0),
        ("planned runs while paused are passed over",
         [("2026-11-16", "completed"), ("2026-11-18", "completed"), ("2026-11-21", "planned"),
          ("2026-11-23", "planned")], 2),
        ("today and later rows don't count", [("2026-11-18", "completed"), ("2026-11-25", "completed"),
                                              ("2026-11-26", "missed")], 1),
    ]
    for case, runs, streak in cases:
        plan_id = new_id()
        database.execute("DELETE FROM workouts")
        database.execute("DELETE FROM plans")
        database.batch(
            [plan_row(plan_id, sub, status="paused")]
            + [workout_row(sub, plan_id, day=day, status=status, planned_duration_seconds=1800) for day, status in runs]
        )

        assert _today(database, sub)["paused"]["streak"] == streak, case


def test_today_completed_without_a_recorded_duration_has_no_pace(backend_db, monkeypatch):
    # [A8] A done run with a distance but no duration saved is still completed, with no pace.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch(
        [plan_row(plan_id, sub),
         workout_row(sub, plan_id, day="2026-11-25", status="completed", planned_duration_seconds=1800, actual_distance_km=3.0)]
    )

    body = _today(database, sub)

    assert body["state"] == "completed"
    assert body["result"] | {"coachMessage": None} == {"distanceKm": 3.0, "durationS": None, "coachMessage": None}


# A walk-run as the planner writes it, and as the app gets it back with her bands (Today and GET /workouts/{id}).
_WALK_RUN = [
    {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]},
    {"repeat": 2, "steps": [{"kind": "run", "effort": "easy", "duration_s": 90},
                            {"kind": "walk", "effort": "easy", "duration_s": 60}]},
    {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]},
]
_DISPLAY_WALK = {"kind": "walk", "effort": "easy", "hrLow": 90, "hrHigh": 120}
_WALK_RUN_DISPLAY = [
    {"header": "warmup", "repeat": 1, "steps": [{**_DISPLAY_WALK, "durationS": 300}]},
    {"header": "repeat", "repeat": 2, "steps": [
        {"kind": "run", "effort": "easy", "durationS": 90, "hrLow": 100, "hrHigh": 135},
        {**_DISPLAY_WALK, "durationS": 60}]},
    {"header": "cooldown", "repeat": 1, "steps": [{**_DISPLAY_WALK, "durationS": 300}]},
]


def test_today_gives_todays_run_its_watch_steps_as_blocks_with_heart_rate_bands(backend_db, monkeypatch):
    # The Today card's target line ("Run 1 min 30 s at 100–135 bpm · walk 1 min") is built from these blocks, the
    # same shape GET /workouts/{id} sends. Steps it can't read give no blocks, never an error.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", title="Walk-run", session_type="walk_run",
                    steps_json=json.dumps(coros_steps(_WALK_RUN, JAS_BANDS))),
        workout_row(sub, None, day="2026-11-26", title="Added run", session_type="easy_run",
                    steps_json=json.dumps(easy_distance_steps(2.5, JAS_BANDS)), planned_distance_km=2.5),
        workout_row(sub, plan_id, day="2026-11-27", session_type="easy_run", steps_json="not json",
                    planned_duration_seconds=1800),
    ])

    cases = [
        ("a planned walk-run", datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc), _WALK_RUN_DISPLAY),
        ("a run she added by distance", datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc), [
            {"header": "plain", "repeat": 1, "steps": [
                {"kind": "run", "effort": "easy", "durationS": None, "distanceM": 2500, "hrLow": 100,
                 "hrHigh": 135}]},
        ]),
        ("steps it can't read", datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc), []),
    ]
    for case, instant, blocks in cases:
        monkeypatch.setattr(app_api, "datetime", frozen_datetime(instant))
        assert _today(database, sub)["workout"]["blocks"] == blocks, case


def _workout(database, sub, workout_id):
    return handle_request(database, "GET", f"/workouts/{workout_id}", _claims(sub), None, INVITED)


def test_an_eased_run_says_why_on_today_and_its_run_page_and_an_older_eased_run_keeps_its_line(
    backend_db, monkeypatch
):
    # The night of Tue 24 Nov eases Wed 25 Nov's intervals on poor recovery (to Fri 27 Nov). On Wed morning Today and
    # the run page give the reason in plain words; a run eased before reasons were saved keeps its neutral line.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 20, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, **dict(INTERVALS_30, day="2026-11-25", workout_id="intervals")),
        workout_row(sub, plan_id, **dict(timed_run("Easy run", "easy_run", 30), day="2026-12-02",
                                         workout_id="eased-before", why_today="Eased to an easy run tonight.")),
    ])
    outcome = apply_nightly_plan_changes(database, sub, date(2026, 11, 24), DayComparison([], []), [],
                                         POOR_RECOVERY, None, datetime(2026, 11, 24, 22, tzinfo=MELBOURNE),
                                         missed_run=False)
    assert outcome.changes == 1, outcome.lines
    reason = "Your recovery has been low, so hard and long runs are easy until 27 Nov."

    workout = _today(database, sub)["workout"]
    assert (workout["date"], workout["sessionType"], workout["why"]) == ("2026-11-25", "easy_run", reason)
    assert _workout(database, sub, workout["id"]).body["why"] == reason
    assert _workout(database, sub, "eased-before").body["why"] == "Eased to an easy run tonight."

    # [A4] Once she skips the eased run, its page no longer gives the reason: only the neutral line.
    assert _skip(database, workout["id"], {"reason": "too-busy"}, _claims(sub)).status == 200
    assert _workout(database, sub, workout["id"]).body["why"] == "Eased to an easy run tonight."


def test_a_planned_run_opens_with_its_plan_week_date_minutes_and_the_watchs_own_steps_as_blocks(
    backend_db, monkeypatch
):
    # One definition, two displays: the blocks are rebuilt from the steps_json sent to COROS. Replaced, unplanned
    # (ad-hoc), unknown and other users' runs are 404; only a planned run, today or later, can skip.
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne. The plan starts Mon 16 Nov, so Wed 2 Dec is week 3 of 8.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    database.batch([
        user_row("someone-else"),
        plan_row(stranger_plan, "someone-else"),
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-12-02", workout_id="run-to-open", title="Easy run",
                    session_type="easy_run", steps_json=json.dumps(coros_steps(_WALK_RUN, JAS_BANDS)),
                    planned_distance_km=2.0),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="done-today", status="completed", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-24", workout_id="past-planned", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-27", workout_id="skipped", status="skipped", skip_reason="too-busy",
                    planned_duration_seconds=1200),
        workout_row(sub, plan_id, day="2026-11-29", workout_id="replaced", status="replaced"),
        workout_row(sub, None, day="2026-11-23", workout_id="ad-hoc", status="completed", actual_duration_seconds=900),
        workout_row("someone-else", stranger_plan, day="2026-11-26", workout_id="theirs", planned_duration_seconds=600),
    ])

    response = _workout(database, sub, "run-to-open")

    assert (response.status, response.body) == (200, {
        "id": "run-to-open",
        "type": "run",
        "title": "Easy run",
        "date": "2026-12-02",
        "sessionType": "easy_run",
        "status": "planned",
        "skipReason": None,
        "minutes": 15,
        "distanceKm": 2.0,
        "week": {"number": 3, "total": 8},
        "canSkip": True,
        "onWatchToday": False,
        "blocks": _WALK_RUN_DISPLAY,
        "easySession": True,
        "why": None,
    })

    for workout_id, status, skip_reason in [
        ("done-today", "done", None),
        ("past-planned", "planned", None),
        ("skipped", "skipped", "too-busy"),
    ]:
        body = _workout(database, sub, workout_id).body
        assert (body["status"], body["skipReason"], body["canSkip"]) == (status, skip_reason, False), workout_id

    for workout_id in ("replaced", "ad-hoc", "theirs", "no-such-run"):
        response = _workout(database, sub, workout_id)
        assert (response.status, response.body) == (404, {"error": "not found"}), workout_id


def _skip(database, workout_id, body, claims):
    return handle_request(database, "POST", f"/workouts/{workout_id}/skip", claims, body, INVITED)


def test_workout_detail_says_a_synced_run_stays_on_the_watch_today_and_tomorrow_from_22_00(backend_db, monkeypatch):
    # A skip can't take a synced run off the watch (the app server has no COROS login), so the detail says when the
    # planned run is already there and before the nightly sync's first day: today, or tomorrow from 22:00.
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    synced = "Cadence · Easy run · 30 min"
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="today", planned_duration_seconds=1800, coros_name=synced),
        workout_row(sub, plan_id, day="2026-11-26", workout_id="tomorrow", planned_duration_seconds=1800,
                    coros_name=synced),
    ])

    def on_watch_today(workout_id):
        response = _workout(database, sub, workout_id)
        assert response.status == 200, workout_id
        return response.body["onWatchToday"]

    assert (on_watch_today("today"), on_watch_today("tomorrow")) == (True, False)

    # Today's run not yet synced (the nightly sync hasn't added it) isn't on the watch.
    database.execute("UPDATE workouts SET coros_name = NULL WHERE id = 'today'")
    assert on_watch_today("today") is False

    # Synced again, then skipped: the skip reply (and the detail after it) no longer flags it.
    database.execute("UPDATE workouts SET coros_name = ? WHERE id = 'today'", (synced,))
    skipped = _skip(database, "today", {"reason": "too-busy"}, _claims(sub))
    assert (skipped.status, skipped.body["status"], skipped.body["onWatchToday"]) == (200, "skipped", False)
    assert on_watch_today("today") is False

    # From 22:00 (Wed 22:30 Melbourne) tonight's sync has run: tomorrow's synced run, planned or added, stays too.
    database.execute(
        *workout_row(sub, None, day="2026-11-26", workout_id="added-tomorrow", title="Added run",
                     planned_duration_seconds=1800, coros_name="Cadence · Added run · 30 min"))
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 25, 11, 30, tzinfo=timezone.utc)))
    assert (on_watch_today("tomorrow"), on_watch_today("added-tomorrow")) == (True, True)


def _status_and_reason(database, workout_id):
    [row] = database.execute("SELECT status, skip_reason FROM workouts WHERE id = ?", (workout_id,))
    return (row["status"], row["skip_reason"])


def test_she_can_skip_a_planned_run_with_a_reason_and_a_retry_is_safe_but_other_skips_are_refused(
    backend_db, monkeypatch
):
    # Skip saves status and reason and returns the refreshed detail. Only her planned run of an active plan,
    # today or later, can be skipped; every refusal writes nothing.
    database = backend_db[0]
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    database.batch([
        user_row("someone-else"),
        plan_row(stranger_plan, "someone-else"),
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="today", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-26", workout_id="tomorrow", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-24", workout_id="past", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-23", workout_id="done", status="completed", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-22", workout_id="missed", status="missed", planned_duration_seconds=1800),
        workout_row("someone-else", stranger_plan, day="2026-11-25", workout_id="theirs", planned_duration_seconds=600),
    ])
    jas = _claims(sub)

    response = _skip(database, "today", {"reason": "too-busy"}, jas)

    assert response.status == 200
    assert (response.body["id"], response.body["status"], response.body["skipReason"], response.body["canSkip"]) == (
        "today", "skipped", "too-busy", False)
    assert _status_and_reason(database, "today") == ("skipped", "too-busy")
    assert _workout(database, sub, "today").body["skipReason"] == "too-busy"

    # The same tap again (a retry) is fine and changes nothing.
    again = _skip(database, "today", {"reason": "too-busy"}, jas)
    assert (again.status, again.body["status"], again.body["skipReason"]) == (200, "skipped", "too-busy")

    stranger = _unverified_claims()
    refused = [
        # (what's wrong, workout id, body, claims, expected status, expected error or None)
        ("a different reason on a skipped run", "today", {"reason": "injury"}, jas, 409, "can't skip this run"),
        ("a reason outside the list", "tomorrow", {"reason": "rainy"}, jas, 400, None),
        ("no reason", "tomorrow", {}, jas, 400, None),
        ("a body that isn't a JSON object", "tomorrow", ["too-busy"], jas, 400, None),
        ("a past day", "past", {"reason": "too-busy"}, jas, 409, "can't skip this run"),
        ("a done run", "done", {"reason": "too-busy"}, jas, 409, "can't skip this run"),
        ("a missed run", "missed", {"reason": "too-busy"}, jas, 409, "can't skip this run"),
        ("another user's run", "theirs", {"reason": "too-busy"}, jas, 404, "not found"),
        ("an unknown run", "no-such-run", {"reason": "too-busy"}, jas, 404, "not found"),
        ("an unverified login", "tomorrow", {"reason": "too-busy"}, stranger, 403, "not allowed"),
    ]
    seeded = ("today", "tomorrow", "past", "done", "missed", "theirs")
    before = {w: _status_and_reason(database, w) for w in seeded}
    for case, workout_id, body, claims, status, error in refused:
        response = _skip(database, workout_id, body, claims)
        assert response.status == status, case
        if error is not None:
            assert response.body == {"error": error}, case
    assert {w: _status_and_reason(database, w) for w in seeded} == before

    # A paused plan's runs can't be skipped either.
    database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))
    paused = _skip(database, "tomorrow", {"reason": "too-busy"}, jas)
    assert (paused.status, paused.body) == (409, {"error": "can't skip this run"})
    assert _status_and_reason(database, "tomorrow") == ("planned", None)


def test_a_skip_racing_the_nightly_job_saving_the_run_missed_is_refused_and_keeps_missed(backend_db, monkeypatch):
    # The nightly job saves the run missed between the skip's check and its update: the skip is refused.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="today", planned_duration_seconds=1800),
    ])

    def nightly_saves_missed_first(row, today):
        database.execute("UPDATE workouts SET status = 'missed' WHERE id = 'today'")
        return True

    monkeypatch.setattr(workout_detail, "can_skip", nightly_saves_missed_first)

    response = _skip(database, "today", {"reason": "too-busy"}, _claims(sub))

    assert (response.status, response.body) == (409, {"error": "can't skip this run"})
    assert _status_and_reason(database, "today") == ("missed", None)


def test_a_skip_of_a_replaced_unplanned_or_finished_plan_run_or_with_no_body_is_refused_and_writes_nothing(
    backend_db, monkeypatch
):
    # [A2] Rows the detail can't show are 404; a finished plan's run is 409; a missing body is 400.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, finished = new_id(), new_id()
    database.batch([
        plan_row(plan_id, sub),
        plan_row(finished, sub, status="finished"),
        workout_row(sub, plan_id, day="2026-11-26", workout_id="replaced", status="replaced", planned_duration_seconds=600),
        workout_row(sub, plan_id, day="2026-11-26", workout_id="tomorrow", planned_duration_seconds=1800),
        # A stray run the nightly check saved as a done one-off (a planned run she added can be skipped).
        workout_row(sub, None, day="2026-11-24", workout_id="ad-hoc", status="completed", actual_duration_seconds=1200),
        workout_row(sub, finished, day="2026-11-28", workout_id="finished", planned_duration_seconds=1200),
    ])
    jas = _claims(sub)
    seeded = ("replaced", "tomorrow", "ad-hoc", "finished")
    before = {w: _status_and_reason(database, w) for w in seeded}

    for case, workout_id, body, status in [
        ("a replaced run", "replaced", {"reason": "too-busy"}, 404),
        ("an unplanned one-off", "ad-hoc", {"reason": "too-busy"}, 404),
        ("a finished plan's run", "finished", {"reason": "too-busy"}, 409),
        ("no body at all", "tomorrow", None, 400),
        ("a reason that isn't a string", "tomorrow", {"reason": ["too-busy"]}, 400),
    ]:
        assert _skip(database, workout_id, body, jas).status == status, case

    assert {w: _status_and_reason(database, w) for w in seeded} == before


def _me(database, sub):
    response = handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    assert response.status == 200
    return response.body


def _patch_me(database, claims, body):
    return handle_request(database, "PATCH", "/me", claims, body, INVITED)


def test_settings_saved_through_patch_me_come_back_from_get_me_and_bad_or_foreign_changes_save_nothing(
    backend_db,
):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()

    # Before GET /me has made her row there's nothing to update, and no row is written.
    no_row = _patch_me(database, _claims(sub), {"units": "mi"})
    assert (no_row.status, no_row.body) == (404, {"error": "no profile"})
    assert _users(database) == []

    before = _me(database, sub)

    saved = _patch_me(database, _claims(sub), {"units": "mi", "reminderTime": "18:00"})
    expected = {**before, "units": "mi", "dailyReminder": True, "reminderTime": "18:00"}
    assert (saved.status, saved.body) == (200, expected)

    # Only the given settings change; null turns the reminder off and keeps her time for switching back on.
    shoe = _patch_me(database, _claims(sub), {"shoeThresholdKm": 650, "reminderTime": None})
    expected = {**expected, "shoeThresholdKm": 650, "dailyReminder": False}
    assert (shoe.status, shoe.body) == (200, expected)
    assert _me(database, sub) == expected

    bad = {"error": "bad settings"}
    refused = [
        # (what's wrong, body, claims, expected status, expected reply)
        ("someone else's user_id", {"user_id": "someone-else"}, _claims(sub), 400, bad),
        ("email isn't a setting", {"email": "x@example.test"}, _claims(sub), 400, bad),
        ("age isn't a setting", {"age": 40}, _claims(sub), 400, bad),
        ("a good key with a bad one", {"units": "km", "age": 40}, _claims(sub), 400, bad),
        ("empty change", {}, _claims(sub), 400, bad),
        ("not an object", ["units"], _claims(sub), 400, bad),
        ("unknown units", {"units": "yd"}, _claims(sub), 400, bad),
        ("shoe above the slider", {"shoeThresholdKm": 805}, _claims(sub), 400, bad),
        ("shoe below the slider", {"shoeThresholdKm": 295}, _claims(sub), 400, bad),
        ("shoe off the slider's step", {"shoeThresholdKm": 505}, _claims(sub), 400, bad),
        ("shoe as a bool", {"shoeThresholdKm": True}, _claims(sub), 400, bad),
        ("shoe as text", {"shoeThresholdKm": "500"}, _claims(sub), 400, bad),
        ("reminder hour 25", {"reminderTime": "25:00"}, _claims(sub), 400, bad),
        ("reminder not HH:MM", {"reminderTime": "6:00 PM"}, _claims(sub), 400, bad),
        ("unverified email", {"units": "km"}, _claims(sub, verified="false"), 403, {"error": "not allowed"}),
    ]
    for case, body, claims, status, reply in refused:
        response = _patch_me(database, claims, body)
        assert (response.status, response.body) == (status, reply), case
    assert _me(database, sub) == expected
    assert _users(database) == [{"id": sub, "email": JAS_EMAIL}]


def test_her_phone_registers_for_reminders_and_sign_out_clears_it_without_the_token_ever_coming_back(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    before = _me(database, sub)
    token = "ExponentPushToken[abcDEF123_-xyz]"

    def put(body, claims=None):
        return handle_request(database, "PUT", "/me/push-token", claims or _claims(sub), body, INVITED)

    saved = put({"token": token})
    assert saved.status == 204
    assert token not in repr(saved.body)
    assert push_tokens(database, sub) == [token]
    assert _me(database, sub) == before  # the token is never in her profile

    refused = [
        # (what's wrong, body, claims, expected status)
        ("not an Expo token", {"token": "abc123"}, None, 400),
        ("Expo token with a space", {"token": "ExponentPushToken[abc 123]"}, None, 400),
        ("token as a number", {"token": 123}, None, 400),
        ("no token key", {}, None, 400),
        ("not an object", [token], None, 400),
        ("unverified", {"token": "ExponentPushToken[other]"}, _unverified_claims(), 403),
    ]
    for case, body, claims, status in refused:
        response = put(body, claims)
        assert response.status == status, case
        assert "abc" not in repr(response.body) and "other" not in repr(response.body), case
    assert push_tokens(database, sub) == [token]

    # An older app's sign-out sends null: every one of her phones stops.
    second_phone = "ExponentPushToken[secondPhone]"
    assert put({"token": second_phone}).status == 204
    assert push_tokens(database, sub) == [token, second_phone]
    cleared = put({"token": None})
    assert cleared.status == 204
    assert push_tokens(database, sub) == []
    assert _users(database) == [{"id": sub, "email": JAS_EMAIL}]


def test_signing_out_on_one_phone_forgets_only_that_phone_and_never_another_persons(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    partner_email = "partner@example.test"
    invited = frozenset({JAS_EMAIL, partner_email})
    jas, partner = new_id(), new_id()
    phone, tablet, partner_phone = (f"ExponentPushToken[{name}]" for name in ("phone", "tablet", "partnerPhone"))

    def call(method, path, sub, email, body):
        return handle_request(database, method, path, _claims(sub, email=email), body, invited)

    for sub, email in ((jas, JAS_EMAIL), (partner, partner_email)):  # first /me creates the row
        assert call("GET", "/me", sub, email, None).status == 200
    for sub, email, token in ((jas, JAS_EMAIL, phone), (jas, JAS_EMAIL, tablet), (partner, partner_email, partner_phone)):
        assert call("PUT", "/me/push-token", sub, email, {"token": token}).status == 204

    forgotten = call("POST", "/me/push-token/forget", jas, JAS_EMAIL, {"token": phone})
    assert (forgotten.status, forgotten.body) == (204, None)
    assert push_tokens(database, jas) == [tablet]

    # Her partner's phone, or one never registered, is left alone and the reply is the same.
    for token in (partner_phone, "ExponentPushToken[unknown]"):
        assert call("POST", "/me/push-token/forget", jas, JAS_EMAIL, {"token": token}).status == 204
    assert (push_tokens(database, jas), push_tokens(database, partner)) == ([tablet], [partner_phone])

    for case, body in [("null", {"token": None}), ("not an Expo token", {"token": "phone"}), ("no token key", {}),
                       ("not an object", [tablet])]:
        refused = call("POST", "/me/push-token/forget", jas, JAS_EMAIL, body)
        assert (refused.status, refused.body) == (400, {"error": "bad push token"}), case
    assert push_tokens(database, jas) == [tablet]


def test_a_phone_registered_on_a_second_login_takes_its_token_off_the_first_so_reminders_never_cross_accounts(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    partner_email = "partner@example.test"
    invited = frozenset({JAS_EMAIL, partner_email})
    jas, partner = new_id(), new_id()
    shared_phone, partner_phone = "ExponentPushToken[sharedPhone]", "ExponentPushToken[partnerPhone]"

    def put(sub, email, token):
        return handle_request(database, "PUT", "/me/push-token", _claims(sub, email=email), {"token": token}, invited)

    def saved_tokens():
        return {sub: push_tokens(database, sub) for sub in (jas, partner)}

    for sub, email in ((jas, JAS_EMAIL), (partner, partner_email)):  # first /me creates the row
        assert handle_request(database, "GET", "/me", _claims(sub, email=email), None, invited).status == 200
    assert put(jas, JAS_EMAIL, shared_phone).status == 204
    assert put(partner, partner_email, partner_phone).status == 204
    assert saved_tokens() == {jas: [shared_phone], partner: [partner_phone]}

    # Jas never signed out on the shared phone; her partner signs in on it.
    assert put(partner, partner_email, shared_phone).status == 204
    assert saved_tokens() == {jas: [], partner: [partner_phone, shared_phone]}

    # Re-registering the same token on the same login keeps it.
    assert put(partner, partner_email, shared_phone).status == 204
    assert saved_tokens() == {jas: [], partner: [partner_phone, shared_phone]}


def test_patch_me_accepts_the_edges_of_each_setting_and_refuses_values_just_past_them(backend_db):
    # [A10]
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    _me(database, sub)

    accepted = [
        {"shoeThresholdKm": 300},
        {"shoeThresholdKm": 800},
        {"reminderTime": "00:00"},
        {"reminderTime": "23:59"},
        {"units": "km"},
        {"lthrBpm": 100, "maxHrBpm": 230},  # heart rate's edges, as a pair
        {"lthrBpm": 220, "maxHrBpm": 221},
        {"lthrBpm": 119, "maxHrBpm": 120},
    ]
    for change in accepted:
        response = _patch_me(database, _claims(sub), change)
        assert (response.status, {key: response.body[key] for key in change}) == (200, change), change

    saved = _me(database, sub)
    refused = [
        {"reminderTime": "24:00"},
        {"reminderTime": "18:60"},
        {"reminderTime": "8:00"},
        {"reminderTime": 1800},
        {"reminderTime": "1٨:00"},  # a non-ASCII digit isn't HH:MM
        {"units": None},
        {"shoeThresholdKm": None},
        {"shoeThresholdKm": 500.0},
    ]
    for change in refused:
        response = _patch_me(database, _claims(sub), change)
        assert (response.status, response.body) == (400, {"error": "bad settings"}), change
    assert _me(database, sub) == saved


def test_she_can_save_and_clear_her_heart_rate_through_patch_me_and_a_bad_pair_is_refused_without_echoing_it(
        backend_db):
    # Threshold and max heart rate are saved as a pair (whole bpm, threshold below max, the database's ranges) and
    # turn on the watch's heart-rate targets; both null clears them back to effort targets.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    before = _me(database, sub)
    assert (before["lthrBpm"], before["maxHrBpm"]) == (None, None)

    saved = _patch_me(database, _claims(sub), {"lthrBpm": 153, "maxHrBpm": 169})
    assert (saved.status, saved.body) == (200, {**before, "lthrBpm": 153, "maxHrBpm": 169})
    assert _me(database, sub) == saved.body
    assert read_heart_rate(database, sub) == {"lthr_bpm": 153, "max_hr_bpm": 169}

    kept = _me(database, sub)
    refused = [
        {"lthrBpm": 157},  # half a pair
        {"maxHrBpm": 187},
        {"lthrBpm": 157, "maxHrBpm": None},
        {"lthrBpm": 99, "maxHrBpm": 187},  # out of range
        {"lthrBpm": 221, "maxHrBpm": 229},
        {"lthrBpm": 157, "maxHrBpm": 119},
        {"lthrBpm": 157, "maxHrBpm": 231},
        {"lthrBpm": 177, "maxHrBpm": 177},  # threshold not below max
        {"lthrBpm": 187, "maxHrBpm": 177},
        {"lthrBpm": 157.0, "maxHrBpm": 187},  # not whole numbers
        {"lthrBpm": True, "maxHrBpm": 187},
        {"lthrBpm": "157", "maxHrBpm": "187"},
        {"units": "mi", "lthrBpm": 157},  # [A1] a good setting with half a pair saves neither
        {"units": "mi", "lthrBpm": 187, "maxHrBpm": 177},
    ]
    for change in refused:
        response = _patch_me(database, _claims(sub), change)
        assert (response.status, response.body) == (400, {"error": "bad settings"}), change
    assert _me(database, sub) == kept

    # [A2] The pair saves alongside another setting in one change.
    both = _patch_me(database, _claims(sub), {"units": "mi", "lthrBpm": 160, "maxHrBpm": 180})
    assert (both.status, both.body) == (200, {**kept, "units": "mi", "lthrBpm": 160, "maxHrBpm": 180})

    cleared = _patch_me(database, _claims(sub), {"lthrBpm": None, "maxHrBpm": None})
    assert (cleared.status, cleared.body["lthrBpm"], cleared.body["maxHrBpm"]) == (200, None, None)
    assert read_heart_rate(database, sub) is None


def test_the_plan_reply_shows_every_day_of_the_plan_with_its_status_and_the_whole_plan_totals(backend_db, monkeypatch):
    # 10:00 on Wed 18 Nov in Melbourne (still the 17th in UTC): today comes from Jas's time zone.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    db.apply_migrations(database)
    sub, plan_id = new_id(), new_id()
    database.batch([user_row(sub)])

    assert handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body == {"state": "none"}

    # A 2-week plan from Mon 16 Nov. Week 2 has no saved name, only its phase.
    database.batch(
        [
            plan_row(plan_id, sub, weeks_total=2),
            plan_week_row(plan_id, 1, title="Ease back in", phase="walk_run"),
            plan_week_row(plan_id, 2, phase="build"),
            workout_row(sub, plan_id, day="2026-11-16", status="completed", title="Walk-run", planned_duration_seconds=1500,
                        actual_duration_seconds=1500, actual_distance_km=2.1, coros_activity_id="a-16"),
            workout_row(sub, plan_id, day="2026-11-16", status="replaced", title="Old run", planned_duration_seconds=900),
            workout_row(sub, plan_id, day="2026-11-17", status="missed", session_type="walk_run", title="Brisk walk",
                        planned_duration_seconds=1200),
            workout_row(sub, plan_id, day="2026-11-18", title="Walk-run", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-20", status="replaced", title="Moved run", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-21", session_type="long_easy_run", title="Long walk-run",
                        planned_duration_seconds=2400),
            workout_row(sub, plan_id, day="2026-11-23", title="Easy run", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-26", title="Easy run", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-29", session_type="long_easy_run", title="Long run", planned_duration_seconds=2700),
        ]
    )

    def days(reply):
        """Each week's seven days as (date, kind, status), Mon to Sun."""
        return [[(d["date"], d["kind"], d["status"]) for d in week["days"]] for week in reply["weeks"]]

    rest = "rest"
    response = handle_request(database, "GET", "/plan", _claims(sub), {"user_id": "someone-else"}, INVITED)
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
        ("2026-11-17", "walk", "missed"),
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
    paused = handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body
    assert (paused["status"], paused["pausedOn"]) == ("paused", "2026-11-18")
    assert [[(d, s) for d, k, s in week if k != rest] for week in days(paused)] == [
        [("2026-11-16", "done"), ("2026-11-17", "missed"), ("2026-11-18", "onhold"), ("2026-11-21", "onhold")],
        [("2026-11-23", "onhold"), ("2026-11-26", "onhold"), ("2026-11-29", "onhold")],
    ]
    assert paused["totals"]["sessionsTotal"] == 7


def _plan_strip(database, sub):
    """Plan's strip fields: each day's dot and what it stands for by date (days without one left out) and each week's ring counts. This
    week (Mon 23 Nov) must have the same dots and ring in the Today reply."""
    today, weeks = _today(database, sub), _plan(database, sub)["weeks"]
    [week] = [week for week in weeks if week["days"][0]["date"] == "2026-11-23"]
    fields = ("date", "dot", "dotFor")
    assert [[day[f] for f in fields] for day in week["days"]] == [[day[f] for f in fields] for day in today["strip"]]
    rings = [(week["workoutsDone"], week["workoutsTotal"]) for week in weeks]
    assert (today["week"]["workoutsDone"], today["week"]["workoutsTotal"]) == rings[weeks.index(week)]
    dots = {day["date"]: day["dot"] and (day["dot"], day["dotFor"]) for week in weeks for day in week["days"]}
    assert list(dots) == [(date(2026, 11, 16) + timedelta(days=n)).isoformat() for n in range(21)]  # every date
    return {day: dot for day, dot in dots.items() if dot}, rings


@pytest.mark.parametrize("workouts, dots, rings", [
    pytest.param(
        lambda sub, plan_id: [
            # Last week: only a done run outside the plan.
            workout_row(sub, None, day="2026-11-19", status="completed", title="Run", actual_duration_seconds=900),
            workout_row(sub, plan_id, day="2026-11-23", status="completed", planned_duration_seconds=1800,
                        actual_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-24", status="missed", planned_duration_seconds=1800),
            strength_workout_row(sub, plan_id, day="2026-11-24", status="skipped"),
            # Two plan runs on today's date: one missed (moved on), one done.
            workout_row(sub, plan_id, day="2026-11-25", status="missed", planned_duration_seconds=1200),
            workout_row(sub, plan_id, day="2026-11-25", status="completed", planned_duration_seconds=1200,
                        actual_duration_seconds=1200),
            workout_row(sub, plan_id, day="2026-11-26", status="skipped", planned_duration_seconds=1800),
            strength_workout_row(sub, plan_id, day="2026-11-27"),  # strength only
            workout_row(sub, None, day="2026-11-28", title="Added run", planned_duration_seconds=1500),  # added run
            # Sun 29 Nov: rest. Next week: one plan run on Tuesday.
            workout_row(sub, plan_id, day="2026-12-01", planned_duration_seconds=1800),
        ],
        {"2026-11-19": ("done", "run"), "2026-11-23": ("done", "run"), "2026-11-25": ("done", "run"),
         "2026-11-27": ("scheduled", "strength"), "2026-11-28": ("scheduled", "run"),
         "2026-12-01": ("scheduled", "run")},
        [(0, 0), (2, 5), (0, 1)],
        id="today's run done",
    ),
    pytest.param(
        lambda sub, plan_id: [
            strength_workout_row(sub, plan_id, day="2026-11-23", status="completed"),  # done strength only
            workout_row(sub, None, day="2026-11-24", status="completed", title="Run", actual_duration_seconds=900),  # one-off
            workout_row(sub, plan_id, day="2026-11-25", planned_duration_seconds=1800),
            # A skipped run gives no dot, so the day's planned strength decides it.
            workout_row(sub, plan_id, day="2026-11-26", status="skipped", planned_duration_seconds=1800),
            strength_workout_row(sub, plan_id, day="2026-11-26", focus="upper_core", title="Upper body and core"),
        ],
        {"2026-11-23": ("done", "strength"), "2026-11-24": ("done", "run"), "2026-11-25": ("today", "run"),
         "2026-11-26": ("scheduled", "strength")},
        [(0, 0), (0, 2), (0, 0)],
        id="today's run still to do",
    ),
])
def test_today_and_plan_give_the_same_week_strip_dots_and_ring_for_every_kind_of_day_and_none_while_paused(
    backend_db, monkeypatch, workouts, dots, rings
):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne. A 3-week plan from Mon 16 Nov: this is week 2.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, weeks_total=3), *workouts(sub, plan_id)])
    # Plan runs only, every one counted (two on one date count twice); outside-the-plan runs stay out.
    assert _plan_strip(database, sub) == (dots, rings)

    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-25' WHERE id = ?", (plan_id,))
    assert _plan_strip(database, sub) == ({}, rings)


def test_the_plan_reply_keeps_a_skipped_run_skipped_and_a_missed_run_missed(backend_db, monkeypatch):
    # 10:00 on Wed 18 Nov in Melbourne: Mon 16 was missed, Tue 17 she skipped as too busy.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    db.apply_migrations(database)
    sub, plan_id = new_id(), new_id()
    database.batch(
        [
            user_row(sub),
            plan_row(plan_id, sub, weeks_total=1),
            workout_row(sub, plan_id, day="2026-11-16", status="missed", title="Easy run", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-17", status="skipped", skip_reason="too-busy", title="Easy run",
                        planned_duration_seconds=1800),
        ]
    )

    reply = handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body
    statuses = {d["date"]: d["status"] for d in reply["weeks"][0]["days"] if d["kind"] != "rest"}
    assert statuses == {"2026-11-16": "missed", "2026-11-17": "skipped"}


def test_a_resumed_plan_that_runs_past_its_planned_weeks_shows_every_moved_run_in_extra_unnamed_weeks(
    backend_db, monkeypatch
):
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    # A 2-week plan from Mon 16 Nov; a resume moved week 2's runs 10 days later (old rows replaced).
    sub, plan_id = seed_user_with_plan(database, weeks_total=2)
    database.batch(
        [
            plan_week_row(plan_id, 1, title="Ease back in"),
            plan_week_row(plan_id, 2, title="Build the base"),
            workout_row(sub, plan_id, day="2026-11-16", status="completed", planned_duration_seconds=1500, actual_duration_seconds=1500),
            workout_row(sub, plan_id, day="2026-11-18", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-23", status="replaced", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-29", status="replaced", planned_duration_seconds=2700),
            workout_row(sub, plan_id, day="2026-12-03", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-12-09", planned_duration_seconds=2700, workout_id=(last_run := new_id())),
        ]
    )

    reply = handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body

    assert [(w["number"], w["title"]) for w in reply["weeks"]] == [
        (1, "Ease back in"), (2, "Build the base"), (3, None), (4, None)
    ]
    run_dates = [d["date"] for w in reply["weeks"] for d in w["days"] if d["kind"] != "rest"]
    assert run_dates == ["2026-11-16", "2026-11-18", "2026-12-03", "2026-12-09"]
    assert (reply["totals"]["sessionsTotal"], reply["totals"]["weeksTotal"]) == (4, 2)

    # On Wed 9 Dec Plan, Today, the run page and the paused card all say week 4 of the 4 weeks Plan shows.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc)))
    assert handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body["currentWeek"] == 4
    assert {k: _today(database, sub)["week"][k] for k in ("number", "total")} == {"number": 4, "total": 4}
    assert _workout(database, sub, last_run).body["week"] == {"number": 4, "total": 4}
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-12-09' WHERE id = ?", (plan_id,))
    assert {k: _today(database, sub)["paused"][k] for k in ("week", "weeksTotal")} == {"week": 4, "weeksTotal": 4}


def test_plan_and_today_show_the_goal_date_and_the_plan_says_when_her_runs_go_past_it(backend_db, monkeypatch):
    # Wednesday 18 Nov in Melbourne; a 2-week plan from Mon 16 Nov with its goal on Sun 29 Nov.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 17, 23, 0, tzinfo=timezone.utc)))
    database = backend_db[0]
    sub, plan_id = seed_user_with_plan(database, weeks_total=2, target_date="2026-11-29")
    late_run = new_id()
    database.batch([
        workout_row(sub, plan_id, day="2026-11-18", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-11-26", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-03", planned_duration_seconds=1800, status="replaced", workout_id=late_run),
    ])

    plan = _plan(database, sub)
    assert (plan["targetDate"], plan["pastTarget"]) == ("2026-11-29", False)
    assert _today(database, sub)["targetDate"] == "2026-11-29"

    # A resume moved a run past the goal: the stored date stays, and the Plan reply says the runs now go past it.
    database.execute("UPDATE workouts SET status = 'planned' WHERE id = ?", (late_run,))
    plan = _plan(database, sub)
    assert (plan["targetDate"], plan["pastTarget"]) == ("2026-11-29", True)

    # Paused, "where you left off" still carries the goal date.
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-18' WHERE id = ?", (plan_id,))
    paused = _today(database, sub)
    assert (paused["state"], paused["targetDate"]) == ("paused", "2026-11-29")


def test_the_plan_reply_clamps_the_current_week_and_weeks_done_to_the_plans_span(backend_db, monkeypatch):
    # [A2] Before the start, week 1 and nothing done; after the last run, the last week and every week done.
    # A plan with no saved weeks has no names; a saved name past weeks_total is ignored; a done run
    # wins over a missed row the same day; a finished plan is no plan.
    database = backend_db[0]
    sub, plan_id = seed_user_with_plan(database, weeks_total=2)
    database.batch(
        [
            plan_week_row(plan_id, 3, title="Stray week"),
            workout_row(sub, plan_id, day="2026-11-17", status="missed", planned_duration_seconds=1800),
            workout_row(sub, plan_id, day="2026-11-17", status="completed", planned_duration_seconds=1800,
                        actual_duration_seconds=1740, actual_distance_km=2.6),
            workout_row(sub, plan_id, day="2026-12-02", planned_duration_seconds=1800),  # week 3, after a resume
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
        reply = handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body
        assert (reply["today"], reply["currentWeek"], reply["totals"]["weeksDone"]) == (
            today, current_week, weeks_done), case
        assert [w["title"] for w in reply["weeks"]] == [None, None, None], case
        tuesday = reply["weeks"][0]["days"][1]
        assert (tuesday["status"], tuesday["distanceKm"]) == ("done", 2.6), case
        assert (reply["totals"]["sessionsDone"], reply["totals"]["minutesDone"]) == (1, 29), case

    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    assert handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body == {"state": "none"}


def _plan_change(database, sub, action, body=None):
    return handle_request(database, "POST", "/plan/" + action, _claims(sub), body, INVITED)


def _pause_state_and_planned_days(database, plan_id):
    return pause_state(database, plan_id), planned_dates(database, plan_id)


def test_she_can_pause_the_real_plan_and_resume_it_from_tomorrow_or_after_10pm_from_the_day_after(
    backend_db, monkeypatch
):
    # Tue 1 Dec in Melbourne (AEDT, UTC+11). 10:00Z is 21:00 there; 11:15Z is 22:15, after the nightly
    # watch update, so a resume then starts the day after tomorrow. Runs from the pause day move by
    # (first day back - pause day); old rows become replaced, so only the moved runs stay planned.
    database = backend_db[0]
    at_9pm = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    at_10_15pm = datetime(2026, 12, 1, 11, 15, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, at_9pm)
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-30", status="completed", actual_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-01", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-03", planned_duration_seconds=1800),
    ])

    # Nothing to resume yet, and a bad pause request changes nothing.
    refused = [
        ("resume an active plan", "resume", None, 409, {"error": "can't resume"}),
        ("no body", "pause", None, 400, {"error": "bad pause"}),
        ("not an object", "pause", ["1week"], 400, {"error": "bad pause"}),
        ("unknown duration", "pause", {"duration": "3weeks"}, 400, {"error": "bad pause"}),
    ]
    for case, action, body, status, error in refused:
        response = _plan_change(database, sub, action, body)
        assert (response.status, response.body) == (status, error), case
    assert _pause_state_and_planned_days(database, plan_id) == (
        ("active", None, None), ["2026-12-01", "2026-12-03"])

    # Until I resume, at 21:00: paused from today with no last day off.
    paused = _plan_change(database, sub, "pause", {"duration": "until-resume"})
    # Each reply says only what changed: the app loads the plan itself with GET /plan.
    assert (paused.status, paused.body) == (200, {"status": "paused", "pausedOn": "2026-12-01"})
    assert _pause_state_and_planned_days(database, plan_id)[0] == ("paused", "2026-12-01", None)
    again = _plan_change(database, sub, "pause", {"duration": "1week"})
    assert (again.status, again.body) == (409, {"error": "can't pause"})

    # Resume at 21:00: back tomorrow, runs move 1 day.
    resumed = _plan_change(database, sub, "resume")
    assert (resumed.status, resumed.body) == (200, {
        "status": "active", "resumedFrom": "2026-12-02", "today": "2026-12-01", "firstPlanDay": "2026-11-16"})
    assert _pause_state_and_planned_days(database, plan_id) == (
        ("active", None, None), ["2026-12-02", "2026-12-04"])

    # 1 week and 2 weeks save the last day off, so the nightly check resumes the plan by itself.
    for duration, last_day_off in [("2weeks", "2026-12-14"), ("1week", "2026-12-07")]:
        response = _plan_change(database, sub, "pause", {"duration": duration})
        assert (response.status, response.body["status"]) == (200, "paused"), duration
        assert _pause_state_and_planned_days(database, plan_id)[0] == ("paused", "2026-12-01", last_day_off), duration
        if duration == "2weeks":  # back to active by hand, to pause again
            database.execute(
                "UPDATE plans SET status = 'active', paused_on = NULL, paused_until = NULL WHERE id = ?", (plan_id,))

    # Resume at 22:15: tonight's watch update has run, so back on Thu 3 Dec; runs move 2 days and
    # nothing is planned for tomorrow.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(at_10_15pm))
    late = _plan_change(database, sub, "resume")
    assert (late.status, late.body) == (200, {
        "status": "active", "resumedFrom": "2026-12-03", "today": "2026-12-01", "firstPlanDay": "2026-11-16"})
    assert _pause_state_and_planned_days(database, plan_id) == (
        ("active", None, None), ["2026-12-04", "2026-12-06"])

    # A plan paused by hand without a pause date can't be resumed from the app; an unverified login gets 403.
    database.execute("UPDATE plans SET status = 'paused', paused_on = NULL WHERE id = ?", (plan_id,))
    assert _plan_change(database, sub, "resume").body == {"error": "can't resume"}
    stranger = handle_request(
        database, "POST", "/plan/resume", _unverified_claims(), None, INVITED)
    assert stranger.status == 403


def test_an_app_resume_names_the_leg_day_it_took_off_beside_a_moved_long_run(backend_db, monkeypatch):
    # Tue 1 Dec, 21:00 Melbourne: back tomorrow, so Tuesday's long run moves a day to Wed 2 and Thursday's easy run to Fri
    # 4, either side of Thursday 3's light leg day. The plan has no upper-body-and-core workout to copy, so the leg day is taken off, and the reply says so.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, status="paused", paused_on="2026-12-01", strength_days_per_week=1),
        workout_row(sub, plan_id, day="2026-12-01", session_type="long_easy_run", planned_duration_seconds=2700),
        workout_row(sub, plan_id, day="2026-12-03", session_type="easy_run", planned_duration_seconds=1800),
        strength_workout_row(sub, plan_id, day="2026-12-03", strength_id="legs-thu",
                             steps_json=LIGHT_LEGS),
    ])

    resumed = _plan_change(database, sub, "resume")

    assert (resumed.status, resumed.body["legDays"]) == (
        200, {"madeUpperCore": [], "removed": ["2026-12-03"], "alreadySent": []})
    assert _strength_statuses(database) == {"legs-thu": "replaced"}


def test_an_app_resume_that_loses_the_race_to_the_nightly_resume_is_refused_and_moves_nothing_again(
    backend_db, monkeypatch
):
    # [Q1] Tue 1 Dec, 22:15 Melbourne: the app read the plan as paused, then the nightly check resumed it from
    # tomorrow before the app saved. The app's resume (from the day after) answers 409 and the runs move once.
    from backend import plan_pause

    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 11, 15, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, status="paused", paused_on="2026-11-28", paused_until="2026-12-01"),
        workout_row(sub, plan_id, day="2026-11-29", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-03", planned_duration_seconds=1800),
    ])
    freeze_plan_read(database, monkeypatch, plan_id)
    plan_pause.resume_plan(database, sub, date(2026, 12, 1), date(2026, 12, 2))  # the nightly resume wins

    response = _plan_change(database, sub, "resume")

    assert (response.status, response.body) == (409, {"error": "can't resume"})
    assert _pause_state_and_planned_days(database, plan_id) == (("active", None, None), ["2026-12-03", "2026-12-07"])
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 1


# [A1] [A2] [A3]
@pytest.mark.parametrize("action, body, status, error", [
    ("pause", {"duration": "1week"}, 409, {"error": "can't pause"}),  # no plan at all
    ("pause", {"duration": ["1week"]}, 400, {"error": "bad pause"}),  # a JSON list is no duration
    ("pause", {"duration": {"weeks": 1}}, 400, {"error": "bad pause"}),  # nor is a JSON object
], ids=["pause without a plan", "list duration", "object duration"])
def test_a_pause_or_resume_with_no_plan_or_a_non_text_duration_is_refused_and_writes_nothing(
    backend_db, monkeypatch, action, body, status, error
):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))

    response = _plan_change(database, sub, action, body)

    assert (response.status, response.body) == (status, error)
    assert database.execute("SELECT id FROM plans") == []


def _feedback_rows(database):
    return database.execute("SELECT workout_id, felt, note FROM feedback ORDER BY workout_id")


def test_saving_how_her_done_run_felt_stores_it_once_shows_her_next_run_and_tags_the_runs_page(
    backend_db, monkeypatch
):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne: today's run is done, the next live run is Friday's.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    stranger, plan_id = new_id(), new_id()
    database.batch(
        [
            user_row(stranger),
            plan_row(plan_id, sub),
            workout_row(sub, plan_id, day="2026-11-25", status="completed", workout_id="done-today",
                        coros_activity_id="act-1", actual_duration_seconds=1800, actual_distance_km=2.5),
            workout_row(sub, plan_id, day="2026-11-24", status="missed", workout_id="missed"),
            workout_row(sub, plan_id, day="2026-11-26", status="replaced", planned_duration_seconds=3600),
            workout_row(sub, None, day="2026-11-26", workout_id="no-plan", planned_duration_seconds=1200),
            workout_row(sub, plan_id, day="2026-11-27", workout_id="friday", title="Tempo run",
                        planned_duration_seconds=1500),
            workout_row(sub, plan_id, day="2026-11-28", title="Long run", planned_duration_seconds=2400),
            workout_row(stranger, None, day="2026-11-25", status="completed", workout_id="theirs",
                        coros_activity_id="act-9"),
        ]
    )

    def post(workout_id, body, claims=None):
        path = "/".join(["", "workouts", workout_id, "feedback"])
        return handle_request(database, "POST", path, claims or _claims(sub), body, INVITED)

    refused = [
        # (case, workout id, body, expected status, expected body)
        ("unknown run", "nope", {"felt": "easy"}, 404, {"error": "not found"}),
        ("another user's run", "theirs", {"felt": "easy"}, 404, {"error": "not found"}),
        ("missed run", "missed", {"felt": "hard"}, 409, {"error": "workout not done"}),
        ("planned run", "friday", {"felt": "hard"}, 409, {"error": "workout not done"}),
        ("unknown rating", "done-today", {"felt": "great"}, 400, {"error": "bad request body"}),
        ("no rating", "done-today", {"note": "tired"}, 400, {"error": "bad request body"}),
        ("note not text", "done-today", {"felt": "easy", "note": 5}, 400, {"error": "bad request body"}),
        ("note too long", "done-today", {"felt": "easy", "note": "x" * 501}, 400, {"error": "bad request body"}),
        ("hurts not true or false", "done-today", {"felt": "easy", "hurts": "yes"}, 400, {"error": "bad request body"}),
        ("not an object", "done-today", ["easy"], 400, {"error": "bad request body"}),
        ("no body", "done-today", None, 400, {"error": "bad request body"}),
    ]
    for case, workout_id, body, status, expected in refused:
        response = post(workout_id, body)
        assert (response.status, response.body) == (status, expected), case
    assert post("done-today", {"felt": "easy"}, _unverified_claims()).status == 403
    assert _feedback_rows(database) == []

    next_up = {"date": "2026-11-27", "title": "Tempo run", "minutes": 25}
    first = post("done-today", {"felt": "just_right"})
    assert (first.status, first.body) == (200, {"effortRating": "moderate", "felt": "just_right", "note": None,
                                                "nextUp": next_up})

    # Saving again overwrites: still one row, now with her note (500 characters is the most allowed).
    note = "Legs heavy on the hill. " + "x" * 476
    second = post("done-today", {"felt": "hard", "note": note})
    assert (second.status, second.body) == (200, {"effortRating": "hard", "felt": "hard", "note": note,
                                                  "nextUp": next_up})
    assert _feedback_rows(database) == [{"workout_id": "done-today", "felt": "hard", "note": note}]

    detail = handle_request(database, "GET", "/activities/done-today", _claims(sub), None, INVITED)
    assert (detail.status, detail.body["felt"]) == (200, "hard")

    # "Something hurts" stays when a save leaves it out (Today, older apps), and goes when she turns it off. Her run's
    # page carries it with her note, to reopen what she saved.
    for body, hurts in (({"felt": "hard", "hurts": True}, True), ({"felt": "easy", "note": "knee"}, True),
                        ({"felt": "easy", "note": "knee", "hurts": False}, False)):
        assert post("done-today", body).status == 200
        page = handle_request(database, "GET", "/activities/done-today", _claims(sub), None, INVITED).body
        assert (page["note"], page["hurts"]) == (body.get("note"), hurts), body


def test_she_rates_a_done_run_on_the_five_step_effort_scale_and_older_apps_sending_three_ratings_keep_working(
    backend_db, monkeypatch, capsys, caplog
):
    caplog.set_level(logging.DEBUG)  # so the check at the end sees every log line, not only warnings
    # Wed 25 Nov in Melbourne: today's run is done, with nothing planned after it.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", status="completed", workout_id="done-today",
                    coros_activity_id="act-1", planned_duration_seconds=1800, actual_duration_seconds=1800,
                    actual_distance_km=3.0),
    ])

    def post(body):
        path = "/".join(["", "workouts", "done-today", "feedback"])
        return handle_request(database, "POST", path, _claims(sub), body, INVITED)

    def stored():
        [workout] = database.execute("SELECT effort_rating FROM workouts WHERE id = 'done-today'")
        [feedback] = database.execute("SELECT felt FROM feedback WHERE workout_id = 'done-today'")
        return workout["effort_rating"], feedback["felt"]

    # A rating outside the five steps, an old rating sent as the new one, or a bad old one beside a good new one.
    for body in ({"effortRating": "great"}, {"effortRating": "easy"}, {"effortRating": "hard", "felt": "great"},
                 {"effortRating": "great", "felt": "hard"}):
        response = post(body)
        assert (response.status, response.body) == (400, {"error": "bad request body"}), body
    assert database.execute("SELECT id FROM feedback") == []

    # The new app sends the five-step rating; the reply and `feedback.felt` carry its nearest old rating too.
    saved = post({"effortRating": "max_effort"})
    assert (saved.status, saved.body) == (200, {"effortRating": "max_effort", "felt": "hard", "note": None,
                                                "nextUp": None})
    assert stored() == ("max_effort", "hard")

    # An older app re-saving the same run (it only knows "hard") to add a note keeps Max Effort; an empty new rating
    # counts as none sent.
    for body in ({"felt": "hard", "note": "windy"}, {"effortRating": None, "felt": "hard", "note": "windy"}):
        resaved = post(body)
        assert (resaved.status, resaved.body) == (200, {"effortRating": "max_effort", "felt": "hard", "note": "windy",
                                                        "nextUp": None}), body
        assert stored() == ("max_effort", "hard"), body

    # A different old rating from an older app maps onto the scale: easy is Light, just right is Moderate.
    for felt, effort_rating in (("easy", "light"), ("just_right", "moderate")):
        reply = post({"felt": felt})
        assert (reply.status, reply.body["effortRating"], reply.body["felt"]) == (200, effort_rating, felt), felt
        assert stored() == (effort_rating, felt)

    # Very Light's nearest old rating is easy. Today and her run's page show both, so older apps still read it.
    assert post({"effortRating": "very_light"}).body["felt"] == "easy"
    assert stored() == ("very_light", "easy")
    result = _today(database, sub)["result"]
    assert (result["effortRating"], result["felt"]) == ("very_light", "easy")
    page = handle_request(database, "GET", "/activities/done-today", _claims(sub), None, INVITED).body
    assert (page["effortRating"], page["felt"]) == ("very_light", "easy")

    # Ratings are health data: saving and reading them prints and logs none.
    printed = capsys.readouterr()
    logged = printed.out + printed.err + caplog.text
    for rating in ("very_light", "max_effort", "just_right", "moderate"):
        assert rating not in logged, rating


def _reschedule(database, sub, workout_id, body):
    return handle_request(database, "POST", f"/workouts/{workout_id}/reschedule", _claims(sub), body, INVITED)


def _live_runs(database, plan_id):
    """The plan's planned and done runs as {date: (id, title, status, adjustment_id)}."""
    rows = database.execute(
        "SELECT id, scheduled_date, title, status, adjustment_id FROM workouts"
        " WHERE plan_id = ? AND status IN ('planned', 'completed')", (plan_id,))
    return {r["scheduled_date"]: (r["id"], r["title"], r["status"], r["adjustment_id"]) for r in rows}


def _reply_day(reply, iso_date):
    return next(d for w in reply["weeks"] for d in w["days"] if d["date"] == iso_date)


def test_she_can_move_or_swap_a_planned_run_within_its_week_from_the_earliest_move_day_and_rule_breaks_save_nothing(
    backend_db, monkeypatch
):
    # Tue 1 Dec in Melbourne (AEDT, UTC+11). 10:00Z is 21:00 there, so the earliest move day is tomorrow (Wed 2);
    # 11:30Z is 22:30, after the nightly watch update, so it's Thu 3. Week Mon 30 Nov - Sun 6 Dec.
    database = backend_db[0]
    at_9pm = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    at_10_30pm = datetime(2026, 12, 1, 11, 30, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, at_9pm)
    plan_id = new_id()
    synced = "Cadence · Easy run · 30 min"
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-30", workout_id="mon", status="completed", session_type="easy_run",
                    planned_duration_seconds=1800, actual_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-01", workout_id="tue", title="Easy run", session_type="easy_run",
                    planned_duration_seconds=1800, coros_name=synced),
        workout_row(sub, plan_id, day="2026-12-03", workout_id="thu", title="Easy run", session_type="easy_run",
                    planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-05", workout_id="sat", title="Long run",
                    session_type="long_easy_run", planned_duration_seconds=2700),
    ])

    # A move to a rest day: the old row is replaced by a planned copy on the new date, under one app adjustment.
    moved = _reschedule(database, sub, "sat", {"date": "2026-12-06"})
    assert moved.status == 200
    assert moved.body == {"watchUpdate": "tonight", "stillOnWatch": None}  # the app reloads the plan itself
    runs = _live_runs(database, plan_id)
    assert sorted(runs) == ["2026-11-30", "2026-12-01", "2026-12-03", "2026-12-06"]
    sun_id, sun_title, sun_status, adjustment_id = runs["2026-12-06"]
    assert (sun_title, sun_status) == ("Long run", "planned")
    assert database.execute("SELECT status FROM workouts WHERE id = 'sat'")[0]["status"] == "replaced"
    [adjustment] = database.execute("SELECT source, kind, used_ai FROM adjustments WHERE id = ?", (adjustment_id,))
    assert (adjustment["source"], adjustment["kind"], adjustment["used_ai"]) == ("app_edit", "reschedule", 0)
    plan = _plan(database, sub)
    assert (_reply_day(plan, "2026-12-06")["id"], _reply_day(plan, "2026-12-05")["id"]) == (sun_id, None)
    assert _reply_day(plan, "2026-12-05")["kind"] == "rest"

    # A retry with the old id finds nothing to move.
    assert _reschedule(database, sub, "sat", {"date": "2026-12-06"}).status == 404

    # A drop on another planned run's day swaps the two.
    swapped = _reschedule(database, sub, "thu", {"date": "2026-12-06"})
    assert swapped.status == 200
    runs = _live_runs(database, plan_id)
    assert sorted(runs) == ["2026-11-30", "2026-12-01", "2026-12-03", "2026-12-06"]
    assert (runs["2026-12-03"][1], runs["2026-12-06"][1]) == ("Long run", "Easy run")
    assert {runs["2026-12-03"][2], runs["2026-12-06"][2]} == {"planned"}
    assert len(database.execute("SELECT id FROM adjustments")) == 2
    long_id = runs["2026-12-03"][0]

    def saved():
        return (_live_runs(database, plan_id), len(database.execute("SELECT id FROM adjustments")))

    before = saved()
    refused = [
        # (what's wrong, workout id, body, expected status, expected body or None)
        ("three run days in a row (Mon done, Tue, Wed)", long_id, {"date": "2026-12-02"}, 409,
         {"error": "breaks the week's rules", "rule": "three_in_a_row"}),
        ("a done run", "mon", {"date": "2026-12-02"}, 409, {"error": "can't move this run"}),
        ("a target of today", long_id, {"date": "2026-12-01"}, 409, {"error": "can't move this run"}),
        ("another plan week", long_id, {"date": "2026-12-08"}, 409, {"error": "can't move this run"}),
        ("a target holding a done run", "tue", {"date": "2026-11-30"}, 409, {"error": "can't move this run"}),
        ("a swap that puts a run on today", "tue", {"date": "2026-12-03"}, 409, {"error": "can't move this run"}),
        ("not a date", long_id, {"date": "next friday"}, 400, None),
        ("no body", long_id, None, 400, None),
        ("an unknown run", "no-such-run", {"date": "2026-12-02"}, 404, None),
    ]
    for case, workout_id, body, status, error in refused:
        response = _reschedule(database, sub, workout_id, body)
        assert response.status == status, case
        if error is not None:
            assert response.body == error, case
        assert "next friday" not in json.dumps(response.body), case
    assert saved() == before

    # At 22:30 tonight's watch update has run: tomorrow is refused, and moving today's synced run says the
    # watch still shows it today.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(at_10_30pm))
    late_tomorrow = _reschedule(database, sub, "tue", {"date": "2026-12-02"})
    assert (late_tomorrow.status, late_tomorrow.body) == (409, {"error": "can't move this run"})
    late = _reschedule(database, sub, "tue", {"date": "2026-12-04"})
    assert late.status == 200
    assert late.body == {"watchUpdate": "tomorrow_night", "stillOnWatch": "2026-12-01"}
    assert sorted(_live_runs(database, plan_id)) == ["2026-11-30", "2026-12-03", "2026-12-04", "2026-12-06"]

    # A paused plan can't be edited.
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-12-01' WHERE id = ?", (plan_id,))
    paused_before = saved()
    paused = _reschedule(database, sub, long_id, {"date": "2026-12-05"})
    assert (paused.status, paused.body) == (409, {"error": "can't move this run"})
    assert saved() == paused_before


def test_a_move_whose_run_the_nightly_check_saves_meanwhile_saves_nothing_and_a_lost_turso_reply_is_checked(
    backend_db, monkeypatch
):
    # 21:00 Tue 1 Dec in Melbourne: the earliest move day is Wed 2. Thu and Sat are planned.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-12-03", workout_id="thu", session_type="easy_run"),
        workout_row(sub, plan_id, day="2026-12-05", workout_id="sat", session_type="easy_run"),
    ])
    real_batch = database.batch

    def saved():
        return (_live_runs(database, plan_id), database.execute("SELECT id FROM adjustments"))

    # The nightly check saves a run done just before the move's save runs: a move and a swap save nothing.
    for case, flipped, body in [("a move", "thu", {"date": "2026-12-04"}), ("a swap", "sat", {"date": "2026-12-03"})]:
        before = saved()

        def batch_after_the_nightly_save(statements, flipped=flipped):
            real_batch([("UPDATE workouts SET status = 'completed' WHERE id = ?", (flipped,))])
            real_batch(statements)

        monkeypatch.setattr(database, "batch", batch_after_the_nightly_save)
        response = _reschedule(database, sub, flipped, body)
        assert (response.status, response.body) == (409, {"error": "run changed"}), case
        monkeypatch.setattr(database, "batch", real_batch)
        database.execute("UPDATE workouts SET status = 'planned' WHERE id = ?", (flipped,))
        assert saved() == before, case

    # Turso unreachable before the save: the error goes up (the handler's 503) and nothing is saved.
    def unreachable(statements):
        raise db.TursoError("Turso unreachable")

    before = saved()
    monkeypatch.setattr(database, "batch", unreachable)
    with pytest.raises(db.TursoError):
        _reschedule(database, sub, "thu", {"date": "2026-12-04"})
    assert saved() == before

    # The save committed but its reply was lost: the move is found and confirmed.
    def committed_then_lost(statements):
        real_batch(statements)
        raise db.TursoError("Turso unreachable")

    monkeypatch.setattr(database, "batch", committed_then_lost)
    moved = _reschedule(database, sub, "thu", {"date": "2026-12-04"})
    assert moved.status == 200
    assert sorted(_live_runs(database, plan_id)) == ["2026-12-04", "2026-12-05"]


def test_a_move_of_a_run_she_cant_move_or_that_breaks_the_weeks_rules_saves_nothing(
    backend_db, monkeypatch
):
    # Tue 1 Dec at 21:00 Melbourne: the earliest move day is Wed 2. Week 3 is Mon 30 Nov - Sun 6 Dec.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    # [A5] No plan: the Plan reply has no earliest move day.
    assert handle_request(database, "GET", "/plan", _claims(sub), None, INVITED).body == {"state": "none"}
    plan_id, stranger, stranger_plan = new_id(), new_id(), new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-30", workout_id="stale-mon"),  # still planned, before today
        workout_row(sub, plan_id, day="2026-12-01", workout_id="skipped-tue", status="skipped"),
        workout_row(sub, plan_id, day="2026-12-02", workout_id="wed", coros_name="Cadence · Easy run · 30 min"),
        workout_row(sub, plan_id, day="2026-12-03", workout_id="missed-thu", status="missed"),
        workout_row(sub, plan_id, day="2026-12-05", workout_id="skipped-sat", status="skipped"),
        workout_row(sub, plan_id, day="2026-12-06", workout_id="sun"),
        workout_row(sub, plan_id, day="2026-12-07", workout_id="mon2"),
        workout_row(sub, plan_id, day="2026-12-10", workout_id="thu2"),
        user_row(stranger),
        plan_row(stranger_plan, stranger),
        workout_row(stranger, stranger_plan, day="2026-12-09", workout_id="theirs"),
    ])

    def saved():
        rows = database.execute("SELECT id, scheduled_date, status FROM workouts ORDER BY id")
        return [tuple(r.values()) for r in rows], database.execute("SELECT id FROM adjustments")

    before = saved()
    cant_move = {"error": "can't move this run"}
    cases = [
        # [A3] (what's wrong, workout id, new date, expected status, expected body)
        ("a planned run dated before today", "stale-mon", "2026-12-04", 409, cant_move),
        ("a skipped run", "skipped-tue", "2026-12-04", 409, cant_move),
        ("a missed run", "missed-thu", "2026-12-04", 409, cant_move),
        ("a target holding a missed run", "wed", "2026-12-03", 409, cant_move),
        ("a target holding a skipped run", "wed", "2026-12-05", 409, cant_move),
        ("another user's run", "theirs", "2026-12-11", 404, {"error": "not found"}),
        ("a date that doesn't exist", "wed", "2026-02-30", 400, {"error": "bad date"}),
        ("a date with non-ASCII digits", "wed", "２０２６-12-04", 400, {"error": "bad date"}),
        ("three in a row across the Monday edge (Sun 6, Mon 7, Tue 8)", "thu2", "2026-12-08", 409,
         {"error": "breaks the week's rules", "rule": "three_in_a_row"}),
        ("the same date: a no-op", "wed", "2026-12-02", 200, {"stillOnWatch": None}),
    ]
    for case, workout_id, new_date, status, body in cases:
        response = _reschedule(database, sub, workout_id, {"date": new_date})
        assert response.status == status, case
        if status != 200:
            assert response.body == body, case
        assert saved() == before, case

    # [A6] At 22:30 tonight's watch update has run: moving tomorrow's synced run says the watch still shows it
    # tomorrow. The copy carries no COROS name, so the nightly sync puts it on the watch.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 1, 11, 30, tzinfo=timezone.utc)))
    late = _reschedule(database, sub, "wed", {"date": "2026-12-04"})
    assert late.status == 200
    assert late.body == {"watchUpdate": "tomorrow_night", "stillOnWatch": "2026-12-02"}
    [copy] = database.execute("SELECT scheduled_date, status, coros_name FROM workouts WHERE adjustment_id IS NOT NULL")
    assert copy == {"scheduled_date": "2026-12-04", "status": "planned", "coros_name": None}

    # [A5] The Plan reply carries the earliest move day; a resume starts on that same day.
    assert _plan(database, sub)["earliestChangeDate"] == "2026-12-03"
    _plan_change(database, sub, "pause", {"duration": "until-resume"})
    assert _plan_change(database, sub, "resume").body["resumedFrom"] == "2026-12-03"


def test_a_run_moved_onto_a_weeks_first_or_last_day_next_to_two_runs_past_its_edge_is_refused(
    backend_db, monkeypatch
):
    # [A4] Tue 1 Dec at 21:00 Melbourne. Week 4 is Mon 7 - Sun 13. Next week has runs on Mon 14 and Tue 15, and
    # week 6 (Mon 21 - Sun 27) follows week 5's Sat 19 and Sun 20 runs. Moving Thu 10 onto Sun 13, or Thu 24 onto
    # Mon 21, makes three run days in a row with two runs past the week's edge.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)] + [
        workout_row(sub, plan_id, day=f"2026-12-{day}", workout_id=f"dec-{day}") for day in (10, 14, 15, 19, 20, 24)])
    before = _live_runs(database, plan_id)

    for case, workout_id, new_date in [("onto a Sunday", "dec-10", "2026-12-13"),
                                       ("onto a Monday", "dec-24", "2026-12-21")]:
        response = _reschedule(database, sub, workout_id, {"date": new_date})
        assert (response.status, response.body) == (
            409, {"error": "breaks the week's rules", "rule": "three_in_a_row"}), case
        assert _live_runs(database, plan_id) == before, case


def test_plan_and_today_show_a_strength_days_title_and_exercises_and_she_can_skip_it_like_a_run(
    backend_db, monkeypatch
):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne. A leg day with its coach-written GM2 workout today,
    # and an upper-body/core day on Fri 27 the coach hasn't written yet.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    leg_workout = sample_strength_workout()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=2),
        workout_row(sub, plan_id, day="2026-11-23", workout_id="mon", planned_duration_seconds=1800),
        strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="legs-today",
                             steps_json=json.dumps(leg_workout)),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="upper-fri", focus="upper_core",
                             title="Upper body and core"),
    ])
    leg_exercises = ["Jumping Jack", "Barbell Back Squat", "Single-Arm Romanian Deadlift", "Plank"]

    plan = _plan(database, sub)
    today_strength = _reply_day(plan, "2026-11-25")["strength"]
    assert (today_strength["id"], today_strength["title"], today_strength["status"]) == (
        "legs-today", "Legs and glutes", "today")
    assert [exercise["title"] for exercise in today_strength["exercises"]] == leg_exercises
    friday = _reply_day(plan, "2026-11-27")["strength"]
    assert (friday["id"], friday["title"], friday["status"], friday["exercises"]) == (
        "upper-fri", "Upper body and core", "upcoming", [])
    assert _reply_day(plan, "2026-11-26")["strength"] is None  # a rest day has no strength
    assert _reply_day(plan, "2026-11-23")["kind"] == "run"  # runs are unchanged
    assert plan["totals"]["sessionsTotal"] == 1  # the run totals stay runs only

    today = _today(database, sub)
    assert (today["strength"]["id"], today["strength"]["title"]) == ("legs-today", "Legs and glutes")
    assert [exercise["title"] for exercise in today["strength"]["exercises"]] == leg_exercises
    # Strength days have dots too: today's and Friday's. Monday's run is past and still planned: none.
    assert [day["dot"] for day in today["strip"]] == [None, None, "today", None, "scheduled", None, None]

    # Skipping works like a run's skip: saved with its reason, Plan shows it skipped and Today no longer shows it.
    assert _skip(database, "legs-today", {"reason": "too-busy"}, _claims(sub)).status == 200
    [row] = database.execute("SELECT status, skip_reason FROM workouts WHERE type = 'strength' AND id = 'legs-today'")
    assert (row["status"], row["skip_reason"]) == ("skipped", "too-busy")  # the nightly check reads it
    assert _reply_day(_plan(database, sub), "2026-11-25")["strength"]["status"] == "skipped"
    today = _today(database, sub)
    assert today["strength"] is None
    assert [day["dot"] for day in today["strip"]] == [None, None, None, None, "scheduled", None, None]  # now a rest day


def test_a_strength_day_opens_with_its_exercises_and_says_what_she_can_still_do(backend_db, monkeypatch):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne, in week 2 of the plan.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    leg_workout = sample_strength_workout()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=2),
        strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="today", steps_json=json.dumps(leg_workout),
                             session_minutes=45),
        strength_workout_row(sub, plan_id, day="2026-11-24", strength_id="yesterday"),
        strength_workout_row(sub, plan_id, day="2026-11-17", strength_id="too-old"),
        strength_workout_row(sub, plan_id, day="2026-12-02", strength_id="next-week"),
        strength_workout_row(sub, plan_id, day="2026-11-23", strength_id="done", status="completed"),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="skipped", status="skipped"),
        strength_workout_row(sub, plan_id, day="2026-11-28", strength_id="replaced", status="replaced"),
        user_row("someone-else"),
        plan_row(stranger_plan, "someone-else"),
        strength_workout_row("someone-else", stranger_plan, day="2026-11-25", strength_id="theirs"),
    ])

    def detail(strength_id):
        return _workout(database, sub, strength_id)

    body = detail("today").body
    assert body.pop("week")["number"] == 2
    assert body == {
        "id": "today", "title": "Legs and glutes", "status": "today", "exercises": leg_workout["exercises"],
        "date": "2026-11-25", "minutes": 45, "why": "Keeps her legs strong for running.",
        "canSkip": True, "canMarkDone": True, "results": None,
    }

    # A done day shows what she lifted, as the nightly check saved it from the GM2 (exercise and set order kept).
    database.execute("UPDATE workouts SET actual_duration_seconds = 1920, strength_volume_raw = 196 WHERE id = 'done'")
    save_sets(database, sub, "done", "2026-11-23", [
        (1, 1, 202, "Barbell Back Squat", 10, 8, 8, 64),
        (0, 0, 201, "Jumping Jack", 20, None, 0, 0),
        (1, 0, 202, "Barbell Back Squat", 10, 10, 8, 80),
    ])
    assert detail("done").body["results"] == {
        "minutes": 32, "volumeKg": 196, "calories": None, "exercises": [
            {"id": 201, "title": "Jumping Jack", "scores": None,
             "sets": [{"targetReps": 20, "reps": None, "weightKg": 0, "maxHeartRate": None}]},
            {"id": 202, "title": "Barbell Back Squat", "scores": None, "sets": [
                {"targetReps": 10, "reps": 10, "weightKg": 8, "maxHeartRate": None},
                {"targetReps": 10, "reps": 8, "weightKg": 8, "maxHeartRate": None}]},
        ],
    }

    def offers(strength_id):
        reply = detail(strength_id).body
        return reply["status"], reply["canSkip"], reply["canMarkDone"]

    assert detail("next-week").body["week"]["number"] == 3
    assert {day: offers(day) for day in ("yesterday", "too-old", "next-week", "done", "skipped")} == {
        "yesterday": ("past", False, True),
        "too-old": ("past", False, False),
        "next-week": ("upcoming", True, False),
        "done": ("done", False, False),
        "skipped": ("skipped", False, False),
    }
    assert [detail(day).status for day in ("replaced", "theirs", "no-such-day")] == [404, 404, 404]

    # Paused: the day is on hold and neither can be done.
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-25' WHERE id = ?", (plan_id,))
    assert offers("today") == ("onhold", False, False)


@pytest.mark.parametrize("entry, line", [
    ({"reason": "step_weight", "weightKg": 5.5, "reps": None}, "Up to 5.5 kg: you hit every rep last time."),
    ({"reason": "step_reps", "weightKg": 8, "reps": 12}, "Up to 12 reps: you hit every rep last time."),
    ({"reason": "raised", "weightKg": 5.5, "reps": None}, "5.5 kg: where you finished last time."),
    ({"reason": "lowered", "weightKg": 4, "reps": None}, "4 kg: the weight you dropped to last time."),
    ({"reason": "held_missed", "weightKg": 8, "reps": None}, "Same again: a few reps short last time."),
    ({"reason": "down", "weightKg": 4.5, "reps": None}, "Down to 4.5 kg: reps were short twice in a row."),
    ({"reason": "held_easy", "weightKg": 8, "reps": None}, "Same weight: an easier few days."),
    ({"reason": "after_break", "weightKg": 4.5, "reps": None}, "Down to 4.5 kg: easing back in after a break."),
    ({"reason": "first_time", "weightKg": 8, "reps": None}, None),
    ({"reason": "unreadable", "weightKg": 8, "reps": None}, None),
])
def test_an_upcoming_strength_day_says_why_each_exercises_weight_or_reps_changed(backend_db, monkeypatch, entry, line):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne; the leg day is tomorrow, with the nightly step's reason
    # saved for its Barbell Back Squat (202). A day with no saved reason says nothing.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=2),
        strength_workout_row(sub, plan_id, day="2026-11-26", strength_id="tomorrow",
                             steps_json=json.dumps(sample_strength_workout())),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="no-reason",
                             steps_json=json.dumps(sample_strength_workout())),
    ])
    held = entry["reason"] == "held_easy"
    database.execute("UPDATE workouts SET strength_progress_json = ? WHERE id = 'tomorrow'",
                     (json.dumps({"held": held, "exercises": {"202": entry}}),))

    reply = _workout(database, sub, "tomorrow")
    assert reply.status == 200
    assert (reply.body.get("progress") or {}) == ({"202": line} if line else {})
    assert not _workout(database, sub, "no-reason").body.get("progress")

    # [A5] Once the GM2's results are in, the page shows what she lifted, not why the plan changed.
    save_sets(database, sub, "tomorrow", "2026-11-26", [(1, 0, 202, "Barbell Back Squat", 10, 10, 8, 80)])
    done = _workout(database, sub, "tomorrow").body
    assert done["results"] and "progress" not in done


def test_an_exercises_page_shows_her_own_history_of_it_and_any_other_exercise_or_id_is_not_found(
    backend_db, monkeypatch
):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    database.batch([plan_row(plan_id, sub, strength_days_per_week=2), user_row("someone-else"),
                    plan_row(stranger_plan, "someone-else")])
    # Her two Seated Row sessions (an uncounted warm-up set in the second), and someone else's heavier ones.
    first = save_session(database, sub, plan_id, "2026-11-23", [(0, 0, 202, "Seated Row", 10, 10, 4, 40)], 40)
    second = save_session(database, sub, plan_id, "2026-11-30", [
        (0, 0, 202, "Seated Row", 10, None, 0, 0), (0, 1, 202, "Seated Row", 10, 12, 5, 60)], 60)
    save_session(database, "someone-else", stranger_plan, "2026-11-30", [(0, 0, 202, "Seated Row", 10, 10, 30, 300)])
    save_session(database, "someone-else", stranger_plan, "2026-11-29", [(0, 0, 777, "Cable Fly", 10, 10, 9, 90)])

    def exercise(exercise_id):
        return handle_request(database, "GET", f"/strength/exercises/{exercise_id}", _claims(sub), None, INVITED)

    reply = exercise(202)
    assert reply.status == 200
    assert reply.body == {
        "id": 202, "title": "Seated Row",
        "best": {"weightKg": 5, "reps": 12, "date": "2026-11-30"},
        "points": [{"date": "2026-11-23", "weightKg": 4, "reps": 10}, {"date": "2026-11-30", "weightKg": 5, "reps": 12}],
        "recent": [
            {"workoutId": second, "date": "2026-11-30",
             "sets": [{"reps": None, "weightKg": 0}, {"reps": 12, "weightKg": 5}]},
            {"workoutId": first, "date": "2026-11-23", "sets": [{"reps": 10, "weightKg": 4}]},
        ],
        "sessionsNeeded": 1,
    }
    # Someone else's exercise, one she's never done and ids that aren't a positive whole number: not found, unechoed.
    # [A1] a whole number too big for the database is still an exercise she's never done
    for exercise_id in (777, 999, "abc", 0, -202, "2.5", "9" * 20):
        missing = exercise(exercise_id)
        assert (missing.status, missing.body) == (404, {"error": "not found"}), exercise_id


def _mark_done(database, sub, workout_id):
    return handle_request(database, "POST", f"/workouts/{workout_id}/done", _claims(sub), None, INVITED)


def _strength_status(database, strength_id):
    [row] = database.execute("SELECT status FROM workouts WHERE type = 'strength' AND id = ?", (strength_id,))
    return row["status"]


def test_she_can_mark_a_strength_day_done_today_or_in_the_past_week_and_other_days_are_refused(
    backend_db, monkeypatch
):
    # 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne. Her planned strength day today, or one from the
    # past 7 days, can be marked done (a retry is safe); Today and Plan then show it done. A future, skipped or
    # older day is refused (409); a run, an unknown id or someone else's day is 404. Refusals write nothing.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    database.batch([
        user_row("someone-else"),
        plan_row(stranger_plan, "someone-else"),
        plan_row(plan_id, sub, strength_days_per_week=3),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="run-today", planned_duration_seconds=1800),
        strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="legs-today",
                             steps_json=json.dumps(sample_strength_workout())),
        strength_workout_row(sub, plan_id, day="2026-11-20", strength_id="upper-last-week", focus="upper_core",
                             title="Upper body and core"),
        strength_workout_row(sub, plan_id, day="2026-11-17", strength_id="too-old"),
        strength_workout_row(sub, plan_id, day="2026-11-18", strength_id="exactly-a-week-ago"),
        strength_workout_row(sub, plan_id, day="2026-11-26", strength_id="replaced", status="replaced"),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="future", focus="upper_core",
                             title="Upper body and core"),
        strength_workout_row(sub, plan_id, day="2026-11-23", strength_id="skipped", status="skipped"),
        strength_workout_row("someone-else", stranger_plan, day="2026-11-25", strength_id="theirs"),
    ])

    response = _mark_done(database, sub, "legs-today")
    assert response.status == 200
    assert (response.body["id"], response.body["status"]) == ("legs-today", "done")
    assert _strength_status(database, "legs-today") == "completed"
    today = _today(database, sub)
    assert today["strength"]["status"] == "done"
    assert today["strip"][2]["dot"] == "today"  # her run is still to do
    assert _reply_day(_plan(database, sub), "2026-11-25")["strength"]["status"] == "done"

    # The same tap again (a retry) is fine.
    assert (_mark_done(database, sub, "legs-today").status, _strength_status(database, "legs-today")) == (
        200, "completed")

    # A day from the past week shows done on Plan; an unmarked older one stays greyed out as past.
    assert _mark_done(database, sub, "upper-last-week").status == 200
    plan = _plan(database, sub)
    assert _reply_day(plan, "2026-11-20")["strength"]["status"] == "done"
    assert _reply_day(plan, "2026-11-17")["strength"]["status"] == "past"
    # Plan offers Mark done only on an unmarked past day inside the week.
    assert {day: _reply_day(plan, day)["strength"]["canMarkDone"] for day in (
        "2026-11-17", "2026-11-18", "2026-11-20", "2026-11-25", "2026-11-27")} == {
        "2026-11-17": False, "2026-11-18": True, "2026-11-20": False, "2026-11-25": False, "2026-11-27": False}

    for case, workout_id, status in [
        ("exactly 7 days back", "exactly-a-week-ago", 200),
        ("older than 7 days", "too-old", 409),
        ("a replaced day", "replaced", 404),
        ("a future day", "future", 409),
        ("a skipped day", "skipped", 409),
        ("a run", "run-today", 404),
        ("another user's day", "theirs", 404),
        ("an unknown id", "no-such-day", 404),
    ]:
        assert _mark_done(database, sub, workout_id).status == status, case
    assert [_strength_status(database, s) for s in ("too-old", "future", "skipped", "theirs", "replaced")] == [
        "planned", "planned", "skipped", "planned", "replaced"]
    [run] = database.execute("SELECT status FROM workouts WHERE id = 'run-today'")
    assert run["status"] == "planned"

    # A paused plan's strength days can't be marked done either.
    database.batch([strength_workout_row(sub, plan_id, day="2026-11-24", strength_id="yesterday")])
    database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))
    assert _mark_done(database, sub, "yesterday").status == 409
    assert _strength_status(database, "yesterday") == "planned"
    assert _reply_day(_plan(database, sub), "2026-11-24")["strength"]["canMarkDone"] is False


def test_a_run_moved_next_to_a_saved_leg_strength_day_is_refused_and_saves_nothing(backend_db, monkeypatch):
    # Tue 1 Dec at 21:00 Melbourne: the earliest move day is Wed 2. Week Mon 30 Nov - Sun 6 Dec has one run
    # (Wed 2) and a full-size leg day on Fri 4: the day before and after it are off limits for a run.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=1),
        workout_row(sub, plan_id, day="2026-12-02", workout_id="wed", session_type="easy_run",
                    planned_duration_seconds=1800),
        strength_workout_row(sub, plan_id, day="2026-12-04", strength_id="legs-fri",
                             steps_json=FULL_LEGS),
    ])
    before = _live_runs(database, plan_id)

    for case, new_date in [("the day before the leg day", "2026-12-03"), ("the day after it", "2026-12-05")]:
        response = _reschedule(database, sub, "wed", {"date": new_date})
        assert (response.status, response.body.get("rule")) == (409, "strength_next_to_run"), case
        assert _live_runs(database, plan_id) == before, case

    # Two days clear of the leg day is fine.
    assert _reschedule(database, sub, "wed", {"date": "2026-12-06"}).status == 200
    # Once the leg day is light, the easy run may go the day after it.
    database.execute("UPDATE workouts SET steps_json = ? WHERE id = 'legs-fri'",
                     (LIGHT_LEGS,))
    [moved] = database.execute("SELECT id FROM workouts WHERE type = 'run' AND status = 'planned'")
    assert _reschedule(database, sub, moved["id"], {"date": "2026-12-05"}).status == 200


def _strength_statuses(database):
    return {r["id"]: r["status"] for r in database.execute("SELECT id, status FROM workouts WHERE type = 'strength'")}


def test_only_her_planned_strength_day_from_today_on_an_active_plan_can_be_skipped_and_refusals_save_nothing(
    backend_db, monkeypatch
):
    # [A3] 14:30 UTC on Tue 24 Nov is Wed 25 Nov in Melbourne.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id, stranger_plan = new_id(), new_id()
    database.batch([
        user_row("someone-else"),
        plan_row(stranger_plan, "someone-else"),
        plan_row(plan_id, sub, strength_days_per_week=2),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="fri"),
        strength_workout_row(sub, plan_id, day="2026-11-29", strength_id="sun", focus="upper_core",
                             title="Upper body and core"),
        strength_workout_row(sub, plan_id, day="2026-11-24", strength_id="past"),
        strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="done", status="completed"),
        strength_workout_row(sub, plan_id, day="2026-11-26", strength_id="replaced", status="replaced"),
        strength_workout_row("someone-else", stranger_plan, day="2026-11-27", strength_id="theirs"),
    ])
    jas = _claims(sub)

    response = _skip(database, "fri", {"reason": "too-busy"}, jas)
    assert (response.status, response.body["id"], response.body["status"]) == (200, "fri", "skipped")
    assert _skip(database, "fri", {"reason": "too-busy"}, jas).status == 200  # a retry is safe

    refused = [
        ("a reason outside the list", "sun", {"reason": "rainy"}, 400),
        ("a past day", "past", {"reason": "too-busy"}, 409),
        ("a done strength day", "done", {"reason": "too-busy"}, 409),
        ("a replaced strength day", "replaced", {"reason": "too-busy"}, 404),
        ("another user's strength day", "theirs", {"reason": "too-busy"}, 404),
        ("no such strength day", "no-such-id", {"reason": "too-busy"}, 404),
    ]
    before = _strength_statuses(database)
    for case, strength_id, body, status in refused:
        assert _skip(database, strength_id, body, jas).status == status, case
    # A paused plan's strength day can't be skipped either.
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-25' WHERE id = ?", (plan_id,))
    assert _skip(database, "sun", {"reason": "too-busy"}, jas).status == 409
    assert _strength_statuses(database) == before


def test_a_strength_day_done_between_the_read_and_the_save_refuses_a_skip_or_mark_done_and_keeps_its_status(
    backend_db, monkeypatch
):
    # Two taps (or the nightly check) at once: the read still saw it planned, so only the save can refuse.
    from backend import strength_days

    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, strength_days_per_week=1),
                    strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="legs-today")])
    planned_row = strength_days.read_her_strength_day(database, sub, "legs-today")
    monkeypatch.setattr(strength_days, "read_her_strength_day", lambda *args: planned_row)

    database.execute("UPDATE workouts SET status = 'completed' WHERE type = 'strength' AND id = 'legs-today'")
    assert _skip(database, "legs-today", {"reason": "too-busy"}, _claims(sub)).status == 409
    assert _strength_status(database, "legs-today") == "completed"

    database.execute("UPDATE workouts SET status = 'skipped' WHERE type = 'strength' AND id = 'legs-today'")
    assert _mark_done(database, sub, "legs-today").status == 409
    assert _strength_status(database, "legs-today") == "skipped"


def test_a_paused_plans_strength_days_are_on_hold_on_plan_and_off_today_and_a_done_one_shows_done(
    backend_db, monkeypatch
):
    # [A2] Wed 25 Nov in Melbourne: a done leg day today, an upper-body/core day on Fri 27.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=2),
        strength_workout_row(sub, plan_id, day="2026-11-25", strength_id="today", status="completed"),
        strength_workout_row(sub, plan_id, day="2026-11-27", strength_id="fri", focus="upper_core",
                             title="Upper body and core"),
        strength_workout_row(sub, plan_id, day="2026-11-23", strength_id="gone"),
    ])

    today = _today(database, sub)
    assert (today["strength"]["id"], today["strength"]["status"]) == ("today", "done")
    assert today["strip"][2]["dot"] == "done"
    assert _reply_day(_plan(database, sub), "2026-11-25")["strength"]["status"] == "done"
    # A day gone by that's still planned is `past` (muted), never `upcoming`: nothing marks strength done yet.
    assert _reply_day(_plan(database, sub), "2026-11-23")["strength"]["status"] == "past"
    assert _reply_day(_plan(database, sub), "2026-11-27")["strength"]["status"] == "upcoming"

    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-26' WHERE id = ?", (plan_id,))
    assert _reply_day(_plan(database, sub), "2026-11-27")["strength"]["status"] == "onhold"
    assert _today(database, sub).get("strength") is None


def test_a_run_moved_onto_any_saved_strength_day_is_refused_but_a_skipped_leg_day_or_an_upper_core_day_next_door_is_fine(
    backend_db, monkeypatch
):
    # [A4] Tue 1 Dec at 21:00 Melbourne: the earliest move day is Wed 2. Week Mon 30 Nov - Sun 6 Dec: one run
    # (Wed 2), an upper-body/core day on Fri 4 and a skipped leg day on Sun 6.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, strength_days_per_week=2),
        workout_row(sub, plan_id, day="2026-12-02", workout_id="wed", session_type="easy_run",
                    planned_duration_seconds=1800),
        strength_workout_row(sub, plan_id, day="2026-12-04", strength_id="upper-fri", focus="upper_core",
                             title="Upper body and core"),
        strength_workout_row(sub, plan_id, day="2026-12-06", strength_id="legs-sun", status="skipped"),
    ])
    before = _live_runs(database, plan_id)

    response = _reschedule(database, sub, "wed", {"date": "2026-12-04"})
    assert (response.status, response.body.get("rule")) == (409, "one_per_date")
    assert _live_runs(database, plan_id) == before

    assert _reschedule(database, sub, "wed", {"date": "2026-12-05"}).status == 200  # next to upper/core, by a skipped leg day


def _add_run(database, sub, body):
    return handle_request(database, "POST", "/workouts", _claims(sub), body, INVITED)


def _plan(database, sub):
    response = handle_request(database, "GET", "/plan", _claims(sub), None, INVITED)
    assert response.status == 200
    return response.body


def _plan_day(plan_reply, day):
    [found] = [d for week in plan_reply["weeks"] for d in week["days"] if d["date"] == day]
    return found


def test_she_can_add_a_timed_run_from_the_watchs_first_day_to_a_week_ahead_see_it_on_plan_and_today_and_skip_it(
    backend_db, monkeypatch
):
    # Tue 1 Dec in Melbourne (AEDT, UTC+11): 10:00Z is 21:00, 11:15Z is 22:15 (after the nightly watch update,
    # so tomorrow can't reach the watch any more). The latest day is today + 7 (Tue 8 Dec).
    database = backend_db[0]
    at_9pm = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    at_10_15pm = datetime(2026, 12, 1, 11, 15, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, at_10_15pm)
    plan_id, theirs, one_off, plan_run = new_id(), new_id(), new_id(), new_id()
    database.batch([
        user_row("someone-else"),
        workout_row("someone-else", None, day="2026-12-04", workout_id=theirs, title="Their run",
                    planned_duration_seconds=1200),
        # A 2-week plan from Mon 30 Nov: Thu 3 Dec and Tue 8 Dec are rest days.
        plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2),
        workout_row(sub, plan_id, day="2026-12-02", workout_id=plan_run, title="Easy run", planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-05", session_type="long_easy_run", title="Long run", planned_duration_seconds=2700),
        # A stray run she did on Mon 30 Nov, saved by the nightly check as a done one-off.
        workout_row(sub, None, day="2026-11-30", workout_id=one_off, status="completed", title="Outdoor run",
                    coros_activity_id="act-1", actual_duration_seconds=1500, actual_distance_km=2.0),
    ])
    before = _plan(database, sub)
    assert before["earliestChangeDate"] == "2026-12-03"

    def workout_count():
        return database.execute("SELECT COUNT(*) AS n FROM workouts")[0]["n"]

    rows_before = workout_count()
    refused = [
        # (case, body, expected status); every refusal writes nothing and never echoes the input.
        ("tomorrow after 22:00", {"id": new_id(), "date": "2026-12-02", "minutes": 30}, 409),
        ("today", {"id": new_id(), "date": "2026-12-01", "minutes": 30}, 409),
        ("more than a week ahead", {"id": new_id(), "date": "2026-12-09", "minutes": 30}, 409),
        ("another user's run id", {"id": theirs, "date": "2026-12-04", "minutes": 30}, 409),
        # [A3] Her own plan run's id isn't an added run: refused, and the plan run is left as it was.
        ("one of her plan run's ids", {"id": plan_run, "date": "2026-12-04", "minutes": 30}, 409),
        ("too few minutes", {"id": new_id(), "date": "2026-12-04", "minutes": 5}, 400),
        ("too many minutes", {"id": new_id(), "date": "2026-12-04", "minutes": 125}, 400),
        ("not a step of 5", {"id": new_id(), "date": "2026-12-04", "minutes": 32}, 400),
        ("minutes as text", {"id": new_id(), "date": "2026-12-04", "minutes": "30"}, 400),
        ("not a uuid", {"id": "run-1", "date": "2026-12-04", "minutes": 30}, 400),
        ("a date without dashes", {"id": new_id(), "date": "20261204", "minutes": 30}, 400),
        ("no body", None, 400),
    ]
    for case, body, status in refused:
        response = _add_run(database, sub, body)
        assert response.status == status, case
        assert set(response.body) == {"error"}, case
    assert workout_count() == rows_before

    # From 22:00 the first addable day is Thu 3 Dec, a rest day; a retry with the same id is a safe repeat.
    rest_day_run = new_id()
    expected = {"id": rest_day_run, "date": "2026-12-03", "title": "Added run", "minutes": 45, "distanceKm": None,
                "type": "run"}
    for attempt in ("first", "retry"):
        added = _add_run(database, sub, {"id": rest_day_run, "date": "2026-12-03", "minutes": 45})
        assert (added.status, added.body) == (200, expected), attempt
    assert workout_count() == rows_before + 1
    # One added run a day: a second one for Thu 3 Dec is refused.
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-03", "minutes": 30}).status == 409

    # At 21:00 tomorrow can still reach the watch, so Wed 2 Dec (a plan day) takes one; so does today + 7.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(at_9pm))
    plan_day_run, last_day_run = new_id(), new_id()
    assert _add_run(database, sub, {"id": plan_day_run, "date": "2026-12-02", "minutes": 20}).status == 200
    assert _add_run(database, sub, {"id": last_day_run, "date": "2026-12-08", "minutes": 30}).status == 200

    # The Plan shows each added run (and the done one-off) on its day; the tiles still measure the plan.
    plan = _plan(database, sub)
    assert plan["earliestChangeDate"] == "2026-12-02"
    assert plan["totals"] == before["totals"]
    rest_day = _plan_day(plan, "2026-12-03")
    assert rest_day["kind"] == "rest"
    assert rest_day["extras"] == [
        {"id": rest_day_run, "type": "run", "title": "Added run", "minutes": 45, "distanceKm": None,
         "status": "upcoming"}]
    plan_day = _plan_day(plan, "2026-12-02")
    assert (plan_day["kind"], plan_day["title"]) == ("run", "Easy run")
    assert [(e["id"], e["status"]) for e in plan_day["extras"]] == [(plan_day_run, "upcoming")]
    assert [(e["id"], e["status"]) for e in _plan_day(plan, "2026-11-30")["extras"]] == [(one_off, "done")]
    assert _plan_day(plan, "2026-12-04")["extras"] == []

    # It opens in Workout Detail with no plan week, as one easy heart-rate run, and can be skipped.
    detail = _workout(database, sub, rest_day_run)
    assert detail.status == 200
    assert (detail.body["title"], detail.body["status"], detail.body["minutes"], detail.body["week"],
            detail.body["canSkip"]) == ("Added run", "planned", 45, None, True)
    assert [step for block in detail.body["blocks"] for step in block["steps"]] == [
        {"kind": "run", "effort": "easy", "durationS": 2700, "hrLow": 100, "hrHigh": 135}]

    skipped = _skip(database, rest_day_run, {"reason": "too-busy"}, _claims(sub))
    assert (skipped.status, skipped.body["status"], skipped.body["canSkip"]) == (200, "skipped", False)
    assert _plan_day(_plan(database, sub), "2026-12-03")["extras"] == []
    # A skipped added run doesn't block a new one that day.
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-03", "minutes": 30}).status == 200

    # On Tue 8 Dec (no plan run) Today shows the added run as today's workout.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)))
    today = _today(database, sub)
    assert today["state"] == "planned"
    assert {k: today["workout"].get(k) for k in ("id", "title", "date", "minutes", "why", "status", "adHoc")} == {
        "id": last_day_run, "title": "Added run", "date": "2026-12-08", "minutes": 30, "why": None,
        "status": "planned", "adHoc": True}


def test_she_can_add_a_run_up_to_the_plans_last_day_which_moves_with_runs_a_resume_pushed_later(
    backend_db, monkeypatch
):
    # Tue 8 Dec, noon Melbourne. A 2-week plan from Mon 30 Nov ends Sun 13 Dec: a run added past it would be
    # hidden on Plan and hold the plan open after it's over.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2),
                    workout_row(sub, plan_id, day="2026-12-10", title="Easy run", planned_duration_seconds=1800)])
    assert _plan(database, sub)["lastPlanDay"] == "2026-12-13"
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-14", "minutes": 30}).body == {
        "error": "can't add a run that day"}
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-13", "minutes": 30}).status == 200

    # A resume (or a check-in's restart weeks) moved a run into a third week: the plan now ends Sun 20 Dec.
    database.batch([workout_row(sub, plan_id, day="2026-12-15", title="Easy run", planned_duration_seconds=1800)])
    plan = _plan(database, sub)
    assert (plan["lastPlanDay"], plan["weeks"][-1]["days"][-1]["date"]) == ("2026-12-20", "2026-12-20")
    late_run = new_id()
    assert _add_run(database, sub, {"id": late_run, "date": "2026-12-14", "minutes": 30}).status == 200
    assert [e["id"] for e in _plan_day(_plan(database, sub), "2026-12-14")["extras"]] == [late_run]


# Tue 8 Dec, noon Melbourne: a leg day on Fri 11. A run she adds beside it is held to the leg-day rule (an easy run
# only beside a light leg day); a walk isn't running, so it may go there whatever the leg day's size.
@pytest.mark.parametrize("sets, kind, status", [(3, "run", 409), (2, "run", 200), (3, "walk", 200)],
                         ids=["run_beside_a_full_size_leg_day", "run_beside_a_light_leg_day", "walk_beside_any"])
def test_a_run_she_adds_beside_a_leg_day_follows_the_leg_day_rule(backend_db, monkeypatch, sets, kind, status):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2, strength_days_per_week=1),
                    strength_workout_row(sub, plan_id, day="2026-12-11",
                                         steps_json=json.dumps(sample_strength_workout(sets_per_exercise=sets)))])

    added = _add_run(database, sub, {"id": new_id(), "date": "2026-12-12", "minutes": 30, "type": kind})

    assert added.status == status, added.body


def test_a_run_she_adds_on_the_other_side_of_a_leg_day_that_already_has_a_run_beside_it_is_refused(
    backend_db, monkeypatch
):
    # [A3] Tue 8 Dec, noon Melbourne: a full-size leg day on Fri 11 already has a run she added on Thu 10 (saved
    # before added runs were held to the leg-day rule). A second run on Sat 12 would put runs both sides of it: the
    # rule still refuses it, whatever was already there.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2, strength_days_per_week=1),
                    strength_workout_row(sub, plan_id, day="2026-12-11",
                                         steps_json=FULL_LEGS),
                    workout_row(sub, None, day="2026-12-10", title="Added run", session_type="easy_run")])

    added = _add_run(database, sub, {"id": new_id(), "date": "2026-12-12", "minutes": 30})

    assert added.status == 409, added.body


@pytest.mark.parametrize("columns, minutes", [({}, 30), ({"strength_session_minutes": 45}, 45)],
                         ids=["plan_from_before_the_choice", "picked_45"])
def test_plan_says_how_long_her_strength_sessions_are(backend_db, monkeypatch, columns, minutes):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
    database.batch([plan_row(new_id(), sub, start_date="2026-12-07", **columns)])

    plan = _plan(database, sub)
    assert (plan["strengthSessionMinutes"], plan["strengthGoal"]) == (minutes, "running")


def test_she_cant_add_a_run_before_a_new_plans_first_day_and_one_added_earlier_still_shows_on_today(
    backend_db, monkeypatch
):
    # Tue 8 Dec, noon Melbourne. A plan from Mon 14 Dec: Plan's weeks start then, so a run added on Thu 10 Dec
    # would be hidden there.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc))
    plan_id, early_run = new_id(), new_id()
    database.batch([
        plan_row(plan_id, sub, start_date="2026-12-14", weeks_total=2),
        workout_row(sub, plan_id, day="2026-12-15", title="Easy run", planned_duration_seconds=1800),
        # Added before this rule, on a day before the plan's start.
        workout_row(sub, None, day="2026-12-08", workout_id=early_run, title="Added run", planned_duration_seconds=1800),
    ])
    assert _plan(database, sub)["firstPlanDay"] == "2026-12-14"
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-10", "minutes": 30}).body == {
        "error": "can't add a run that day"}
    first_day_run = new_id()
    assert _add_run(database, sub, {"id": first_day_run, "date": "2026-12-14", "minutes": 30}).status == 200
    assert [e["id"] for e in _plan_day(_plan(database, sub), "2026-12-14")["extras"]] == [first_day_run]

    # The earlier one still shows on Today on its day, and can be skipped from its page.
    assert (_today(database, sub)["workout"]["id"], _workout(database, sub, early_run).body["canSkip"]) == (
        early_run, True)


def test_a_plan_starting_mid_week_shows_a_short_first_week_and_keeps_runs_off_the_days_before_its_first_day(
    backend_db, monkeypatch
):
    # Wed 9 Dec, noon Melbourne (Mon 14 to Wed 16 are all within an added run's 7 days ahead). She chose to start on
    # Wed 16 Dec: week 1 is Mon 14 Dec's week (Monday to Sunday), but only Wed to Sun are hers, so neither an added
    # nor a moved run may land on Mon 14 or Tue 15.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub, start_date="2026-12-14", first_day="2026-12-16", weeks_total=2),
        workout_row(sub, plan_id, day="2026-12-17", workout_id="thu", title="Easy run", session_type="easy_run",
                    planned_duration_seconds=1800),
        workout_row(sub, plan_id, day="2026-12-19", workout_id="sat", title="Long run",
                    session_type="long_easy_run", planned_duration_seconds=2700),
        workout_row(sub, plan_id, day="2026-12-22", title="Easy run", planned_duration_seconds=1800),
    ])

    plan = _plan(database, sub)
    assert plan["firstPlanDay"] == "2026-12-16"
    assert [day["date"] for day in plan["weeks"][0]["days"]] == [
        "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]
    assert [day["date"] for day in plan["weeks"][1]["days"]][:1] == ["2026-12-21"]
    assert len(plan["weeks"][1]["days"]) == 7

    for day in ("2026-12-14", "2026-12-15"):
        assert _add_run(database, sub, {"id": new_id(), "date": day, "minutes": 30}).body == {
            "error": "can't add a run that day"}, day
        assert _reschedule(database, sub, "thu", {"date": day}).body == {"error": "can't move this run"}, day
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-16", "minutes": 30}).status == 200
    assert sorted(_live_runs(database, plan_id)) == ["2026-12-17", "2026-12-19", "2026-12-22"]


def test_a_changed_retry_of_an_added_run_after_a_lost_reply_is_refused_and_keeps_the_first_run(backend_db, monkeypatch):
    # The first add saved but its reply was lost; the app retries the same id with another day or length. A 200 with
    # the first run would tell her the changed one was saved.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc))  # Tue noon
    run_id = new_id()
    first = _add_run(database, sub, {"id": run_id, "date": "2026-12-03", "minutes": 30})
    assert first.status == 200

    for case, changed in [("another day", {"date": "2026-12-04", "minutes": 30}),
                          ("other minutes", {"date": "2026-12-03", "minutes": 45}),
                          ("a distance", {"date": "2026-12-03", "distanceKm": 5.0})]:
        response = _add_run(database, sub, {"id": run_id, **changed})
        assert (response.status, response.body) == (409, {"error": "id already used for another run"}), case
    assert _add_run(database, sub, {"id": run_id, "date": "2026-12-03", "minutes": 30}).body == first.body
    assert database.execute("SELECT scheduled_date, planned_duration_seconds FROM workouts WHERE id = ?", (run_id,)) == [
        {"scheduled_date": "2026-12-03", "planned_duration_seconds": 1800}]


def test_she_can_add_a_walk_by_minutes_or_distance_one_session_a_day_see_it_on_plan_today_and_its_page_and_skip_it(
    backend_db, monkeypatch
):
    # Tue 1 Dec, 21:00 Melbourne (10:00Z): tomorrow is still addable. A 2-week plan from Mon 30 Nov with Thu 3 and
    # Fri 4 Dec as rest days. One added session a day: a run and a walk can't share one.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2)])
    plan_before = _plan(database, sub)

    timed_walk, distance_walk, added_run = new_id(), new_id(), new_id()
    walk_body = {"id": timed_walk, "date": "2026-12-03", "minutes": 30, "type": "walk"}
    expected = {"id": timed_walk, "date": "2026-12-03", "title": "Added walk", "minutes": 30, "distanceKm": None,
                "type": "walk"}
    for attempt in ("first", "retry"):
        added = _add_run(database, sub, walk_body)
        assert (added.status, added.body) == (200, expected), attempt
    # No `type` still means a run.
    run = _add_run(database, sub, {"id": added_run, "date": "2026-12-05", "minutes": 20})
    assert (run.status, run.body["title"], run.body["type"]) == (200, "Added run", "run")
    # A day with an added session takes no second one of either kind; an id can't change kind on a retry.
    for case, body in [("walk beside a walk", {"date": "2026-12-03", "type": "walk"}),
                       ("run beside a walk", {"date": "2026-12-03"}),
                       ("walk beside a run", {"date": "2026-12-05", "type": "walk"})]:
        response = _add_run(database, sub, {"id": new_id(), "minutes": 40, **body})
        assert (response.status, response.body) == (409, {"error": "can't add a run that day"}), case
    for case, body in [("walk id as a run", {"id": timed_walk, "date": "2026-12-03", "minutes": 30}),
                       ("run id as a walk", {"id": added_run, "date": "2026-12-05", "minutes": 20, "type": "walk"})]:
        response = _add_run(database, sub, body)
        assert (response.status, response.body) == (409, {"error": "id already used for another run"}), case
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-04", "minutes": 30, "type": "hike"}).status == 400

    by_distance = _add_run(database, sub, {"id": distance_walk, "date": "2026-12-04", "distanceKm": 3.0, "type": "walk"})
    assert (by_distance.status, by_distance.body["title"], by_distance.body["minutes"], by_distance.body["distanceKm"],
            by_distance.body["type"]) == (200, "Added walk", None, 3.0, "walk")

    # Plan lists the walk on its day, outside the plan's totals and its dots.
    plan = _plan(database, sub)
    assert plan["totals"] == plan_before["totals"]
    thursday = _plan_day(plan, "2026-12-03")
    assert [(e["id"], e["title"], e["type"], e["status"]) for e in thursday["extras"]] == [
        (timed_walk, "Added walk", "walk", "upcoming")]
    [walk_extra] = _plan_day(plan, "2026-12-04")["extras"]
    assert (walk_extra["id"], walk_extra["type"], walk_extra["distanceKm"]) == (distance_walk, "walk", 3.0)
    assert _plan_day(plan, "2026-12-04")["dot"] == _plan_day(plan_before, "2026-12-04")["dot"]

    # Its page shows one easy walk step with no heart-rate target, and it can be skipped.
    detail = _workout(database, sub, timed_walk)
    assert (detail.status, detail.body["title"], detail.body["type"], detail.body["minutes"], detail.body["canSkip"]) == (
        200, "Added walk", "walk", 30, True)
    assert [step for block in detail.body["blocks"] for step in block["steps"]] == [
        {"kind": "walk", "effort": "easy", "durationS": 1800, "hrLow": None, "hrHigh": None}]
    skipped = _skip(database, timed_walk, {"reason": "too-busy"}, _claims(sub))
    assert (skipped.status, skipped.body["status"]) == (200, "skipped")
    assert _plan_day(_plan(database, sub), "2026-12-03")["extras"] == []
    # A skipped session frees its day for another.
    assert _add_run(database, sub, {"id": new_id(), "date": "2026-12-03", "minutes": 20}).status == 200

    # On Fri 4 Dec (a rest day with only the walk) Today shows the walk as today's session.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)))
    workout = _today(database, sub)["workout"]
    assert (workout["id"], workout["type"], workout["adHoc"], workout["distanceKm"]) == (
        distance_walk, "walk", True, 3.0)


def test_a_done_added_walk_lists_on_plan_outside_its_dots_and_totals_a_missed_one_drops_off_and_watch_walks_never_show(
    backend_db, monkeypatch
):
    # [A1] [A2] Tue 1 Dec, 23:00 Melbourne (12:00Z), after the nightly check. A 2-week plan from Mon 30 Nov with Mon's
    # run done. Today, a rest day, has her added walk done from its entry; Mon has a missed added walk; both days have
    # a walk from the bare watch (a done one-off).
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2),
                    workout_row(sub, plan_id, day="2026-11-30", status="completed", planned_duration_seconds=1800,
                                actual_duration_seconds=1800, actual_distance_km=4.0),
                    workout_row(sub, plan_id, day="2026-12-02", planned_duration_seconds=1800)])
    before = _plan(database, sub)
    today_before = _today(database, sub)
    done_walk, missed_walk, watch_walk_mon, watch_walk_tue = new_id(), new_id(), new_id(), new_id()
    database.batch([
        workout_row(sub, None, day="2026-12-01", workout_id=done_walk, status="completed", type="walk",
                    title="Added walk", planned_duration_seconds=2400, coros_name="Cadence · Added walk · 40 min",
                    coros_activity_id="walked", actual_duration_seconds=2700, actual_distance_km=3.4),
        workout_row(sub, None, day="2026-11-30", workout_id=missed_walk, status="missed", type="walk",
                    title="Added walk", planned_duration_seconds=1800, coros_name="Cadence · Added walk · 30 min"),
        watch_walk_row(sub, day="2026-11-30", workout_id=watch_walk_mon, actual_distance_km=2.0),
        watch_walk_row(sub, day="2026-12-01", workout_id=watch_walk_tue, actual_distance_km=2.0),
    ])

    plan = _plan(database, sub)
    assert _plan_day(plan, "2026-12-01")["extras"] == [
        {"id": done_walk, "type": "walk", "title": "Added walk", "minutes": 40, "distanceKm": 3.4, "status": "done"}]
    assert _plan_day(plan, "2026-11-30")["extras"] == []  # missed: off Plan; the watch walk is on Activities only
    assert plan["totals"] == before["totals"]
    days = lambda reply: [{k: v for k, v in d.items() if k != "extras"} for w in reply["weeks"] for d in w["days"]]
    assert days(plan) == days(before)  # no dot, ring or kind changes for a walk
    today = _today(database, sub)  # a done walk isn't today's card, nor a done day on the strip
    assert (today["state"], today["workout"]) == (today_before["state"], today_before["workout"])
    assert today["week"] == today_before["week"]

    # Her done walk opens on its page; a watch walk isn't a session of hers there, so it's not found or skipped.
    detail = _workout(database, sub, done_walk)
    assert (detail.status, detail.body["type"], detail.body["status"], detail.body["canSkip"]) == (
        200, "walk", "done", False)
    for watch_walk in (watch_walk_mon, watch_walk_tue):
        assert _workout(database, sub, watch_walk).status == 404
        assert _skip(database, watch_walk, {"reason": "too-busy"}, _claims(sub)).status == 404


def test_she_can_add_a_run_by_distance_in_km_or_miles_and_see_its_distance_on_plan_today_and_the_run_page(
    backend_db, monkeypatch
):
    # Tue 1 Dec, 21:00 Melbourne (10:00Z): tomorrow is still addable. A 2-week plan from Mon 30 Nov has rest days on
    # Thu 3 and Fri 4 Dec. The app sends km; 2 mi chosen in Miles arrives as 3.22 km.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=2)])

    def workout_count():
        return database.execute("SELECT COUNT(*) AS n FROM workouts")[0]["n"]

    rows_before = workout_count()
    refused = [
        ("both minutes and a distance", {"id": new_id(), "date": "2026-12-03", "minutes": 30, "distanceKm": 5.0}),
        ("too short", {"id": new_id(), "date": "2026-12-03", "distanceKm": 0.5}),
        ("too long", {"id": new_id(), "date": "2026-12-03", "distanceKm": 30.5}),
        ("distance as text", {"id": new_id(), "date": "2026-12-03", "distanceKm": "5"}),
        ("neither", {"id": new_id(), "date": "2026-12-03"}),
        # [A3] Just past each end, and a yes/no (a bool is an int in Python).
        ("just under 1 km", {"id": new_id(), "date": "2026-12-03", "distanceKm": 0.99}),
        ("just over 30 km", {"id": new_id(), "date": "2026-12-03", "distanceKm": 30.01}),
        ("a yes/no", {"id": new_id(), "date": "2026-12-03", "distanceKm": True}),
    ]
    for case, body in refused:
        response = _add_run(database, sub, body)
        assert (response.status, set(response.body)) == (400, {"error"}), case
    assert workout_count() == rows_before

    km_run, miles_run = new_id(), new_id()
    added = _add_run(database, sub, {"id": km_run, "date": "2026-12-03", "distanceKm": 5.0})
    assert (added.status, added.body) == (
        200, {"id": km_run, "date": "2026-12-03", "title": "Added run", "minutes": None, "distanceKm": 5.0,
              "type": "run"})
    from_miles = _add_run(database, sub, {"id": miles_run, "date": "2026-12-04", "distanceKm": 3.22})
    assert (from_miles.status, from_miles.body["distanceKm"], from_miles.body["minutes"]) == (200, 3.22, None)

    # [A3] Exactly 1 km (a whole number) and exactly 30 km are taken; a retry of the same id is the same reply, one row.
    for day, km in (("2026-12-05", 1), ("2026-12-06", 30.0)):
        body = {"id": new_id(), "date": day, "distanceKm": km}
        first = _add_run(database, sub, body)
        assert (first.status, first.body["distanceKm"], first.body["minutes"]) == (200, km, None), km
        assert _add_run(database, sub, body).body == first.body
    assert workout_count() == rows_before + 4

    # The Plan shows its distance on its day.
    assert _plan_day(_plan(database, sub), "2026-12-03")["extras"] == [
        {"id": km_run, "type": "run", "title": "Added run", "minutes": None, "distanceKm": 5.0,
         "status": "upcoming"}]

    # The run page shows one easy heart-rate step measured in metres, not minutes.
    detail = _workout(database, sub, km_run)
    assert (detail.status, detail.body["minutes"], detail.body["distanceKm"], detail.body["canSkip"]) == (
        200, None, 5.0, True)
    [step] = [step for block in detail.body["blocks"] for step in block["steps"]]
    assert (step["kind"], step["effort"], step["distanceM"], step.get("durationS"), step["hrLow"], step["hrHigh"]) == (
        "run", "easy", 5000, None, 100, 135)

    # On Thu 3 Dec Today shows it as today's run, with its distance.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)))
    workout = _today(database, sub)["workout"]
    assert (workout["id"], workout["adHoc"], workout["minutes"], workout["distanceKm"]) == (km_run, True, None, 5.0)


def test_today_shows_her_added_run_done_with_its_result_and_a_plan_run_ahead_of_an_added_one(backend_db, monkeypatch):
    # [A7] Wed 25 Nov in Melbourne. An added run she did today from its watch entry is today's completed run, with
    # what COROS recorded; on a day with a plan run, the plan run is today's workout and the totals stay plan-only.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-23", status="completed", planned_duration_seconds=1800, actual_duration_seconds=1800),
        workout_row(sub, None, day="2026-11-25", workout_id="added", status="completed", title="Added run",
                    planned_duration_seconds=1800, coros_name="Cadence · Added run · 30 min", coros_activity_id="act-1",
                    actual_duration_seconds=1500, actual_distance_km=3.0),
    ])

    body = _today(database, sub)

    assert (body["state"], body["workout"]["id"], body["workout"]["adHoc"], body["result"]) == (
        "completed", "added", True, {"distanceKm": 3.0, "durationS": 1500, "avgPaceSPerKm": 500})
    assert (body["week"]["workoutsDone"], body["week"]["workoutsTotal"], body["week"]["minutesDone"]) == (1, 1, 30)

    database.execute(*workout_row(sub, plan_id, day="2026-11-25", workout_id="plan-today", planned_duration_seconds=1200))
    body = _today(database, sub)
    assert (body["state"], body["workout"]["id"], "adHoc" in body["workout"]) == ("planned", "plan-today", False)


@pytest.mark.parametrize("watch_walk", [False, True], ids=["run", "watch_walk"])
def test_today_shows_her_run_done_outside_the_plan_over_the_plan_run_saved_missed_that_day(backend_db, monkeypatch,
                                                                                           watch_walk):
    # Wed 25 Nov, 22:30 Melbourne: she ran without starting the plan's watch entry, so the 22:00 check saved the
    # plan run missed and her run as a done one-off. Today shows her run as done (as the strip's dot says), not the
    # missed card; the week's totals stay plan-only. [A4] A walk from the watch isn't a run: Today and Plan look as
    # they would with nothing saved, the plan run missed.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 11, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-25", workout_id="plan-today", status="missed",
                    planned_duration_seconds=1800, coros_name="Cadence · Easy run · 30 min"),
    ])

    def plan_screen():
        return handle_request(database, "GET", "/" + "plan", _claims(sub), None, INVITED).body

    without_it = (_today(database, sub), plan_screen())
    database.execute(*workout_row(sub, None, day="2026-11-25", workout_id="one-off", status="completed", title="Outdoor Run",
                                  coros_activity_id="act-1", actual_duration_seconds=1500, actual_distance_km=3.0,
                                  type="walk" if watch_walk else "run"))

    body = _today(database, sub)

    if watch_walk:
        assert (body, plan_screen()) == without_it
        assert (body["workout"]["id"], body["workout"]["status"]) == ("plan-today", "missed")
        return
    assert (body["state"], body["workout"]["id"], body["workout"]["adHoc"], body["workout"]["status"]) == (
        "completed", "one-off", True, "done")
    assert body["result"] == {"distanceKm": 3.0, "durationS": 1500, "avgPaceSPerKm": 500}
    assert [day["dot"] for day in body["strip"] if day["isToday"]] == ["done"]
    assert (body["week"]["workoutsDone"], body["week"]["workoutsTotal"]) == (0, 1)


PLAN_GENERATE = "/plan" + "/generate"


def test_a_runs_only_plan_build_needs_only_coros_and_strength_days_also_need_speediance(backend_db):
    # Onboarding's "Connect your accounts" step comes before the build. Without a COROS login the server refuses
    # with 409 and saves or starts nothing (her answers stay off her profile). COROS alone builds a runs-only plan;
    # strength days without a Speediance login (no Gym Monster) are their own 409, nothing saved either.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    started = []

    def post(body):
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=started.append)

    def assert_nothing_saved():
        assert started == []
        assert database.execute("SELECT id FROM plan_generation_runs") == []
        assert database.execute("SELECT age, running_background FROM users WHERE id = ?", (sub,)) == [
            {"age": None, "running_background": None}]

    for body in (ONBOARDING_BODY, ONBOARDING_BODY_WITH_STRENGTH):  # nothing connected
        refused = post(body)
        assert (refused.status, refused.body) == (409, {"error": "accounts not connected"}), body["goal"]
        assert_nothing_saved()

    store_login(database, sub, "coros", STORED_COROS)
    no_gym = post(ONBOARDING_BODY_WITH_STRENGTH)
    assert (no_gym.status, no_gym.body) == (409, {"error": "gym not connected"})
    assert_nothing_saved()

    runs_only = post(ONBOARDING_BODY)
    assert runs_only.status == 202
    assert started == [runs_only.body["id"]]


def test_a_plan_build_is_refused_with_only_speediance_connected_or_with_someone_elses_logins(backend_db):
    # [A2] Only her own two logins open the build: Speediance alone, or both saved for another person (the
    # partner sharing the GM2), still gets 409 with nothing started.
    database = backend_db[0]
    db.apply_migrations(database)
    sub, partner = new_id(), new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    database.execute(*user_row(partner))
    started = []
    cases = (
        ("someone else's logins", partner, "coros", STORED_COROS),
        ("someone else's logins", partner, "speediance", STORED_SPEEDIANCE),
        ("only Speediance", sub, "speediance", STORED_SPEEDIANCE),
    )
    for case, user_id, service, login in cases:
        store_login(database, user_id, service, login)
        refused = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), ONBOARDING_BODY, INVITED,
                                 start_plan_generation=started.append)
        assert (refused.status, refused.body) == (409, {"error": "accounts not connected"}), case
    assert started == []
    assert database.execute("SELECT id FROM plan_generation_runs") == []


def test_a_plan_build_ONBOARDING_BODY_WITH_STRENGTH_days_starts_with_her_own_speediance_login_only(backend_db):
    # [A1] A Gym Monster owner keeps her strength days; [A2] a partner's Speediance login doesn't count as hers.
    database = backend_db[0]
    db.apply_migrations(database)
    sub, partner = new_id(), new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    database.execute(*user_row(partner))
    store_login(database, sub, "coros", STORED_COROS)
    store_login(database, partner, "speediance", STORED_SPEEDIANCE)
    started = []

    def post():
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), ONBOARDING_BODY_WITH_STRENGTH, INVITED,
                              start_plan_generation=started.append)

    refused = post()
    assert (refused.status, refused.body) == (409, {"error": "gym not connected"})
    assert started == []

    store_login(database, sub, "speediance", STORED_SPEEDIANCE)
    built = post()
    assert built.status == 202
    assert started == [built.body["id"]]
    [run] = database.execute("SELECT goal_json FROM plan_generation_runs")
    assert json.loads(run["goal_json"])["strength_days"] == 2


BUILD_JOB_ROWS = {
    "check_in": ("INSERT INTO check_ins (id, user_id, plan_id, status, reason, missed_through, missed_count,"
                 " created_at, updated_at) VALUES (?, ?, ?, 'running', 'busy', '2026-11-23', 2, ?, ?)"),
    "pace_change": ("INSERT INTO pace_changes (id, user_id, plan_id, status, progression, created_at, updated_at)"
                    " VALUES (?, ?, ?, 'running', 'habit', ?, ?)"),
}


@pytest.mark.parametrize("job, plan_status, error, replace", [
    ("pace_change", "active", "pace change running", False),  # first: its re-plan still holds the old plan's runs
    ("check_in", "active", "plan exists", False),
    ("check_in", "finished", "check-in running", False),
    # [A3] Replacing her plan skips only `plan exists`: a running pace change or check-in still refuses the build.
    ("pace_change", "paused", "pace change running", True),
    ("check_in", "active", "check-in running", True),
], ids=["pace_change_before_plan_exists", "plan_exists_before_check_in", "check_in_without_a_plan",
        "replace_during_pace_change", "replace_during_check_in"])
def test_a_plan_build_while_another_coach_job_runs_is_refused_in_the_same_order_as_before(
        backend_db, monkeypatch, job, plan_status, error, replace):
    # [A4] The build's one read of which coach job is running keeps its refusal order and starts nothing.
    database = backend_db[0]
    now = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, now)
    plan_id = new_id()
    database.execute(*plan_row(plan_id, sub, status=plan_status))
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    stamp = utc_stamp(now)
    database.execute(BUILD_JOB_ROWS[job], (new_id(), sub, plan_id, stamp, stamp))
    started = []
    body = onboarding_body(replacePlan=True) if replace else ONBOARDING_BODY

    refused = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                             start_plan_generation=started.append)

    assert (refused.status, refused.body, started) == (409, {"error": error}, [])
    assert database.execute("SELECT id FROM plan_generation_runs") == []
    assert database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,)) == [{"status": plan_status}]


# [A2] Only `replacePlan` exactly true replaces her plan (an older or buggy app never does by accident), and the build
# records the plan it replaces as it is now; with nothing current to replace, it's an ordinary build.
@pytest.mark.parametrize("flag, plan_status, reply, replaces", [
    ("true", "active", 409, None),
    (1, "active", 409, None),
    (None, "paused", 409, None),
    (True, "paused", 202, "paused"),
    (True, "finished", 202, None),
], ids=["text_true", "one", "null", "true_paused", "true_nothing_current"])
def test_a_plan_build_replaces_her_plan_only_when_replace_plan_is_exactly_true(
        backend_db, monkeypatch, flag, plan_status, reply, replaces):
    database = backend_db[0]
    now = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, now)
    plan_id = new_id()
    database.execute(*plan_row(plan_id, sub, status=plan_status))
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []
    body = onboarding_body(replacePlan=flag)

    response = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=started.append)

    assert response.status == reply
    runs = database.execute("SELECT goal_json FROM plan_generation_runs")
    if reply == 409:
        assert (response.body, started, runs) == ({"error": "plan exists"}, [], [])
    else:
        [run] = runs
        stored = json.loads(run["goal_json"]).get("replaces_plan")
        assert stored == ({"id": plan_id, "status": replaces} if replaces else None)
        assert "replaces_plan" not in json.dumps(response.body) and "replacePlan" not in json.dumps(response.body)
    assert database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,)) == [{"status": plan_status}]


def test_she_can_start_a_plan_build_from_her_answers_which_saves_them_and_reports_its_progress_or_refuses(
        backend_db):
    # Starting saves her answers on her profile, records a running build and hands only its id to the starter.
    # Refused starts (bad answers, no profile, a plan already there, a build already running) start nothing.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    started = []

    def post(body, starter=started.append):
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=starter)

    def get():
        return handle_request(database, "GET", PLAN_GENERATE, _claims(sub), None, INVITED)

    assert post(ONBOARDING_BODY).status == 404  # no profile row yet
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    none = get()
    assert (none.status, none.body) == (200, {"status": "none"})

    def changed(section, **values):
        return {**ONBOARDING_BODY, section: {**ONBOARDING_BODY[section], **values}}

    bad = [
        # (case, body)
        ("unknown goal", changed("goal", type="marathon-secret")),
        ("strength days leave no rest day", changed("goal", strengthDays=3)),
        ("no rest day", changed("goal", runDays=7)),
        ("unknown background", changed("background", ability="elite-secret")),
        ("runs per week too many", changed("background", runsPerWeekNow=9)),
        ("age not a number", changed("profile", age="thirty-four-secret")),
        ("age too high", changed("profile", age=101)),
        ("weight negative", changed("profile", weightKg=-3)),
        ("height zero", changed("profile", heightCm=0)),
        ("weight true", changed("profile", weightKg=True)),
        ("weight text", changed("profile", weightKg="61-secret")),
        ("injuries not a list", changed("background", injuries="knee-secret")),
        ("goal missing", {key: value for key, value in ONBOARDING_BODY.items() if key != "goal"}),
        ("unknown sex", changed("profile", sex="other-secret")),
        # [A6] "What matters most" and the run cap are checked before anything starts.
        ("unknown progression", changed("goal", progression="fastest-secret")),
        ("run cap too long", changed("goal", maxRunMin=181)),
        ("run cap too short", changed("goal", maxRunMin=19)),
        ("run cap text", changed("goal", maxRunMin="45-secret")),
        ("run cap fraction", changed("goal", maxRunMin=45.5)),
        ("not an object", ["5k"]),
        ("no body", None),
    ]
    for case, body in bad:
        response = post(body)
        assert response.status == 400, case
        assert "secret" not in json.dumps(response.body), case  # never echoes her input
    assert post(changed("goal", type="marathon")).body == {"error": "bad plan settings"}

    # Even an empty plan (like the live test plan) is refused before anything starts.
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)])
    refused = post(ONBOARDING_BODY)
    assert (refused.status, refused.body) == (409, {"error": "plan exists"})
    database.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
    assert started == []
    assert database.execute("SELECT age, running_background FROM users WHERE id = ?", (sub,)) == [
        {"age": None, "running_background": None}]

    # A starter that can't start the build: 503, and the build shows failed.
    assert post(ONBOARDING_BODY, starter=_failing_starter()).status == 503
    assert get().body["status"] == "failed"

    first = post(ONBOARDING_BODY)
    assert first.status == 202
    run_id = first.body["id"]
    assert first.body == {"id": run_id, "status": "running", "step": "analysing"}
    assert started == [run_id]
    again = post(ONBOARDING_BODY)
    assert (again.status, again.body) == (409, {"error": "already building"})
    assert started == [run_id]

    status = get()
    assert status.status == 200
    assert set(status.body) <= {"id", "status", "step"}  # never the goal
    assert {key: status.body[key] for key in ("id", "status", "step")} == {
        "id": run_id, "status": "running", "step": "analysing"}

    [row] = database.execute(
        "SELECT age, weight_kg, height_cm, sex, running_background, runs_per_week_now, injuries_json"
        " FROM users WHERE id = ?", (sub,))
    assert {**row, "injuries_json": json.loads(row["injuries_json"])} == {
        "age": 34, "weight_kg": 61.5, "height_cm": 165, "sex": "female", "running_background": "getting-back",
        "runs_per_week_now": 2, "injuries_json": ["knee"]}
    me = handle_request(database, "GET", "/me", _claims(sub), None, INVITED).body
    assert (me["runningBackground"], me["runsPerWeekNow"], me["injuries"]) == ("getting-back", 2, ["knee"])


def test_a_plan_build_starts_with_every_profile_answer_left_blank_and_saves_them_empty(backend_db):
    # [A1] Step 1 is all optional: blank (null or left out) answers still start a build and clear the profile,
    # and "None" for injuries saves an empty list.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    database.execute("UPDATE users SET age = 50, weight_kg = 80, sex = 'male' WHERE id = ?", (sub,))
    started = []
    body = {**ONBOARDING_BODY, "profile": {"age": None, "sex": None},
            "background": {**ONBOARDING_BODY["background"], "injuries": ["none"]}}

    response = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=started.append)

    assert response.status == 202
    assert started == [response.body["id"]]
    me = handle_request(database, "GET", "/me", _claims(sub), None, INVITED).body
    assert {key: me[key] for key in ("age", "weightKg", "heightCm", "sex", "injuries")} == {
        "age": None, "weightKg": None, "heightCm": None, "sex": None, "injuries": []}


PLAN_ESTIMATE = "/plan" + "/estimate"


def test_she_can_see_when_her_pace_would_be_ready_for_her_goal_date_with_no_plan_or_accounts_and_bad_dates_are_refused(
        backend_db):
    # Onboarding's estimate takes the build's background and goal (profile optional), works with no plan and no
    # connected accounts, and writes nothing. A date before the plan's start, past 26 weeks or not a date is a fixed 400.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    user_before = database.execute("SELECT * FROM users")

    def estimate(target_date, progression="habit"):
        body = {"background": {"ability": "new", "runsPerWeekNow": 0, "injuries": []},
                "goal": {"type": "5k", "runDays": 3, "strengthDays": 0, "progression": progression,
                         "targetDate": target_date}}
        return handle_request(database, "POST", PLAN_ESTIMATE, _claims(sub), body, INVITED)

    first = estimate(None)
    assert first.status == 200
    assert (first.body["fits"], first.body["weeksLate"]) == (True, 0)  # no date picked: nothing to be late for
    start = date.fromisoformat(first.body["startDate"])
    assert start.weekday() == 0
    latest = date.fromisoformat(first.body["latestTargetDate"])
    assert latest == start + timedelta(weeks=26, days=-1)

    too_soon = estimate((start + timedelta(days=6)).isoformat())
    assert too_soon.status == 200
    assert set(too_soon.body) == {"startDate", "firstDay", "earliestStartDate", "latestStartDate", "latestTargetDate",
                                  "readyBy", "fits", "weeksLate", "faster"}
    assert too_soon.body["fits"] is False and too_soon.body["weeksLate"] >= 1
    assert set(too_soon.body["faster"]) == {"progression", "readyBy", "fits"}
    assert too_soon.body["faster"]["progression"] in ("balanced", "goal_date")

    for bad in ((start - timedelta(days=1)).isoformat(), (latest + timedelta(days=7)).isoformat(), "soon-secret"):
        refused = estimate(bad)
        assert (refused.status, refused.body) == (400, {"error": "bad plan settings"}), bad

    assert database.execute("SELECT * FROM users") == user_before
    for table in ("plans", "plan_generation_runs", "workouts"):
        assert database.execute(f"SELECT id FROM {table}") == [], table


def test_a_plan_build_with_her_goal_date_is_built_to_it_and_a_bad_one_starts_nothing(backend_db):
    # [A6] The build takes her goal date: the run's goal carries it and its whole weeks. A date before the plan's
    # start, past 26 weeks or not a date is the fixed 400, and nothing starts.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def post(target_date):
        body = onboarding_body(targetDate=target_date)
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=started.append)

    start = date.fromisoformat(handle_request(
        database, "POST", PLAN_ESTIMATE, _claims(sub), ONBOARDING_BODY, INVITED).body["startDate"])
    for bad in ((start - timedelta(days=1)).isoformat(), (start + timedelta(weeks=26)).isoformat(), "",
                20270131, "31/01/2027-secret"):
        refused = post(bad)
        assert (refused.status, refused.body) == (400, {"error": "bad plan settings"}), bad
    assert started == [] and database.execute("SELECT id FROM plan_generation_runs") == []

    target = start + timedelta(weeks=14, days=-1)
    response = post(target.isoformat())
    assert response.status == 202
    [row] = database.execute("SELECT goal_json FROM plan_generation_runs WHERE id = ?", (response.body["id"],))
    goal = json.loads(row["goal_json"])
    assert (goal["start_date"], goal["target_date"], goal["weeks_total"]) == (start.isoformat(), target.isoformat(), 14)


def test_the_estimate_reply_carries_the_ready_sunday_and_refuses_a_body_it_cant_read(backend_db):
    # [A7] The reply's dates line up: readyBy is a Sunday in the plan's weeks, a goal date on it fits, a day earlier
    # is a week late, the quickest pace offers nothing faster; a body that isn't the build's shape is the fixed 400.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    assert handle_request(database, "GET", "/me", _claims(sub), None, INVITED).status == 200

    def estimate(body):
        return handle_request(database, "POST", PLAN_ESTIMATE, _claims(sub), body, INVITED)

    def with_goal(**values):
        return onboarding_body(**values)

    quickest = estimate(with_goal(progression="goal_date"))
    assert quickest.status == 200 and quickest.body["faster"] is None
    ready_by = date.fromisoformat(quickest.body["readyBy"])
    start = date.fromisoformat(quickest.body["startDate"])
    assert ready_by.weekday() == 6 and start < ready_by <= date.fromisoformat(quickest.body["latestTargetDate"])
    on_time = estimate(with_goal(progression="goal_date", targetDate=ready_by.isoformat()))
    assert (on_time.body["fits"], on_time.body["weeksLate"], on_time.body["readyBy"]) == (
        True, 0, ready_by.isoformat())
    late = estimate(with_goal(progression="goal_date", targetDate=(ready_by - timedelta(days=1)).isoformat()))
    assert (late.body["fits"], late.body["weeksLate"]) == (False, 1)

    # The days she can start on: no pick starts on week 1's Monday; a pick starts that day, in its Monday's week.
    earliest = date.fromisoformat(quickest.body["earliestStartDate"])
    assert quickest.body["latestStartDate"] == (earliest + timedelta(days=27)).isoformat()
    assert quickest.body["firstDay"] == quickest.body["startDate"] and earliest <= start < earliest + timedelta(days=7)
    picked = earliest + timedelta(days=9)
    chosen = estimate(with_goal(startDate=picked.isoformat()))
    assert (chosen.body["firstDay"], chosen.body["startDate"]) == (
        picked.isoformat(), (picked - timedelta(days=picked.weekday())).isoformat())

    for case, body in [
        ("start past the latest", with_goal(startDate=(earliest + timedelta(days=28)).isoformat())),
        ("no body", None), ("not an object", ["5k"]), ("profile text", {**ONBOARDING_BODY, "profile": "34-secret"}),
        ("no goal", {"background": ONBOARDING_BODY["background"]}), ("unknown goal", with_goal(type="marathon-secret")),
        ("unknown pace", with_goal(progression="fastest-secret")),
    ]:
        refused = estimate(body)
        assert (refused.status, refused.body) == (400, {"error": "bad plan settings"}), case


CHECK_IN = "/check" + "-in"


def test_two_missed_runs_in_a_row_bring_up_the_check_in_which_she_can_dismiss_or_start_but_not_on_an_adjusted_night(
        backend_db, monkeypatch):
    # Plan week 2 (the plan starts Mon 16 Nov): Saturday's run was done, then Monday's and Tuesday's were missed.
    # On Wednesday Today flags the check-in; "I'm fine" clears it. Two more misses bring it back on Sunday, where a
    # nightly change saved after midnight refuses a start; once that's gone a start hands only its id to the worker.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-21", status="completed"),
        workout_row(sub, plan_id, day="2026-11-23", status="missed"),
        workout_row(sub, plan_id, day="2026-11-24", status="missed"),
        workout_row(sub, plan_id, day="2026-11-26", workout_id="thu"),
        workout_row(sub, plan_id, day="2026-11-28", workout_id="sat"),
    ])
    started = []

    def call(method, path, body=None):
        return handle_request(database, method, path, _claims(sub), body, INVITED, start_check_in=started.append)

    assert _today(database, sub)["checkIn"] == {"due": True, "missedInARow": 2}

    dismissed = call("POST", CHECK_IN + "/dismiss")
    assert dismissed.status == 200 and dismissed.body["checkIn"]["due"] is False
    assert _today(database, sub)["checkIn"]["due"] is False
    assert call("POST", CHECK_IN, {"reason": "busy"}).status == 409  # not due any more
    assert started == []

    # Sunday 29 Nov, 12:00 in Melbourne: Thursday's and Saturday's runs were missed since the dismissal.
    database.execute("UPDATE workouts SET status = 'missed' WHERE id IN ('thu', 'sat')")
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc)))
    assert _today(database, sub)["checkIn"] == {"due": True, "missedInARow": 2}

    for body in ({"reason": "bored-secret"}, {}, None):
        assert call("POST", CHECK_IN, body).status == 400, body

    save_adjustment(database, sub, plan_id, "nightly", datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc))  # 01:00 Melb
    refused = call("POST", CHECK_IN, {"reason": "injury"})
    assert (refused.status, refused.body["code"]) == (409, "adjusted_tonight")
    assert started == []
    assert database.execute("SELECT id FROM check_ins WHERE status = 'running'") == []
    database.execute("DELETE FROM adjustments WHERE user_id = ?", (sub,))

    counting = CountingDatabase(database)
    first = handle_request(counting, "POST", CHECK_IN, _claims(sub), {"reason": "injury"}, INVITED,
                           start_check_in=started.append)
    assert first.status == 202
    assert counting.calls == 7  # start_check_in's 7: the route reads nothing more
    assert first.body == {"id": first.body["id"], "status": "running"}
    assert started == [first.body["id"]]

    status = call("GET", CHECK_IN)
    assert status.status == 200 and status.body["latest"]["status"] == "running"
    assert "injury" not in json.dumps(status.body)  # her reason is health data: never sent back
    assert _today(database, sub)["checkIn"]["due"] is False


def test_a_check_in_and_a_plan_build_never_run_at_the_same_time(backend_db, monkeypatch):
    # A build still syncing its saved plan refuses a check-in; a running check-in refuses a build (here after the
    # plan was finished by hand, so nothing else stops it).
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)] + [
        workout_row(sub, plan_id, day=day, status="missed") for day in ("2026-11-23", "2026-11-24")])
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def call(method, path, body=None):
        return handle_request(database, method, path, _claims(sub), body, INVITED,
                              start_plan_generation=started.append, start_check_in=started.append)

    build_id = plan_generation_runs.start_run(database, sub, {}, datetime(2026, 11, 25, 0, 59, tzinfo=timezone.utc),
                                              limits_exempt=True)
    refused = call("POST", CHECK_IN, {"reason": "busy"})
    assert (refused.status, refused.body["code"], started) == (409, "plan_building", [])

    plan_generation_runs.finish_run(database, build_id, "done", datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    assert call("POST", CHECK_IN, {"reason": "busy"}).status == 202
    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    assert call("POST", PLAN_GENERATE, ONBOARDING_BODY).status == 409
    assert len(started) == 1


def test_a_check_in_whose_worker_cannot_start_fails_at_once_so_she_can_try_again(backend_db, monkeypatch):
    # [A5] A 503 must not leave a 'running' row behind: that would refuse her retry as 'running' for 16 minutes.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)] + [
        workout_row(sub, plan_id, day=day, status="missed") for day in ("2026-11-23", "2026-11-24")])

    down = handle_request(database, "POST", CHECK_IN, _claims(sub), {"reason": "busy"}, INVITED,
                          start_check_in=_failing_starter())
    assert down.status == 503
    assert handle_request(database, "GET", CHECK_IN, _claims(sub), None, INVITED).body == {
        "checkIn": {"due": True, "missedInARow": 2}, "latest": {"status": "failed"}}

    started = []
    retry = handle_request(database, "POST", CHECK_IN, _claims(sub), {"reason": "busy"}, INVITED,
                           start_check_in=started.append)
    assert (retry.status, started) == (202, [retry.body["id"]])


def _weather(database, sub, day):
    return handle_request(database, "GET", f"/weather/{day}", _claims(sub), None, INVITED)


def test_weather_is_the_melbourne_forecast_at_her_reminder_time_else_6pm_and_any_failure_is_a_503(
    backend_db, monkeypatch
):
    database = backend_db[0]
    # 01:30 on 25 Nov in Melbourne: her today is 2026-11-25.
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc))
    urls = []

    def fetch(url):
        urls.append(url)
        return open_meteo_hours(url)

    monkeypatch.setattr("backend.weather_forecast._fetch_json", fetch)

    # Reminder off: the run is taken to be at 6pm, at a fixed Melbourne point.
    reply = _weather(database, sub, "2026-11-25")
    assert (reply.status, reply.body) == (
        200,
        {"date": "2026-11-25", "time": "18:00", "tempC": 18, "rainChance": 18, "condition": "cloudy"},
    )
    assert "latitude=-37.81" in urls[-1] and "longitude=144.96" in urls[-1]

    # Her reminder time sets the hour (minutes rounded down); today + 6 is the window's last day.
    database.execute("UPDATE users SET reminder_time = '07:45' WHERE id = ?", (sub,))
    reply = _weather(database, sub, "2026-12-01")
    assert reply.status == 200
    assert (reply.body["date"], reply.body["tempC"], reply.body["rainChance"]) == ("2026-12-01", 7, 7)

    fetched = len(urls)
    for day, status, body in [
        ("not-a-date", 400, {"error": "bad date"}),
        ("20261201", 400, {"error": "bad date"}),  # only YYYY-MM-DD, like every other date the app sends
        ("2026-11-24", 404, {"error": "no forecast"}),  # yesterday, her time
        ("2026-12-02", 404, {"error": "no forecast"}),  # today + 7
    ]:
        refused = _weather(database, sub, day)
        assert (refused.status, refused.body) == (status, body), day
    assert len(urls) == fetched  # refused dates never call the weather service

    # An unverified login is refused the usual way; a login with no profile row yet gets 404.
    unverified = _unverified_claims()
    assert handle_request(database, "GET", "/weather/2026-11-25", unverified, None, INVITED).status == 403
    assert _weather(database, new_id(), "2026-11-25").status == 404

    # Any failure of the weather service is a 503, which the app hides.
    def raising(error):
        def fetch(url):
            raise error

        return fetch

    for case, broken in [
        ("timeout", raising(TimeoutError())),
        ("connection reset", raising(ConnectionResetError())),
        ("cut-off reply", raising(http.client.IncompleteRead(b""))),
        ("bad JSON", raising(ValueError("Expecting value"))),
        ("hour missing", lambda url: open_meteo_hours(
            url, time=[], temperature_2m=[], precipitation_probability=[], weather_code=[])),
        ("null temperature", lambda url: open_meteo_hours(url, temperature_2m=[None] * 24)),
    ]:
        monkeypatch.setattr("backend.weather_forecast._fetch_json", broken)
        failed = _weather(database, sub, "2026-11-25")
        assert (failed.status, failed.body) == (503, {"error": "weather unavailable"}), case


def test_insights_are_served_only_to_the_allowed_login_for_this_week_in_her_time_zone(backend_db, monkeypatch):
    # 14:30 UTC on Sunday 29 Nov is 01:30 on Monday 30 Nov in Melbourne: Sunday's run is last week.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 29, 14, 30, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-11-29", status="completed", actual_distance_km=4.0),
        workout_row(sub, plan_id, day="2026-11-30", status="completed", actual_distance_km=3.0),
        workout_row(sub, plan_id, day="2026-12-02"),
    ])

    stranger = handle_request(database, "GET", "/insights", _unverified_claims(), None, INVITED)
    assert (stranger.status, stranger.body) == (403, {"error": "not allowed"})

    response = handle_request(database, "GET", "/insights", _claims(sub), None, INVITED)

    assert response.status == 200
    assert response.body["today"] == "2026-11-30"
    assert {k: response.body["consistency"][k] for k in ("dataReady", "done", "total")} == {
        "dataReady": True, "done": 1, "total": 2,
    }
    volume = response.body["weeklyVolume"]
    assert (volume["dataReady"], volume["km"], volume["lastWeekKm"]) == (True, 3.0, 4.0)


PERIOD_STARTS = "/period" + "-starts"


def _period_starts(database, sub, method="GET", path=PERIOD_STARTS, body=None, claims=None):
    return handle_request(database, method, path, claims or _claims(sub), body, INVITED)


def _logged_starts(database, sub):
    """Her logged period starts as {date: id}, in the reply's order (newest first)."""
    response = _period_starts(database, sub)
    assert response.status == 200
    assert all(set(start) == {"id", "date"} for start in response.body["starts"])
    return {start["date"]: start["id"] for start in response.body["starts"]}


def test_she_can_log_change_and_delete_her_period_starts_and_refusals_save_nothing_and_never_echo_a_date(
    backend_db, monkeypatch
):
    # Thu 3 Dec, 10:00 in Melbourne (AEDT, UTC+11).
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    theirs = new_id()
    database.batch([
        user_row("someone-else"),
        ("INSERT INTO period_starts (id, user_id, start_date, created_at) VALUES (?, 'someone-else', ?, ?)",
         (theirs, "2026-11-20", "2026-11-20T08:00:00+00:00")),
    ])
    assert _logged_starts(database, sub) == {}

    # "Period started today" sends no date: the server uses her today. Older starts are logged with a date.
    for body in (None, {"date": "2026-11-05"}, {"date": "2026-10-08"}):
        assert _period_starts(database, sub, "POST", body=body).status == 204, body
    assert list(_logged_starts(database, sub)) == ["2026-12-03", "2026-11-05", "2026-10-08"]
    ids = _logged_starts(database, sub)

    refused = [
        # (case, method, path, body, expected status)
        ("today again", "POST", PERIOD_STARTS, {}, 409),
        ("a day already logged", "POST", PERIOD_STARTS, {"date": "2026-11-05"}, 409),
        ("tomorrow", "POST", PERIOD_STARTS, {"date": "2026-12-04"}, 400),
        ("over a year back", "POST", PERIOD_STARTS, {"date": "2025-10-29"}, 400),
        ("not a date", "POST", PERIOD_STARTS, {"date": "2026-13-01"}, 400),
        ("date as a number", "POST", PERIOD_STARTS, {"date": 20261201}, 400),
        ("not an object", "POST", PERIOD_STARTS, ["2026-12-01"], 400),
        ("move onto a day already logged", "PUT", f"{PERIOD_STARTS}/{ids['2026-12-03']}", {"date": "2026-11-05"}, 409),
        ("move to tomorrow", "PUT", f"{PERIOD_STARTS}/{ids['2026-12-03']}", {"date": "2026-12-04"}, 400),
        ("move with no date", "PUT", f"{PERIOD_STARTS}/{ids['2026-12-03']}", {}, 400),
        ("move another user's start", "PUT", f"{PERIOD_STARTS}/{theirs}", {"date": "2026-11-21"}, 404),
        ("delete another user's start", "DELETE", f"{PERIOD_STARTS}/{theirs}", None, 404),
        ("delete an unknown id", "DELETE", f"{PERIOD_STARTS}/{new_id()}", None, 404),
    ]
    for case, method, path, body, status in refused:
        response = _period_starts(database, sub, method, path, body)
        assert response.status == status, case
        assert set(response.body) == {"error"}, case
        assert "2026" not in repr(response.body) and "2025" not in repr(response.body), case
    assert _logged_starts(database, sub) == ids
    [their_row] = database.execute("SELECT user_id, start_date FROM period_starts WHERE id = ?", (theirs,))
    assert (their_row["user_id"], their_row["start_date"]) == ("someone-else", "2026-11-20")
    assert _period_starts(database, sub, claims=_unverified_claims()).status == 403

    # Fixing a wrong date keeps the start's id; deleting one removes only that start.
    moved = _period_starts(database, sub, "PUT", f"{PERIOD_STARTS}/{ids['2026-12-03']}", {"date": "2026-12-01"})
    assert moved.status == 204
    assert _logged_starts(database, sub) == {
        "2026-12-01": ids["2026-12-03"], "2026-11-05": ids["2026-11-05"], "2026-10-08": ids["2026-10-08"]}

    deleted = _period_starts(database, sub, "DELETE", f"{PERIOD_STARTS}/{ids['2026-11-05']}")
    assert deleted.status == 204
    assert list(_logged_starts(database, sub)) == ["2026-12-01", "2026-10-08"]


def test_period_start_days_follow_her_melbourne_today_a_year_back_inclusive_and_the_list_keeps_her_newest_12(
    backend_db, monkeypatch
):
    # 00:30 Fri 4 Dec in Melbourne (AEDT), still Thu 3 Dec in UTC.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 3, 13, 30, tzinfo=timezone.utc))

    # [A1] Her today and exactly a year back are allowed; a day either side is refused.
    for day, status in (("2026-12-04", 204), ("2025-12-04", 204), ("2026-12-05", 400), ("2025-12-03", 400)):
        assert _period_starts(database, sub, "POST", body={"date": day}).status == status, day
    ids = _logged_starts(database, sub)
    assert list(ids) == ["2026-12-04", "2025-12-04"]
    latest = f"{PERIOD_STARTS}/{ids['2026-12-04']}"

    # [A2] Re-picking the day a start already has (the ticked row in the sheet) saves fine, not a 409.
    assert _period_starts(database, sub, "PUT", latest, {"date": "2026-12-04"}).status == 204
    assert _logged_starts(database, sub) == ids

    # [A3] With more than 12 starts logged, the list is her newest 12, newest first.
    for month in range(1, 12):
        assert _period_starts(database, sub, "POST", body={"date": f"2026-{month:02d}-10"}).status == 204
    assert list(_logged_starts(database, sub)) == ["2026-12-04"] + [f"2026-{m:02d}-10" for m in range(11, 0, -1)]


HEALTH_SYNC = f"{PERIOD_STARTS}/health"
PERIOD_SOURCE = f"{PERIOD_STARTS}/source"


def _period_source(database, sub):
    response = _period_starts(database, sub)
    assert response.status == 200
    return response.body["source"]


def test_health_sync_keeps_health_starts_replaces_hand_starts_within_7_days_and_follows_changes_never_on_an_empty_list(
    backend_db, monkeypatch
):
    # Thu 3 Dec, 10:00 in Melbourne: the sync's window reaches back to 3 Dec 2025.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    database.batch([
        user_row("someone-else"),
        ("INSERT INTO period_starts (id, user_id, start_date, created_at) VALUES (?, 'someone-else', ?, ?)",
         (new_id(), "2026-11-27", "2026-11-27T08:00:00+00:00")),
    ])
    # Hand-logged before connecting: 7 days before a Health start, 8 days before one, and one with no match.
    for day in ("2026-11-23", "2026-10-25", "2025-12-05"):
        assert _period_starts(database, sub, "POST", body={"date": day}).status == 204, day
    assert _period_source(database, sub) == "app"

    # Not connected: the sync is refused and saves nothing.
    stale = _period_starts(database, sub, "PUT", HEALTH_SYNC, {"dates": ["2026-11-30"]})
    assert (stale.status, stale.body) == (409, {"error": "health not connected"})
    assert list(_logged_starts(database, sub)) == ["2026-11-23", "2026-10-25", "2025-12-05"]

    assert _period_starts(database, sub, "PUT", PERIOD_SOURCE, {"source": "health"}).status == 204
    assert _period_source(database, sub) == "health"
    # Older than the window: a Health start and a hand-logged one, both kept by every sync.
    database.batch([
        ("INSERT INTO period_starts (id, user_id, start_date, created_at, source) VALUES (?, ?, ?, ?, 'health')",
         (new_id(), sub, "2025-11-20", "2025-11-20T08:00:00+00:00")),
        ("INSERT INTO period_starts (id, user_id, start_date, created_at, source) VALUES (?, ?, ?, ?, 'app')",
         (new_id(), sub, "2025-11-01", "2025-11-01T08:00:00+00:00")),
    ])

    first = {"dates": ["2026-11-30", "2026-11-02", "2026-10-05"]}
    assert _period_starts(database, sub, "PUT", HEALTH_SYNC, first).status == 204
    synced = _logged_starts(database, sub)
    assert list(synced) == [
        "2026-11-30", "2026-11-02", "2026-10-25", "2026-10-05", "2025-12-05", "2025-11-20", "2025-11-01"]

    # Opening the app again sends the same list: the same starts, the same ids.
    assert _period_starts(database, sub, "PUT", HEALTH_SYNC, first).status == 204
    assert _logged_starts(database, sub) == synced

    # Moved (30 Nov to 1 Dec) and deleted (5 Oct) in Health: the same in Cadence; hand starts stay.
    moved = {"dates": ["2026-12-01", "2026-11-02"]}
    assert _period_starts(database, sub, "PUT", HEALTH_SYNC, moved).status == 204
    after_move = _logged_starts(database, sub)
    assert list(after_move) == ["2026-12-01", "2026-11-02", "2026-10-25", "2025-12-05", "2025-11-20", "2025-11-01"]

    # An empty read may only mean permission was turned off: nothing is deleted.
    assert _period_starts(database, sub, "PUT", HEALTH_SYNC, {"dates": []}).status == 204
    assert _logged_starts(database, sub) == after_move

    [their_row] = database.execute("SELECT start_date FROM period_starts WHERE user_id = 'someone-else'")
    assert their_row["start_date"] == "2026-11-27"


def test_while_health_is_connected_hand_logging_is_refused_bad_syncs_save_nothing_and_disconnect_keeps_the_dates(
    backend_db, monkeypatch
):
    # Thu 3 Dec, 10:00 in Melbourne.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    assert _period_starts(database, sub, "POST", body={"date": "2026-11-05"}).status == 204
    [hand_id] = _logged_starts(database, sub).values()

    assert _period_starts(database, sub, "PUT", PERIOD_SOURCE, {"source": "health"}).status == 204
    refused = [
        # (case, method, path, body, expected reply)
        ("hand log today", "POST", PERIOD_STARTS, None, (409, {"error": "health connected"})),
        ("hand log a day", "POST", PERIOD_STARTS, {"date": "2026-11-20"}, (409, {"error": "health connected"})),
        ("hand move", "PUT", f"{PERIOD_STARTS}/{hand_id}", {"date": "2026-11-06"}, (409, {"error": "health connected"})),
        ("hand delete", "DELETE", f"{PERIOD_STARTS}/{hand_id}", None, (409, {"error": "health connected"})),
        ("sync with tomorrow", "PUT", HEALTH_SYNC, {"dates": ["2026-11-30", "2026-12-04"]}, 400),
        ("sync over a year back", "PUT", HEALTH_SYNC, {"dates": ["2026-11-30", "2025-12-02"]}, 400),
        ("sync with a non-date", "PUT", HEALTH_SYNC, {"dates": ["2026-11-30", "2026-13-01"]}, 400),
        ("sync with a number", "PUT", HEALTH_SYNC, {"dates": [20261130]}, 400),
        ("sync with no list", "PUT", HEALTH_SYNC, {"dates": "2026-11-30"}, 400),
        ("sync not an object", "PUT", HEALTH_SYNC, ["2026-11-30"], 400),
        ("sync over 60 dates", "PUT", HEALTH_SYNC,
         {"dates": [(date(2026, 12, 3) - timedelta(days=day)).isoformat() for day in range(61)]}, 400),
        ("unknown source", "PUT", PERIOD_SOURCE, {"source": "phone"}, 400),
    ]
    for case, method, path, body, expected in refused:
        response = _period_starts(database, sub, method, path, body)
        if isinstance(expected, tuple):
            assert (response.status, response.body) == expected, case
        else:
            assert response.status == expected, case
            assert set(response.body) == {"error"}, case
        assert "2026" not in repr(response.body) and "2025" not in repr(response.body), case
    assert _logged_starts(database, sub) == {"2026-11-05": hand_id}
    assert _period_source(database, sub) == "health"

    # A year of 8-day-apart starts (46, more than any real year) all save; 5 Nov's hand start is 4 days from one.
    year = [(date(2026, 12, 3) - timedelta(days=8 * n)).isoformat() for n in range(46)]
    assert _period_starts(database, sub, "PUT", HEALTH_SYNC, {"dates": year}).status == 204
    rows = database.execute("SELECT start_date, source FROM period_starts WHERE user_id = ?", (sub,))
    assert sorted(row["start_date"] for row in rows) == sorted(year)
    assert {row["source"] for row in rows} == {"health"}

    # Disconnect keeps every date, hand logging works again and a stale phone's sync is refused.
    assert _period_starts(database, sub, "PUT", PERIOD_SOURCE, {"source": "app"}).status == 204
    assert _period_source(database, sub) == "app"
    assert database.execute("SELECT COUNT(*) AS n FROM period_starts WHERE user_id = ?", (sub,))[0]["n"] == 46
    assert _period_starts(database, sub, "POST", body={"date": "2026-12-02"}).status == 204
    stale = _period_starts(database, sub, "PUT", HEALTH_SYNC, {"dates": year})
    assert (stale.status, stale.body) == (409, {"error": "health not connected"})


def _shoes(database, sub, method="GET", body=None, claims=None):
    path = "/shoes/current" if method == "GET" else "/shoes"
    return handle_request(database, method, path, claims or _claims(sub), body, INVITED)


def _insights_shoe(database, sub):
    response = handle_request(database, "GET", "/insights", _claims(sub), None, INVITED)
    assert response.status == 200
    return response.body["shoe"]


def test_she_can_add_and_replace_her_shoes_and_insights_counts_done_runs_from_the_shoes_first_day(
    backend_db, monkeypatch
):
    # Thu 3 Dec, 10:00 in Melbourne (AEDT, UTC+11).
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    stranger = new_id()
    database.batch([
        user_row(stranger),
        workout_row(sub, None, day="2026-12-02", status="completed", title="Added run", actual_distance_km=9.0),
    ])

    # No shoes yet: Settings shows none and the Insights card stays locked.
    none_yet = _shoes(database, sub)
    assert (none_yet.status, none_yet.body) == (200, {"shoe": None})
    assert _insights_shoe(database, sub) == {"dataReady": False}
    refused = _shoes(database, sub, claims=_unverified_claims())
    assert (refused.status, refused.body) == (403, {"error": "not allowed"})

    # She adds a pair that has already run 60 km: it starts today.
    added = _shoes(database, sub, "POST", {"name": "  Cloudsurfer ", "startingKm": 60})
    assert added.status == 200
    assert isinstance(added.body["shoe"].pop("id"), str)
    assert added.body["shoe"] == {"name": "Cloudsurfer", "startingKm": 60, "startDate": "2026-12-03", "km": 60.0}

    # Done runs from today count (plan runs and one-offs; one with no distance adds nothing).
    # Yesterday's run, a missed run and another user's run don't.
    plan_id = new_id()
    database.batch([
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-12-03", status="completed", actual_distance_km=5.0),
        workout_row(sub, None, day="2026-12-03", status="completed", title="Added run", actual_distance_km=3.0),
        workout_row(sub, None, day="2026-12-03", status="completed", title="Added run"),
        workout_row(sub, plan_id, day="2026-12-03", status="missed", actual_distance_km=7.0),
        workout_row(stranger, None, day="2026-12-03", status="completed", actual_distance_km=11.0),
    ])
    assert _shoes(database, sub).body["shoe"]["km"] == 68.0
    assert _insights_shoe(database, sub) == {
        "dataReady": True, "name": "Cloudsurfer", "km": 68.0, "startDate": "2026-12-03",
    }

    # Next day she replaces them with a new pair: it starts from 0 and today; the old pair is kept, retired.
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)))
    replaced = _shoes(database, sub, "POST", {"name": "Novablast"})
    assert replaced.status == 200
    replaced.body["shoe"].pop("id")
    assert replaced.body["shoe"] == {"name": "Novablast", "startingKm": 0, "startDate": "2026-12-04", "km": 0.0}
    assert _insights_shoe(database, sub) == {
        "dataReady": True, "name": "Novablast", "km": 0.0, "startDate": "2026-12-04",
    }
    rows = database.execute("SELECT name, retired_on FROM shoes WHERE user_id = ?", (sub,))
    assert sorted((r["name"], r["retired_on"] or "") for r in rows) == [
        ("Cloudsurfer", "2026-12-04"), ("Novablast", ""),
    ]

    # Bad names or distances are refused with fixed text and save nothing.
    for body in (
        None, ["Pegasus"], {}, {"name": ""}, {"name": "   "}, {"name": "x" * 41}, {"name": 5},
        {"name": "Peg\nasus"}, {"name": "Peg\tasus"},
        {"name": "Pegasus", "startingKm": -1}, {"name": "Pegasus", "startingKm": 2001},
        {"name": "Pegasus", "startingKm": True}, {"name": "Pegasus", "startingKm": "10"},
    ):
        response = _shoes(database, sub, "POST", body)
        assert (response.status, response.body) == (400, {"error": "bad shoe"}), body
    assert _shoes(database, sub).body["shoe"]["name"] == "Novablast"
    assert _shoes(database, sub, "POST", {"name": "x" * 40, "startingKm": 2000}).status == 200

    # A login whose profile isn't made yet has nowhere to keep shoes.
    no_row = _shoes(database, new_id(), "POST", {"name": "Pegasus"})
    assert (no_row.status, no_row.body) == (404, {"error": "no profile"})


def test_a_shoe_save_that_clashes_with_another_current_pair_is_refused_with_409(backend_db, monkeypatch):
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))

    def clash(*_args):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: shoes.user_id")

    monkeypatch.setattr(app_api.running_shoes, "replace_shoe", clash)
    response = _shoes(database, sub, "POST", {"name": "Pegasus"})
    assert (response.status, response.body) == (409, {"error": "shoes changed"})


def test_shoes_added_in_miles_keep_their_decimal_km_and_a_not_a_number_or_infinite_distance_is_refused(
    backend_db, monkeypatch
):
    # [A3] [A4] The app sends miles as decimal km (2 dp); raw JSON can also carry NaN or Infinity.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc))
    for starting_km in (float("nan"), float("inf"), float("-inf")):
        response = _shoes(database, sub, "POST", {"name": "Pegasus", "startingKm": starting_km})
        assert (response.status, response.body) == (400, {"error": "bad shoe"}), starting_km
    assert _shoes(database, sub).body == {"shoe": None}

    added = _shoes(database, sub, "POST", {"name": "Pegasus", "startingKm": 16.09})
    assert added.status == 200
    assert (added.body["shoe"]["startingKm"], added.body["shoe"]["km"]) == (16.09, 16.1)


class _LoginCheckFailed(Exception):
    """What a live login checker raises: `kind` is refused, timeout or unavailable."""

    def __init__(self, kind):
        super().__init__(f"login {kind}")
        self.kind = kind


def _no_check_expected(service, login):
    raise AssertionError("no live check expected")


def _accounts_request(database, sub, method, path, body=None, check_login=_no_check_expected):
    return handle_request(database, method, path, _claims(sub), body, INVITED,
                          check_login=check_login, creds_key=TEST_CREDS_KEY)


_NOTHING_CONNECTED = {"coros": {"connected": False, "connectedAt": None},
                      "speediance": {"connected": False, "connectedAt": None}}


def test_settings_connects_coros_and_speediance_only_after_a_live_sign_in_and_never_shows_the_login_again(
        backend_db, capsys):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)

    before = _accounts_request(database, sub, "GET", "/me/accounts")
    assert (before.status, before.body) == (200, _NOTHING_CONNECTED)

    checked = []
    replies = []
    for service, login in (("coros", STORED_COROS), ("speediance", STORED_SPEEDIANCE)):
        saved = _accounts_request(database, sub, "PUT", f"/me/accounts/{service}", dict(login),
                                  check_login=lambda svc, sent: checked.append((svc, sent)))
        assert saved.status == 200, service
        assert saved.body[service]["connected"] is True and saved.body[service]["connectedAt"], service
        replies.append(saved.body)
    # Each login was tried live, as typed, before it was saved.
    assert checked == [("coros", STORED_COROS), ("speediance", STORED_SPEEDIANCE)]

    after = _accounts_request(database, sub, "GET", "/me/accounts")
    assert after.status == 200
    assert after.body["coros"]["connected"] is True and after.body["speediance"]["connected"] is True

    # Her sign-ins now use what she saved.
    creds = user_credentials(database, KEY_SECRETS, sub)
    assert (creds["COROS_EMAIL"], creds["COROS_PASSWORD"], creds["COROS_REGION"]) == (
        STORED_COROS["email"], STORED_COROS["password"], STORED_COROS["region"])
    assert (creds["SPEEDIANCE_EMAIL"], creds["SPEEDIANCE_PASSWORD"], creds["SPEEDIANCE_REGION"]) == (
        STORED_SPEEDIANCE["email"], STORED_SPEEDIANCE["password"], STORED_SPEEDIANCE["region"])

    # No reply (accounts or profile) and nothing printed holds an email or password.
    profile = handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    shown = json.dumps([before.body, *replies, after.body, profile.body]) + "".join(capsys.readouterr())
    for login in (STORED_COROS, STORED_SPEEDIANCE):
        assert login["email"] not in shown and login["password"] not in shown


def test_a_refused_timed_out_or_down_sign_in_or_a_bad_login_saves_nothing_and_never_echoes_it(backend_db, capsys):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)

    def failing(kind):
        def check(service, login):
            raise _LoginCheckFailed(kind)
        return check

    cases = [
        # (case, service, body, checker, expected status, expected body)
        ("wrong password", "coros", STORED_COROS, failing("refused"), 422, {"error": "login refused"}),
        ("sign-in timed out", "speediance", STORED_SPEEDIANCE, failing("timeout"), 422, {"error": "login timed out"}),
        ("wrong region", "coros", STORED_COROS, failing("wrong region"), 422, {"error": "wrong region"}),
        ("service down", "coros", STORED_COROS, failing("unavailable"), 422, {"error": "service unavailable"}),
        ("region not the service's", "coros", {**STORED_COROS, "region": "EU"}, _no_check_expected, 400,
         {"error": "bad login"}),
        ("empty password", "speediance", {**STORED_SPEEDIANCE, "password": ""}, _no_check_expected, 400,
         {"error": "bad login"}),
        ("unknown service", "strava", STORED_COROS, _no_check_expected, 404, None),
    ]
    for case, service, body, checker, status, reply in cases:
        response = _accounts_request(database, sub, "PUT", f"/me/accounts/{service}", dict(body), checker)
        assert response.status == status, case
        if reply is not None:
            assert response.body == reply, case
        shown = json.dumps(response.body) + "".join(capsys.readouterr())
        assert body["email"] not in shown and (not body["password"] or body["password"] not in shown), case

    assert database.execute("SELECT * FROM account_logins") == []
    assert _accounts_request(database, sub, "GET", "/me/accounts").body == _NOTHING_CONNECTED


def test_a_failed_replace_keeps_her_working_login_and_a_good_one_replaces_it(backend_db):
    # [A1] [A2]
    from tests.support.account_logins import CONNECTED_AT, store_login

    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    store_login(database, sub, "coros", STORED_COROS)
    new_login = {"email": "new.coros@example.com", "password": "N3w-Pass!", "region": "us"}

    def refused(service, login):
        raise _LoginCheckFailed("refused")

    failed = _accounts_request(database, sub, "PUT", "/me/accounts/coros", dict(new_login), refused)
    assert failed.status == 422
    creds = user_credentials(database, KEY_SECRETS, sub)
    assert (creds["COROS_EMAIL"], creds["COROS_PASSWORD"], creds["COROS_REGION"]) == (
        STORED_COROS["email"], STORED_COROS["password"], STORED_COROS["region"])
    assert _accounts_request(database, sub, "GET", "/me/accounts").body["coros"] == {
        "connected": True, "connectedAt": CONNECTED_AT}

    replaced = _accounts_request(database, sub, "PUT", "/me/accounts/coros", dict(new_login), lambda s, l: None)
    assert replaced.status == 200
    assert replaced.body["coros"]["connected"] is True and replaced.body["coros"]["connectedAt"] != CONNECTED_AT
    assert replaced.body["speediance"] == {"connected": False, "connectedAt": None}
    creds = user_credentials(database, KEY_SECRETS, sub)
    assert (creds["COROS_EMAIL"], creds["COROS_PASSWORD"], creds["COROS_REGION"]) == (
        new_login["email"], new_login["password"], new_login["region"])
    assert len(database.execute("SELECT * FROM account_logins WHERE user_id = ?", (sub,))) == 1


def test_a_login_save_refuses_malformed_input_before_signing_in_and_reads_only_a_known_failure_kind(
        backend_db, capsys):
    # [A3] [A4] [A5]
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    no_profile = _accounts_request(database, sub, "PUT", "/me/accounts/coros", dict(STORED_COROS))
    assert no_profile.status == 404  # no live sign-in for someone without a profile
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)

    bad_bodies = [
        ("email too long", {**STORED_COROS, "email": "a" * 243 + "@example.com"}),  # 255 characters
        ("password too long", {**STORED_COROS, "password": "p" * 129}),
        ("empty email", {**STORED_COROS, "email": ""}),
        ("email not text", {**STORED_COROS, "email": 12345}),
        ("password not text", {**STORED_COROS, "password": None}),
        ("no region", {"email": STORED_COROS["email"], "password": STORED_COROS["password"]}),
        ("region in the wrong case", {**STORED_COROS, "region": "US"}),
        ("a list, not an object", [STORED_COROS]),
        ("no body", None),
    ]
    for case, body in bad_bodies:
        response = _accounts_request(database, sub, "PUT", "/me/accounts/coros", body)
        assert (response.status, response.body) == (400, {"error": "bad login"}), case
        assert STORED_COROS["password"] not in "".join(capsys.readouterr()), case

    class _Odd(Exception):
        kind = "something new"

    def raises(error):
        def check(service, login):
            raise error
        return check

    for case, error in (("no kind", RuntimeError(f"boom {STORED_COROS['password']}")),
                        ("unknown kind", _Odd(STORED_COROS["email"]))):
        response = _accounts_request(database, sub, "PUT", "/me/accounts/coros", dict(STORED_COROS), raises(error))
        assert (response.status, response.body) == (422, {"error": "service unavailable"}), case
        printed = "".join(capsys.readouterr())
        assert STORED_COROS["email"] not in printed and STORED_COROS["password"] not in printed, case
    assert database.execute("SELECT * FROM account_logins") == []

    # Exactly at the limits is fine.
    longest = {"email": "a" * 242 + "@example.com", "password": "p" * 128, "region": "Global"}
    checked = []
    saved = _accounts_request(database, sub, "PUT", "/me/accounts/speediance", longest,
                              lambda service, login: checked.append(login))
    assert saved.status == 200 and saved.body["speediance"]["connected"] is True
    assert checked == [longest]


@pytest.mark.parametrize("service, stored", [("coros", STORED_COROS), ("speediance", STORED_SPEEDIANCE)])
def test_a_coros_or_speediance_account_another_person_uses_is_refused(backend_db, service, stored):
    # Each person's watch sync removes every `Cadence · ` entry, and GM2 pushes are named by date only (a shared GM2
    # account would get two people's workouts under one name), so neither account can serve two people.
    database = backend_db[0]
    db.apply_migrations(database)
    sub, partner = new_id(), new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    database.execute(*user_row(partner))
    store_login(database, partner, service, stored)
    accepted = lambda service, login: None  # noqa: E731

    same_account = {**stored, "email": stored["email"].upper(), "password": "Her-0wn-Pass!"}
    refused = _accounts_request(database, sub, "PUT", f"/me/accounts/{service}", same_account, accepted)
    assert (refused.status, refused.body) == (409, {"error": "account in use"})
    assert database.execute("SELECT service FROM account_logins WHERE user_id = ?", (sub,)) == []
    prefix = service.upper()
    partner_creds = user_credentials(database, KEY_SECRETS, partner)
    assert (partner_creds[f"{prefix}_EMAIL"], partner_creds[f"{prefix}_PASSWORD"]) == (
        stored["email"], stored["password"])


def test_a_refused_plan_build_leaves_her_saved_profile_as_it_was(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    store_logins_from(database, STORED_LOGIN_KEYS, sub)

    def post(body):
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=lambda run_id: None)

    def profile():
        return database.execute("SELECT age, weight_kg, height_cm, sex, running_background, runs_per_week_now,"
                                " injuries_json FROM users WHERE id = ?", (sub,))

    assert post(ONBOARDING_BODY).status == 202
    saved = profile()
    changed = {**ONBOARDING_BODY, "profile": {"age": 50, "weightKg": 80, "heightCm": 180, "sex": "male"},
               "background": {**ONBOARDING_BODY["background"], "injuries": []}}
    again = post(changed)
    assert (again.status, again.body) == (409, {"error": "already building"})
    assert profile() == saved


@pytest.mark.parametrize("field, value", [
    ("weightKg", float("inf")), ("weightKg", float("nan")), pytest.param("weightKg", 10 ** 400, id="weightKg-huge-int"),
    ("weightKg", 0), ("weightKg", 1001), ("heightCm", 1001),
])
def test_a_plan_build_refuses_an_infinite_or_absurd_weight_or_height(backend_db, field, value):
    # The app's step 1 takes any number over 0; past 1000 kg or cm is never a real answer.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    body = {**ONBOARDING_BODY, "profile": {**ONBOARDING_BODY["profile"], field: value}}

    response = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=lambda run_id: None)

    assert (response.status, response.body) == (400, {"error": "bad plan settings"})
    assert database.execute("SELECT id FROM plan_generation_runs") == []


def test_a_plan_build_saves_her_onboarding_heart_rate_before_it_starts_and_keeps_it_when_left_out(backend_db):
    # Heart rate from onboarding step 1 is on her profile before the build's worker reads it, so her first plan gets
    # heart-rate targets. Left out, what's saved stays (an older app can't wipe it); a bad pair starts nothing.
    database = backend_db[0]
    db.apply_migrations(database)
    sub = new_id()
    handle_request(database, "GET", "/me", _claims(sub), None, INVITED)
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def post(profile):
        body = {**ONBOARDING_BODY, "profile": {**ONBOARDING_BODY["profile"], **profile}}
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, INVITED,
                              start_plan_generation=started.append)

    # The pair's rules are PATCH /me's (tested there): one half pair and one bad pair show the build uses them.
    for bad in ({"lthrBpm": 153}, {"lthrBpm": 153, "maxHrBpm": 153}):
        response = post(bad)
        assert (response.status, response.body) == (400, {"error": "bad plan settings"}), bad
    assert database.execute("SELECT id FROM plan_generation_runs") == []
    assert read_heart_rate(database, sub) is None

    first = post({"lthrBpm": 153, "maxHrBpm": 169})
    assert first.status == 202
    assert started == [first.body["id"]]
    assert read_heart_rate(database, sub) == {"lthr_bpm": 153, "max_hr_bpm": 169}
    assert _me(database, sub)["lthrBpm"] == 153

    # A later build (the first one failed) without the keys keeps her saved values.
    database.execute("UPDATE plan_generation_runs SET status = 'failed'")
    again = post({})
    assert again.status == 202
    assert read_heart_rate(database, sub) == {"lthr_bpm": 153, "max_hr_bpm": 169}

    # [A3] A bad pair sent to a build refuses it without touching what's saved (heart rate or the rest of her profile).
    database.execute("UPDATE plan_generation_runs SET status = 'failed'")
    saved_profile = _me(database, sub)
    for bad in ({"lthrBpm": None, "maxHrBpm": 169}, {"lthrBpm": 170, "maxHrBpm": 169}):
        response = post({**bad, "weightKg": 70})
        assert (response.status, response.body) == (400, {"error": "bad plan settings"}), bad
    assert _me(database, sub) == saved_profile

    # [A4] Both null (the server still takes it) clears them back to effort targets.
    assert post({"lthrBpm": None, "maxHrBpm": None}).status == 202
    assert read_heart_rate(database, sub) is None


STRENGTH_DAYS = "/plan" + "/strength-days"


def _failing_starter(calls=None):
    """A background-job starter whose Lambda call fails, recording what it was asked to start in `calls`."""
    def start(job_id):
        if calls is not None:
            calls.append(job_id)
        raise RuntimeError("lambda down")
    return start


def _four_week_plan_from_30_nov(sub, minutes=(30, 30, 30)):
    """Her 4-week plan from Monday 30 Nov with one planned easy run in each later week (Tuesdays 8, 15 and 22 Dec, of
    `minutes`), so there's a week to change. Returns (plan_id, the first run's steps_json, rows for `database.batch`)."""
    plan_id = new_id()
    steps = [json.dumps([{"name": "Easy run", "duration_minutes": length}]) for length in minutes]
    rows = [plan_row(plan_id, sub, start_date="2026-11-30", weeks_total=4)] + [
        workout_row(sub, plan_id, day=day, steps_json=run_steps, planned_duration_seconds=length * 60)
        for day, run_steps, length in zip(("2026-12-08", "2026-12-15", "2026-12-22"), steps, minutes)]
    return plan_id, steps[0], rows


def test_post_plan_strength_days_maps_a_refusal_and_starts_the_exercises_job_only_when_days_need_them(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne, plan week 2 of 4 (runs on Tuesdays): the earliest change day is Tuesday 8 Dec.
    # The module's own tests cover each refusal and what a save writes; this covers the route's part only.
    database = backend_db[0]
    monday_10am = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, monday_10am)
    plan_id, _, rows = _four_week_plan_from_30_nov(sub)
    database.batch(rows)
    started = []

    def call(body, starter=started.append):
        return handle_request(database, "POST", STRENGTH_DAYS, _claims(sub), body, INVITED,
                              start_strength_fill=starter)

    for body in ({"strengthDays": "2-secret"}, {"strengthDays": True}, {"strengthDays": 1.5}, {}, None,
                 {"strengthDays": 3},  # 4 run days leave room for 2 strength days at most
                 {"strengthDays": 1, "sessionMinutes": 25}, {"strengthDays": 1, "sessionMinutes": "20-secret"},
                 {"strengthDays": 1, "sessionMinutes": 30.0}, {"strengthDays": 1, "sessionMinutes": True}):
        refused = call(body)
        assert (refused.status, refused.body) == (400, {"error": "bad strength days"}), body  # never echoes it

    # No Speediance login (no Gym Monster): adding strength days is refused with nothing saved; 0 stays allowed.
    store_login(database, sub, "coros", STORED_COROS)
    no_gym = call({"strengthDays": 1})
    assert (no_gym.status, no_gym.body) == (409, {"error": "can't change strength days",
                                                  "code": "gym_not_connected"})
    assert database.execute("SELECT id FROM workouts WHERE type = 'strength'") == []
    assert database.execute("SELECT strength_days_per_week FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_days_per_week": 0}]
    assert call({"strengthDays": 0}).status == 200
    assert started == []
    store_login(database, sub, "speediance", STORED_SPEEDIANCE)

    build_id = plan_generation_runs.start_run(database, sub, {}, monday_10am, limits_exempt=True)
    building = call({"strengthDays": 1})
    assert (building.status, building.body) == (409, {"error": "can't change strength days", "code": "plan_building"})
    plan_generation_runs.finish_run(database, build_id, "done", monday_10am)
    assert started == []

    counting = CountingDatabase(database)
    saved = handle_request(counting, "POST", STRENGTH_DAYS, _claims(sub),
                           {"strengthDays": 1, "strengthGoal": "tone"}, INVITED, start_strength_fill=started.append)

    assert saved.status == 200
    assert counting.calls == 4  # change_strength_days' 4: the route reads nothing more
    assert saved.body == {"strengthDaysPerWeek": 1, "strengthSessionMinutes": 30, "strengthChange": {
        "added": 3, "removed": 0, "weeksShort": 0, "firstDay": "2026-12-08", "lengthChanged": False,
        "exercisesPending": True}}
    assert started == [plan_id]

    database.execute("UPDATE workouts SET steps_json = ? WHERE type = \'strength\'", (json.dumps(sample_strength_workout()),))
    unchanged = call({"strengthDays": 1})
    assert unchanged.status == 200 and unchanged.body["strengthChange"]["exercisesPending"] is False
    assert started == [plan_id]  # every day already has its exercises: no job

    shorter = call({"strengthDays": 1, "sessionMinutes": 20})
    assert (shorter.body["strengthSessionMinutes"], shorter.body["strengthChange"]["lengthChanged"],
            shorter.body["strengthChange"]["exercisesPending"]) == (20, True, True)
    assert call({"strengthDays": 1, "strengthGoal": "bulk"}).status == 400
    assert _plan(database, sub)["strengthGoal"] == "tone"  # the goal she picked stays when a change doesn't name one
    assert started == [plan_id, plan_id]  # its upcoming days were written for 30 min: the job rewrites them

    database.execute("UPDATE workouts SET steps_json = NULL WHERE type = \'strength\'")
    tried = []
    # The days are saved; --strength-only fills them.
    still_saved = call({"strengthDays": 1}, starter=_failing_starter(tried))
    assert tried == [plan_id]
    assert (still_saved.status, still_saved.body["strengthChange"]["exercisesPending"]) == (200, False)


STRENGTH_GOAL = "/plan" + "/strength-goal"


def test_post_plan_strength_goal_saves_her_goal_starts_the_rewrite_only_when_needed_and_gives_a_place_back_when_it_cant(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne: the earliest change day is Tuesday 8 Dec. Her plan has 1 strength day a week and
    # an upcoming upper/core day (Wed 9) holding a workout written for `running`. The module's own tests cover what a
    # save writes; this covers the route's part only.
    database = backend_db[0]
    monday_10am = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, monday_10am)
    plan_id, _, rows = _four_week_plan_from_30_nov(sub)
    database.batch(rows + [
        ("UPDATE plans SET strength_days_per_week = 1 WHERE id = ?", (plan_id,)),
        strength_workout_row(sub, plan_id, day="2026-12-09", focus="upper_core", title="Upper body & core strength",
                             steps_json='{"exercises": []}', strength_goal="running"),
    ])
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def call(body, starter=started.append):
        return handle_request(database, "POST", STRENGTH_GOAL, _claims(sub), body, frozenset(),
                              start_strength_fill=starter)

    for body in ({"strengthGoal": "bulk-secret"}, {"strengthGoal": None}, {}, None, ["tone"],
                 {"strengthGoal": "tone", "addLegDays": 1}):
        refused = call(body)
        assert (refused.status, refused.body) == (400, {"error": "bad strength goal"}), body  # never echoes it

    # No workout for tone yet: the rewrite is needed, but its Lambda can't start, so her place goes back.
    not_started = call({"strengthGoal": "tone"}, starter=_failing_starter())
    assert (not_started.status, not_started.body) == (200, {
        "strengthGoal": "tone", "changed": True, "firstDay": "2026-12-08", "legDays": None, "exercisesPending": False,
        "exercisesNotStarted": True})
    assert usage_kinds(database, sub) == []
    assert _plan(database, sub)["strengthGoal"] == "tone"  # still there after a reload

    # Back to running: Wed 9 was already written for it, so no coach and no place.
    back = call({"strengthGoal": "running"})
    assert (back.status, back.body) == (200, {
        "strengthGoal": "running", "changed": True, "firstDay": "2026-12-08", "legDays": None, "exercisesPending": False,
        "exercisesNotStarted": False})
    assert started == [] and usage_kinds(database, sub) == []

    tone = call({"strengthGoal": "tone"})
    assert (tone.status, tone.body) == (200, {
        "strengthGoal": "tone", "changed": True, "firstDay": "2026-12-08", "legDays": None, "exercisesPending": True,
        "exercisesNotStarted": False})
    assert started == [plan_id]
    assert [kind for kind, _ in usage_kinds(database, sub)] == ["strength_fill"]

    same = call({"strengthGoal": "tone"})
    assert (same.status, same.body["changed"], same.body["exercisesPending"]) == (200, False, False)
    assert started == [plan_id] and len(usage_kinds(database, sub)) == 1

    # Asked for leg days too: Wed 9 is the plan's only upcoming strength day, and its runs leave no room.
    legs = call({"strengthGoal": "tone", "addLegDays": True})
    assert (legs.status, legs.body["changed"], legs.body["legDays"]) == (200, False, {"added": 0, "weeks": 1})

    plan = _plan(database, sub)
    assert (plan["strengthGoal"], plan["strengthDaysPerWeek"]) == ("tone", 1)

    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-12-07' WHERE id = ?", (plan_id,))
    paused = call({"strengthGoal": "running"})
    assert (paused.status, paused.body) == (409, {"error": "can't change strength goal", "code": "no_active_plan"})
    assert database.execute("SELECT strength_goal FROM plans WHERE id = ?", (plan_id,)) == [{"strength_goal": "tone"}]


PLAN_PACE = "/plan" + "/pace"


def test_a_pace_change_starts_the_coach_in_the_background_and_refuses_check_ins_builds_and_strength_changes_meanwhile(
        backend_db, monkeypatch):
    # Wednesday 25 Nov, plan week 2: Monday's and Tuesday's runs were missed (a check-in is due), next week is planned.
    # The module's own tests cover the re-plan itself; this covers the routes and the refusals around them.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)] + [
        workout_row(sub, plan_id, day=day, status="missed") for day in ("2026-11-23", "2026-11-24")] + [
        workout_row(sub, plan_id, day=day) for day in ("2026-11-30", "2026-12-02", "2026-12-04")])
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def call(method, path, body=None):
        return handle_request(database, method, path, _claims(sub), body, INVITED, start_pace_change=started.append)

    for body in ({"progression": "sprint-secret", "maxRunMin": 30}, {"progression": "habit", "maxRunMin": 15},
                 {"progression": "habit", "maxRunMin": True}, {"maxRunMin": 30}, None):
        refused = call("POST", PLAN_PACE, body)
        assert (refused.status, refused.body) == (400, {"error": "bad pace"}), body  # never echoes it
    unchanged = call("POST", PLAN_PACE, {"progression": "balanced", "maxRunMin": None})  # the plan's own pace
    assert (unchanged.status, unchanged.body["code"]) == (409, "unchanged")
    assert started == []

    counting = CountingDatabase(database)
    first = handle_request(counting, "POST", PLAN_PACE, _claims(sub), {"progression": "habit", "maxRunMin": 40},
                           INVITED, start_pace_change=started.append)
    assert first.status == 202
    assert counting.calls == 6  # start_pace_change's 5, then quieting the ease offer
    assert first.body == {"id": first.body["id"], "status": "running"}
    assert started == [first.body["id"]]
    status = call("GET", PLAN_PACE)
    assert status.status == 200
    assert {key: status.body[key] for key in ("status", "progression", "maxRunMin")} == {
        "status": "running", "progression": "habit", "maxRunMin": 40}

    # While the coach works, a second pace change, a check-in and a strength-day change are refused.
    again = call("POST", PLAN_PACE, {"progression": "goal_date", "maxRunMin": None})
    assert (again.status, again.body) == (409, {"error": "can't change pace", "code": "pace_change_running"})
    check = call("POST", CHECK_IN, {"reason": "busy"})
    assert (check.status, check.body["code"]) == (409, "pace_change_running")
    strength = call("POST", STRENGTH_DAYS, {"strengthDays": 1})
    assert (strength.status, strength.body["code"]) == (409, "pace_change_running")
    # And a build (here after the plan was finished by hand, so nothing else stops it).
    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    build = handle_request(database, "POST", PLAN_GENERATE, _claims(sub), ONBOARDING_BODY, INVITED,
                           start_plan_generation=started.append)
    assert (build.status, build.body) == (409, {"error": "pace change running"})
    assert started == [first.body["id"]]
    assert database.execute("SELECT id FROM check_ins") == []


def test_a_pace_change_whose_worker_cannot_start_fails_at_once_so_she_can_try_again(backend_db, monkeypatch):
    # [A9] A 503 must not leave a 'running' pace change behind: it would refuse her retry, her check-ins and her
    # strength-day changes until it went stale.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub), workout_row(sub, plan_id, day="2026-11-30")])
    body = {"progression": "habit", "maxRunMin": 40}

    down = handle_request(database, "POST", PLAN_PACE, _claims(sub), body, INVITED,
                          start_pace_change=_failing_starter())
    assert (down.status, down.body) == (503, {"error": "couldn't start the pace change"})
    assert handle_request(database, "GET", PLAN_PACE, _claims(sub), None, INVITED).body["status"] == "failed"

    started = []
    retry = handle_request(database, "POST", PLAN_PACE, _claims(sub), body, INVITED, start_pace_change=started.append)
    assert (retry.status, started) == (202, [retry.body["id"]])


def test_her_latest_pace_change_is_none_before_she_asks_for_one(backend_db, monkeypatch):
    # [A10] The app's poll on Plan's first load: a fixed reply, not a 404 or null.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))

    reply = handle_request(database, "GET", PLAN_PACE, _claims(sub), None, INVITED)

    assert (reply.status, reply.body) == (200, {"status": "none"})


PACE_ESTIMATE = PLAN_PACE + "/estimate"


def test_the_pace_sheet_estimate_says_whether_a_picked_pace_still_makes_her_goal_date_and_writes_nothing(
        backend_db, monkeypatch):
    # Wednesday 25 Nov, plan week 2 of 8 (from Mon 16 Nov), 90 running minutes planned this week. A goal date half a
    # year on fits even at the gentlest pace; one 11 days away doesn't, and the gentler pace is no sooner. A plan
    # without a goal date has nothing to say. Plain code: nothing is saved.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub, progression="balanced")] + [
        workout_row(sub, plan_id, day=day, planned_duration_seconds=1800,
                    steps_json=json.dumps([{"name": "Easy run", "duration_minutes": 30}]))
        for day in ("2026-11-23", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-02", "2026-12-04")])

    def estimate(body):
        return handle_request(database, "POST", PACE_ESTIMATE, _claims(sub), body, INVITED)

    def set_goal_date(target_date):
        database.execute("UPDATE plans SET target_date = ? WHERE id = ?", (target_date, plan_id))

    no_date = estimate({"progression": "habit"})
    assert (no_date.status, no_date.body) == (200, {"hasGoalDate": False})

    set_goal_date("2027-06-27")
    for progression in ("habit", "balanced", "goal_date"):
        far = estimate({"progression": progression})
        assert far.status == 200, progression
        assert set(far.body) == {"hasGoalDate", "fits", "weeksLate", "readyBy"}, progression
        assert (far.body["hasGoalDate"], far.body["fits"], far.body["weeksLate"]) == (True, True, 0), progression
        assert date.fromisoformat(far.body["readyBy"]).weekday() == 6, progression  # a Sunday

    set_goal_date("2026-12-06")
    soon = {progression: estimate({"progression": progression}).body for progression in ("habit", "goal_date")}
    for progression, reply in soon.items():
        assert (reply["hasGoalDate"], reply["fits"]) == (True, False), progression
        assert reply["weeksLate"] >= 1, progression
        assert date.fromisoformat(reply["readyBy"]) > date(2026, 12, 6), progression
    assert soon["habit"]["weeksLate"] >= soon["goal_date"]["weeksLate"]

    for bad in ({"progression": "sprint-secret"}, {}, None, ["habit"]):
        refused = estimate(bad)
        assert refused.status == 400, bad
        assert "secret" not in json.dumps(refused.body), bad  # never echoes her input

    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    assert estimate({"progression": "habit"}).status in (404, 409)  # no active plan
    for table in ("pace_changes", "adjustments", "plan_generation_runs"):
        assert database.execute(f"SELECT id FROM {table}") == [], table


HOLD_WEEK = "/plan" + "/hold-week"


def test_post_plan_hold_week_replies_with_the_hold_and_when_the_watch_catches_up_or_a_refusal_code(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne, plan week 2 of 4. The module's own tests cover the hold's rules.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    plan_id, _, rows = _four_week_plan_from_30_nov(sub, minutes=(20, 30, 30))
    database.batch(rows)

    counting = CountingDatabase(database)
    held = handle_request(counting, "POST", HOLD_WEEK, _claims(sub), None, INVITED)

    assert (held.status, held.body) == (200, {"holdWeek": {"weekStart": "2026-12-14", "shortened": 1,
                                                           "alreadyHeld": False}, "watchUpdate": "tonight"})
    assert counting.calls == 4  # hold_next_week's 3, then quieting the ease offer
    database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))
    refused = handle_request(database, "POST", HOLD_WEEK, _claims(sub), None, INVITED)
    assert (refused.status, refused.body) == (409, {"error": "can't hold next week", "code": "no_active_plan"})


EASE_OFFER_DISMISS = "/today" + "/ease-offer/dismiss"


def _four_week_plan_with_2_hard_runs(sub, note=None):
    """`_four_week_plan_from_30_nov` plus two done runs (Thu 3 and Sat 5 Dec) she rated hard (with `note`), so the
    ease card shows on Monday 7 Dec. Returns (plan_id, rows for `database.batch`)."""
    plan_id, steps, rows = _four_week_plan_from_30_nov(sub)
    for day in ("2026-12-03", "2026-12-05"):
        workout_id = new_id()
        rows += [workout_row(sub, plan_id, day=day, workout_id=workout_id, status="completed", steps_json=steps),
                 feedback_row(sub, workout_id, "hard", note=note)]
    return plan_id, rows


def test_today_offers_to_ease_the_plan_without_any_note_until_she_dismisses_or_holds_and_never_while_paused(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne, plan week 2 of 4 (a later week to ease). The rule itself is tested in
    # test_ease_offer.py; this covers Today's reply, the dismiss route and a hold quieting it.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    plan_id, rows = _four_week_plan_with_2_hard_runs(sub, note="calf sore all week")
    database.batch(rows)

    def offer():
        body = _today(database, sub)
        assert "sore" not in json.dumps(body), body  # never a note
        return body.get("easeOffer")

    assert offer() is True
    dismissed = handle_request(database, "POST", EASE_OFFER_DISMISS, _claims(sub), None, INVITED)
    assert (dismissed.status, dismissed.body) == (200, {"easeOffer": False})
    assert offer() is False

    # Holding next week quiets it, as a dismissal does.
    database.execute("DELETE FROM ease_offer_dismissals")
    assert offer() is True
    assert handle_request(database, "POST", HOLD_WEEK, _claims(sub), None, INVITED).status == 200
    assert offer() is False

    # A paused plan has no offer at all.
    database.execute("DELETE FROM ease_offer_dismissals")
    database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))
    assert "easeOffer" not in _today(database, sub)


def test_a_started_pace_change_quiets_the_ease_offer_and_a_failed_quieting_never_fails_the_hold_or_the_pace_start(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne, plan week 2 of 4, her last 2 rated runs hard: the card shows.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    plan_id, rows = _four_week_plan_with_2_hard_runs(sub)
    database.batch(rows)
    started = []

    def pace(body):
        return handle_request(database, "POST", PLAN_PACE, _claims(sub), body, INVITED,
                              start_pace_change=started.append)

    assert _today(database, sub)["easeOffer"] is True
    assert pace({"progression": "balanced", "maxRunMin": None}).status == 409  # unchanged: refused
    assert _today(database, sub)["easeOffer"] is True
    assert pace({"progression": "habit", "maxRunMin": 40}).status == 202
    assert _today(database, sub)["easeOffer"] is False

    # The change is saved before the card is quieted: a failed quieting still answers as the change did.
    database.execute("DELETE FROM ease_offer_dismissals")
    database.execute("UPDATE pace_changes SET status = 'done'")

    def broken(*_args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(app_api.ease_offer, "dismiss_ease_offer", broken)
    assert pace({"progression": "goal_date", "maxRunMin": None}).status == 202
    database.execute("UPDATE pace_changes SET status = 'done'")
    assert handle_request(database, "POST", HOLD_WEEK, _claims(sub), None, INVITED).status == 200


def test_a_build_past_her_limit_is_a_409_with_the_day_it_lifts_and_a_build_that_never_started_gives_its_place_back(
        backend_db, monkeypatch):
    # Wednesday 25 Nov, 12:00 Melbourne; one build was claimed the day before.
    database = backend_db[0]
    now = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, now)
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    [earlier] = take_places(database, sub, ("plan_build",), now)
    started = []

    def post(body=ONBOARDING_BODY, starter=started.append, exempt=frozenset()):
        return handle_request(database, "POST", PLAN_GENERATE, _claims(sub), body, exempt,
                              start_plan_generation=starter)

    # The build's Lambda never started: the coach was never asked, so her place goes back.
    assert post(starter=_failing_starter()).status == 503
    assert usage_kinds(database, sub) == [("plan_build", earlier)]

    first = post()
    assert first.status == 202
    assert usage_kinds(database, sub) == [("plan_build", earlier), ("plan_build", first.body["id"])]
    plan_generation_runs.finish_run(database, first.body["id"], "failed", now)  # a failed build still counts

    profile_before = database.execute("SELECT age, weight_kg FROM users WHERE id = ?", (sub,))
    runs_before = database.execute("SELECT id FROM plan_generation_runs ORDER BY id")
    older = {**ONBOARDING_BODY, "profile": {**ONBOARDING_BODY["profile"], "age": 35, "weightKg": 70}}
    refused = post(older)
    assert (refused.status, refused.body) == (409, {
        "error": "limit reached", "code": "plan_build_limit", "limit": 2, "windowDays": 30, "availableFrom": "2026-12-24"})
    assert started == [first.body["id"]]
    assert database.execute("SELECT id FROM plan_generation_runs ORDER BY id") == runs_before
    assert database.execute("SELECT age, weight_kg FROM users WHERE id = ?", (sub,)) == profile_before
    assert len(usage_kinds(database, sub)) == 2

    # On the exempt list: never refused, never counted.
    assert post(older, exempt=INVITED).status == 202
    assert len(usage_kinds(database, sub)) == 2


def test_check_ins_and_pace_changes_past_her_limit_are_409s_with_the_day_and_ones_that_never_started_count_nothing(
        backend_db, monkeypatch):
    # Wednesday 25 Nov, 12:00 Melbourne: two missed runs (a check-in is due), next week planned.
    database = backend_db[0]
    now = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, now)
    plan_id = new_id()
    database.batch([plan_row(plan_id, sub)] + [
        workout_row(sub, plan_id, day=day, status="missed") for day in ("2026-11-23", "2026-11-24")] + [
        workout_row(sub, plan_id, day="2026-11-30")])
    pace = {"progression": "habit", "maxRunMin": 40}

    def call(path, body, **starter):
        return handle_request(database, "POST", path, _claims(sub), body, frozenset(), **starter)

    assert call(CHECK_IN, {"reason": "busy"}, start_check_in=_failing_starter()).status == 503
    assert call(PLAN_PACE, pace, start_pace_change=_failing_starter()).status == 503
    assert usage_kinds(database, sub) == []

    take_places(database, sub, ("check_in", "pace_change", "strength_fill", "check_in"), now)
    started = []
    check = call(CHECK_IN, {"reason": "busy"}, start_check_in=started.append)
    assert (check.status, check.body) == (409, {
        "error": "limit reached", "code": "coach_job_limit", "limit": 4, "windowDays": 30, "availableFrom": "2026-12-21"})
    changed = call(PLAN_PACE, pace, start_pace_change=started.append)
    assert (changed.status, changed.body) == (409, {
        "error": "limit reached", "code": "coach_job_limit", "limit": 4, "windowDays": 30, "availableFrom": "2026-12-21"})
    assert started == []
    assert database.execute("SELECT id FROM check_ins WHERE status = 'running'") == []
    assert database.execute("SELECT id FROM pace_changes WHERE status = 'running'") == []
    assert len(usage_kinds(database, sub)) == 4


def test_a_strength_change_whose_fill_never_started_gives_its_place_back_and_one_past_her_limit_saves_nothing(
        backend_db, monkeypatch):
    # Monday 7 Dec, 10:00 Melbourne: new strength days have no exercises yet, so the change starts the fill.
    database = backend_db[0]
    monday_10am = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    sub = _jas_with_a_profile(database, monkeypatch, monday_10am)
    plan_id, _, rows = _four_week_plan_from_30_nov(sub)
    database.batch(rows)
    store_logins_from(database, STORED_LOGIN_KEYS, sub)
    started = []

    def call(body, starter=started.append):
        return handle_request(database, "POST", STRENGTH_DAYS, _claims(sub), body, frozenset(),
                              start_strength_fill=starter)

    not_started = call({"strengthDays": 1}, starter=_failing_starter())
    assert (not_started.status, not_started.body["strengthChange"]["exercisesPending"]) == (200, False)
    assert usage_kinds(database, sub) == []

    assert call({"strengthDays": 1}).status == 200  # the days still need exercises: the fill starts and counts
    assert started == [plan_id]
    assert [kind for kind, _ in usage_kinds(database, sub)] == ["strength_fill"]

    take_places(database, sub, ("check_in", "pace_change", "check_in"), monday_10am)
    days_before = database.execute("SELECT id, status FROM workouts WHERE type = 'strength' ORDER BY id")
    refused = call({"strengthDays": 2})
    assert (refused.status, refused.body) == (409, {
        "error": "limit reached", "code": "coach_job_limit", "limit": 4, "windowDays": 30, "availableFrom": "2027-01-03"})
    assert started == [plan_id]
    assert database.execute("SELECT strength_days_per_week FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_days_per_week": 1}]
    assert database.execute("SELECT id, status FROM workouts WHERE type = 'strength' ORDER BY id") == days_before


def test_plan_days_take_their_kind_from_the_session_type(backend_db, monkeypatch):
    # [A1] Tue 1 Dec, plan week Mon 30 Nov - Sun 6 Dec. The Plan reply's `kind` reads the run's session type (a
    # walk-run is `walk`, a long easy run `long`, any other run `run`, also one with none). A completed run reads
    # `done` with its km.
    database = backend_db[0]
    sub = _jas_with_a_profile(database, monkeypatch, datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc))
    plan_id = new_id()
    days = {  # day: (session type, expected kind)
        "2026-11-30": ("easy_run", "run"),
        "2026-12-01": ("walk_run", "walk"),
        "2026-12-02": ("long_easy_run", "long"),
        "2026-12-03": (None, "run"),
        "2026-12-05": ("intervals", "run"),
    }
    database.batch([plan_row(plan_id, sub, start_date="2026-11-30")] + [
        workout_row(sub, plan_id, day=day, session_type=session_type, planned_duration_seconds=1800,
                    **({"status": "completed", "actual_distance_km": 5.2, "actual_duration_seconds": 1800}
                       if day == "2026-11-30" else {}))
        for day, (session_type, _) in days.items()])

    plan = _plan(database, sub)

    assert {day: _reply_day(plan, day)["kind"] for day in days} == {day: kind for day, (_, kind) in days.items()}
    done = _reply_day(plan, "2026-11-30")
    assert (done["status"], done["distanceKm"]) == ("done", 5.2)
    assert (_reply_day(plan, "2026-12-01")["status"], _reply_day(plan, "2026-12-01")["distanceKm"]) == ("today", None)
