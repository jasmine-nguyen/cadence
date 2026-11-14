"""The COROS client (`backend/coros_client.py`): one place for COROS reads and writes.

The seam is the public functions (`schedule_run`, `remove_scheduled_workout`).
Only the system boundary is faked: coros-mcp, as an in-memory calendar put in
`sys.modules` by the shared fake in `tests/support/`.
"""

import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.support.fake_coros_api import FakeCorosCalendar

CREDS = {"COROS_EMAIL": "jas.coros@example.com", "COROS_PASSWORD": "c0r0s-Sup3rS3cret!", "COROS_REGION": "us"}
STEPS = [{"name": "Easy run", "duration_minutes": 30, "intensity_low": 100, "intensity_high": 135}]
DAYS_AHEAD = 21
SERVER_TEXT = "internal error for jas.coros@example.com"


def _day():
    return datetime.now(ZoneInfo("Australia/Melbourne")).date() + timedelta(days=DAYS_AHEAD)


def test_on_lambda_coros_mcp_keeps_its_tokens_in_the_writable_folder(monkeypatch):
    monkeypatch.setenv("HOME", "/home/not-writable-on-lambda")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "cadence-nightly")
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import schedule_run

    schedule_run(CREDS, _day(), "Easy run", STEPS)

    assert coros.env_at_login["HOME"] == "/tmp"


def test_a_run_that_lands_twice_on_the_calendar_is_reported_not_hidden(monkeypatch):
    coros = FakeCorosCalendar(copies=2)
    coros.install(monkeypatch)

    from backend.coros_client import CorosWriteError, schedule_run

    with pytest.raises(CorosWriteError, match="duplicate entries"):
        schedule_run(CREDS, _day(), "Easy run", STEPS)


def test_a_removal_coros_does_not_confirm_raises_without_server_text(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run", 1800)
    coros.install(monkeypatch)

    async def refuse(*args, **kwargs):
        return {"message": SERVER_TEXT}

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "remove_scheduled_workout", refuse)

    from backend.coros_client import CorosWriteError, remove_scheduled_workout

    with pytest.raises(CorosWriteError) as raised:
        remove_scheduled_workout(CREDS, _day(), "Easy run")

    assert SERVER_TEXT not in str(raised.value)
    assert CREDS["COROS_PASSWORD"] not in str(raised.value)


def test_run_is_added_once_however_often_it_is_scheduled_and_removal_leaves_other_workouts(monkeypatch):
    monkeypatch.delenv("PYTHON_KEYRING_BACKEND", raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Easy run", 1800)  # same name, but not one of Cadence's
    coros.add_existing(DAYS_AHEAD, "Runna Long Run", 5400)
    coros.install(monkeypatch)
    day = datetime.now(ZoneInfo("Australia/Melbourne")).date() + timedelta(days=DAYS_AHEAD)

    from backend.coros_client import remove_scheduled_workout, schedule_run

    first = schedule_run(CREDS, day, "Easy run", STEPS)
    again = schedule_run(CREDS, day, "Easy run", STEPS)

    # One write, as a heart-rate run under Cadence's own name; the rerun finds it.
    assert len(coros.add_calls) == 1
    assert coros.add_calls[0]["name"] == "Cadence · Easy run"
    assert coros.add_calls[0]["sport_type"] == 100
    assert coros.add_calls[0]["intensity_type"] == 2
    assert sorted(coros.names()) == ["Cadence · Easy run", "Easy run", "Runna Long Run"]
    for entry in (first, again):
        assert type(entry) is dict
        assert entry["name"] == "Cadence · Easy run"
        assert entry["date"] == day.isoformat()

    # Web login only (the mobile one logs Jas's phone out), keyring off before login.
    assert coros.login_calls and all(call["skip_mobile"] is True for call in coros.login_calls)
    assert coros.login_calls[0]["email"] == CREDS["COROS_EMAIL"]
    assert coros.env_at_login["PYTHON_KEYRING_BACKEND"] == "keyring.backends.null.Keyring"
    assert coros.strength_calls == []

    removed = remove_scheduled_workout(CREDS, day, "Easy run")

    assert removed == 1
    assert sorted(coros.names()) == ["Easy run", "Runna Long Run"]
    assert remove_scheduled_workout(CREDS, day, "Easy run") == 0
    assert sorted(coros.names()) == ["Easy run", "Runna Long Run"]
