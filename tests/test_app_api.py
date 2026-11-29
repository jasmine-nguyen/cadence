"""The app's server addresses (`backend/app_api.py`), with no AWS involved.

Seam: `handle_request(database, method, path, claims, body, allowed_email)`. Only the
database is a real boundary here (`backend_db`: local SQLite and fake Turso).
"""

from backend import app_api, db
from backend.app_api import Response, handle_request
from tests.support.core_rows import new_id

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
