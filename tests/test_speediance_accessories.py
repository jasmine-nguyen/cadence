"""The equipment check: prints Speediance's accessories and each exercise's, never the session or a raw reply."""

import json
import urllib.error
import urllib.parse

import pytest

from backend import speediance_accessories
from backend.speediance_client import SpeedianceCliError, cli_environment
from tests.support.commands import command_exit_code
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS

TOKEN, USER_ID = "session-token-1", "4242-secret-user-id"
LIBRARY = [
    {"id": 1, "name": "Barbell Bench Press", "muscle": "Pecs", "tab": "Training"},
    {"id": 2, "name": "Incline Barbell Bench Press", "muscle": "Pecs", "tab": "Training"},
    {"id": 3, "name": "Push-Up", "muscle": "Pecs", "tab": "Bodyweight"},
]
EXERCISES = [{"id": 1, "accessories": "4,1"}, {"id": 2, "accessories": "4,99"}, {"id": 3, "accessories": None}]
REPLIES = {
    "app/accessories/list": {"code": 0, "data": [{"id": 1, "name": "Flat Bench"}, {"id": 4, "name": "Barbell "}]},
    "app/accessories/listByDeviceTypes": {"code": 7, "message": f"no route for {USER_ID}"},
    "mobile/accessories/user/list": {"code": 0, "data": {"appUserId": USER_ID, "owned": []}},
    "app/actionLibraryGroup/list": {"code": 0, "data": EXERCISES},
}


class FakeSpeedianceApi:
    """Stands in for the opener: answers by path (an exception is raised), records each request."""

    def __init__(self, replies):
        self.replies = replies
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        reply = self.replies[urllib.parse.urlsplit(request.full_url).path.removeprefix("/api/")]
        if isinstance(reply, Exception):
            raise reply
        return _Response(json.dumps(reply).encode())


class _Response:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


@pytest.fixture
def run_check(monkeypatch, tmp_path):
    """Runs the command against `replies`; returns (exit code, the fake API)."""
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))

    def signed_in_library(creds):
        cache = tmp_path / cli_environment(creds)["SPEEDIANCE_TOKEN_CACHE"]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"token": TOKEN, "user_id": USER_ID}))
        return LIBRARY

    monkeypatch.setattr(speediance_accessories, "get_secrets", dict)
    monkeypatch.setattr(speediance_accessories, "connect", lambda secrets: None)
    monkeypatch.setattr(speediance_accessories, "user_credentials", lambda *_: SPEEDIANCE_CREDS)
    monkeypatch.setattr(speediance_accessories, "get_library", signed_in_library)

    def run(replies):
        api = FakeSpeedianceApi(replies)
        monkeypatch.setattr(speediance_accessories, "NO_REDIRECT_OPENER", api)
        return command_exit_code(speediance_accessories.main, ["--user-id", "u1"]), api

    return run


def test_check_prints_accessories_and_each_exercises_equipment_without_the_session_or_raw_replies(run_check, capsys):
    code, api = run_check(REPLIES)

    output = capsys.readouterr()
    assert code == 0
    assert "all accessories: 2\n  1: Flat Bench\n  4: Barbell\n" in output.out
    assert "accessories for device type 1: not available (refused, code 7)" in output.out
    assert "other shape, fields: appUserId, owned" in output.out
    assert "  Training: 2 of 2\n  Bodyweight: 0 of 1\n" in output.out
    assert "e.g. Barbell Bench Press → Barbell + Flat Bench" in output.out
    assert "e.g. Incline Barbell Bench Press → Barbell + unknown id 99" in output.out
    assert "1 (none listed)" in output.out
    for secret in (TOKEN, USER_ID, *SPEEDIANCE_CREDS.values()):
        assert secret not in output.out + output.err
    assert {request.get_method() for request in api.requests} == {"GET"}
    assert all(request.full_url.startswith("https://api2.speediance.com/api/") for request in api.requests)
    assert all(request.get_header("Token") == TOKEN for request in api.requests)
    assert api.requests[-1].full_url.endswith("?ids=1&ids=2&ids=3")


def test_the_account_list_shows_each_items_yes_no_fields_and_no_other_values(run_check, capsys):
    rows = [{"id": 51, "name": "Flat Bench", "appUserId": USER_ID, "owned": 1, "hidden": False, "sort": 7},
            {"id": 52, "name": "AeroRow", "appUserId": USER_ID, "owned": 0, "hidden": False, "sort": 8}]
    code, _ = run_check({**REPLIES, "mobile/accessories/user/list": {"code": 0, "data": rows}})

    output = capsys.readouterr().out
    assert code == 0
    assert "  51: Flat Bench (hidden=0, owned=1)\n  52: AeroRow (hidden=0, owned=0)\n" in output
    assert "  fields: appUserId, hidden, id, name, owned, sort\n" in output
    assert USER_ID not in output


def test_exercises_are_read_in_chunks(monkeypatch):
    monkeypatch.setattr(speediance_accessories.time, "sleep", lambda _: None)
    chunks = []

    class Session:
        def get(self, path, params):
            chunks.append(len(params))
            return [{"id": exercise_id} for _, exercise_id in params]

    assert len(speediance_accessories.read_exercises(Session(), list(range(120)))) == 120
    assert chunks == [50, 50, 20]


@pytest.mark.parametrize(("failure", "message"), [
    (urllib.error.HTTPError(f"https://x/{USER_ID}", 503, USER_ID, None, None), "HTTP 503"),
    (urllib.error.URLError(USER_ID), "unreachable"),
])
def test_a_failed_exercise_read_ends_with_a_fixed_error(run_check, capsys, failure, message):
    code, _ = run_check({**REPLIES, "app/actionLibraryGroup/list": failure})

    output = capsys.readouterr()
    assert code == 1
    assert output.err == f"error: speediance_accessories: {message}\n"
    assert USER_ID not in output.out


def test_a_refused_sign_in_reads_nothing(run_check, monkeypatch, capsys):
    def refused(creds):
        raise SpeedianceCliError("speediance-cli library failed (exit 78)", exit_code=78)

    monkeypatch.setattr(speediance_accessories, "get_library", refused)
    code, api = run_check(REPLIES)

    assert (code, api.requests) == (1, [])
    assert "exit 78" in capsys.readouterr().err
