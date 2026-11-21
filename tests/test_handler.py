"""The Lambda entry point (`backend/handler.py`): one invocation is one nightly run.

Seam: `handler(event, context)`. Only the system boundaries are faked: Secrets Manager
(`fake_secrets_manager`), the database (`backend_db`) and the nightly comparison itself.
"""

import json
import sqlite3

import pytest

from backend import db, nightly
from tests.support import fake_secrets_manager
from tests.support.core_rows import new_id, user_row
from tests.support.fake_coros_api import COROS_CREDS


def test_each_invocation_re_reads_the_secret_and_a_failed_run_raises_a_fixed_error(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    runs = []
    monkeypatch.setattr(nightly, "run_nightly", lambda database, creds, uid, today: runs.append(uid))

    leftover_password = "old-secret-pw-not-in-coros"
    calls = fake_secrets_manager.install(monkeypatch, response=[
        {"SecretString": json.dumps(COROS_CREDS)},
        {"SecretString": json.dumps(COROS_CREDS)},
        # The password was removed from the secret: the next run must see that, not a cached copy.
        {"SecretString": json.dumps({"COROS_EMAIL": COROS_CREDS["COROS_EMAIL"], "TURSO_AUTH_TOKEN": leftover_password})},
    ])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert len(calls) == 2
    assert runs == [user_id, user_id]

    with pytest.raises(RuntimeError) as error_info:
        handler({}, None)

    out, err = capsys.readouterr()
    assert len(calls) == 3
    assert str(error_info.value) == "nightly run failed"
    assert err.strip() == "error: run_nightly: COROS credentials missing"
    shown = out + err + str(error_info.value)
    for value in (COROS_CREDS["COROS_EMAIL"], COROS_CREDS["COROS_PASSWORD"], leftover_password):
        assert value not in shown


API_EMAIL = "jas@example.test"
ID_TOKEN = "eyJ-secret-id-token-value"


def _api_event(claims, method="GET", path="/me", body=None):
    """An API Gateway HTTP API (payload 2.0) event, as the JWT authorizer passes it on."""
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "headers": {"authorization": f"Bearer {ID_TOKEN}", "content-type": "application/json"},
        "requestContext": {"http": {"method": method, "path": path}},
        "isBase64Encoded": False,
    }
    if claims is not None:
        event["requestContext"]["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    if body is not None:
        event["body"] = body
    return event


class _BrokenDatabase:
    def execute(self, sql, params=()):
        raise sqlite3.OperationalError("disk I/O error")

    def batch(self, statements):
        raise sqlite3.OperationalError("disk I/O error")


def test_api_handler_turns_an_http_api_event_into_a_json_response_and_never_shows_the_token(
    backend_db, monkeypatch, capsys
):
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    fake_secrets_manager.install(
        monkeypatch, response={"SecretString": json.dumps({"CADENCE_API_ALLOWED_EMAIL": API_EMAIL})}
    )
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    sub = new_id()
    claims = {"sub": sub, "email": API_EMAIL, "email_verified": "true"}

    ok = api_handler(_api_event(claims), None)
    assert ok["statusCode"] == 200
    assert ok["headers"]["content-type"].startswith("application/json")
    profile = json.loads(ok["body"])
    assert (profile["id"], profile["email"]) == (sub, API_EMAIL)

    no_login = api_handler(_api_event(None), None)
    assert no_login["statusCode"] == 401

    bad_body = api_handler(_api_event(claims, method="POST", body="{not json"), None)
    assert bad_body["statusCode"] == 400

    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: _BrokenDatabase())
    down = api_handler(_api_event(claims), None)
    assert down["statusCode"] == 503
    assert json.loads(down["body"]) == {"error": "server unavailable"}

    out, err = capsys.readouterr()
    shown = out + err + json.dumps([ok, no_login, bad_body, down])
    assert ID_TOKEN not in shown
    assert "disk I/O error" not in shown
