"""Speediance's own API, used with the session speediance-cli left in its token cache (`backend/speediance_api.py`).

Seam: `read_machine_sessions(creds, days, run, timeout)`. Only the system boundaries are faked: Speediance's own API
(the opener), speediance-cli (a stand-in for subprocess.run) and the token cache's folder.
"""

import urllib.error

import pytest

from backend import speediance_api
from backend.speediance_api import read_machine_sessions
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, install_fake_tool, signed_out_tool

LIST_PATH = "app/v4/customTrainingTemplate/appPage"
SESSIONS = [{"training_id": 7001, "title": "Cadence · 2026-12-04 · Legs", "date": "2026-12-03",
             "duration_secs": 1920, "volume": 196, "calories": 210, "kind": "program"}]


def _signed_out_http():
    return urllib.error.HTTPError("https://api2.speediance.com", 401, "Unauthorized", {}, None)


# Speediance ended the saved sign-in (90 `offline`, 91 expired, HTTP 401): the tool's empty list hid her sessions, so
# the cache is dropped and the tool runs once more, signing in. A sign-in that still works, or a probe that can't
# tell (Speediance unreachable), keeps the empty list with no extra sign-in.
@pytest.mark.parametrize("probe, signs_in_again", [
    ({"code": 90, "data": None}, True),
    ({"code": 91, "data": None}, True),
    (_signed_out_http(), True),
    ({"code": 0, "data": []}, False),
    (urllib.error.URLError("no connection"), False),
], ids=["code 90", "code 91", "HTTP 401", "sign-in still works", "unreachable"])
def test_an_empty_session_list_from_an_ended_sign_in_signs_in_again_once_and_returns_her_sessions(
    monkeypatch, tmp_path, probe, signs_in_again
):
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, "session-token-1", "4242-secret-user-id")
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", FakeSpeedianceApi({LIST_PATH: probe}))
    tool = signed_out_tool(SPEEDIANCE_CREDS, SESSIONS)  # lists nothing until signed in again

    sessions = read_machine_sessions(SPEEDIANCE_CREDS, 2, run=tool, timeout=45)

    if signs_in_again:
        assert sessions == SESSIONS
        assert tool.cache_at_each_run == [True, False]
    else:
        assert sessions == []
        assert tool.cache_at_each_run == [True]
