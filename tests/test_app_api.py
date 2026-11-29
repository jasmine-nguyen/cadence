"""The app's server addresses (`backend/app_api.py`), with no AWS involved.

Seam: `handle_request(database, method, path, claims, body, allowed_email)`. Only the
database is a real boundary here (`backend_db`: local SQLite and fake Turso).
"""

from backend import app_api, db
from backend.app_api import Response, handle_request
from tests.support.core_rows import feedback_row, new_id, plan_row, user_row, workout_row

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


def test_the_activities_list_and_a_runs_page_show_the_users_saved_done_runs_by_month_newest_first(backend_db):
    # Only done rows of the logged-in user show. Moving time is m:ss (h:mm:ss from an hour), pace is
    # m:ss per km, the summary's moving time is h:mm. Missing start time, distance or heart rate falls back.
    database, backend_name, _, _ = backend_db
    db.apply_migrations(database)
    sub, stranger, plan_id = new_id(), new_id(), new_id()
    database.batch([
        user_row(sub),
        user_row(stranger),
        plan_row(plan_id, sub),
        workout_row(sub, plan_id, day="2026-08-03", status="done", workout_id="aug-easy", title="Easy run",
                    coros_activity_id="act-1", actual_started_at="2026-08-03T06:05:00+10:00",
                    actual_duration_s=1950, actual_distance_km=3.0, actual_avg_hr=141),
        workout_row(sub, None, day="2026-07-15", status="done", workout_id="jul-long", title="Long run",
                    type="long", coros_activity_id="act-2", actual_started_at="2026-07-15T18:12:00+10:00",
                    actual_duration_s=3900, actual_distance_km=6.5, actual_avg_hr=150),
        workout_row(sub, None, day="2026-07-13", status="done", workout_id="jul-walk", title="Easy walk",
                    type="walk", coros_activity_id="act-3", actual_duration_s=930),  # saved before start times
        workout_row(sub, plan_id, day="2026-08-05", workout_id="planned"),
        workout_row(sub, plan_id, day="2026-08-04", status="missed", workout_id="missed"),
        workout_row(stranger, None, day="2026-08-02", status="done", workout_id="theirs", coros_activity_id="act-9",
                    actual_started_at="2026-08-02T07:00:00+10:00", actual_duration_s=1800,
                    actual_distance_km=4.0, actual_avg_hr=140),
        feedback_row(sub, "aug-easy", "easy"),
        feedback_row(sub, "jul-long", "hard"),
    ])
    aug_easy = {
        "id": "aug-easy", "title": "Easy run", "type": "run", "dateLabel": "Mon 3 Aug · 6:05am",
        "distance": "3.00 km", "movingTime": "32:30", "avgPace": "10:50", "avgHr": "141", "felt": "easy",
        "splits": [],
    }
    jul_long = {
        "id": "jul-long", "title": "Long run", "type": "run", "dateLabel": "Wed 15 Jul · 6:12pm",
        "distance": "6.50 km", "movingTime": "1:05:00", "avgPace": "10:00", "avgHr": "150", "felt": "hard",
        "splits": [],
    }
    list_path = "/" + "activities"

    listed = handle_request(database, "GET", list_path, _claims(sub), None, JAS_EMAIL)

    assert listed.status == 200, backend_name
    assert listed.body["summary"] == {"runs": 3, "totalKm": "9.5", "movingTime": "1:53"}
    assert [m["label"] for m in listed.body["months"]] == ["August 2026", "July 2026"]
    august, july = (m["activities"] for m in listed.body["months"])
    assert august == [aug_easy]
    assert [a["id"] for a in july] == ["jul-long", "jul-walk"]
    assert july[0] == jul_long
    walk = july[1]
    assert "felt" not in walk
    assert {k: walk[k] for k in ("title", "type", "dateLabel", "movingTime", "avgPace", "avgHr", "splits")} == {
        "title": "Easy walk", "type": "walk", "dateLabel": "Mon 13 Jul", "movingTime": "15:30",
        "avgPace": "–", "avgHr": "–", "splits": [],
    }

    # A run's page: the same row (no splits saved yet). Another user's, a not-done or an unknown id is 404.
    detail = handle_request(database, "GET", f"{list_path}/aug-easy", _claims(sub), None, JAS_EMAIL)
    assert (detail.status, detail.body) == (200, aug_easy)
    for workout_id in ("theirs", "missed", "planned", "nope"):
        refused = handle_request(database, "GET", f"{list_path}/{workout_id}", _claims(sub), None, JAS_EMAIL)
        assert (refused.status, refused.body) == (404, {"error": "not found"}), workout_id
