"""Spike: the one-off `corosmcp` mode (COROS official MCP server from AWS).

Fake HTTP only. Checks the OAuth + MCP sequence, that tool output stays in the
reply, and that no token, password or tool text ever reaches the log line.
"""

import json

from tests.support.fake_coros_official_mcp import ISSUER
from tests.support.fake_coros_official_mcp import FakeHttp as _FakeHttp
from tests.test_cad83_spike import SECRETS
from tests.test_cad83_spike import spike  # noqa: F401  (pytest fixture)

STATUS_FIELDS = {"ok", "stage", "error_type", "duration_ms"}


def test_corosmcp_reads_tools_and_reports_token_renewal_without_tokens(spike):  # noqa: F811
    http = _FakeHttp()
    result = spike._coros_mcp(SECRETS, http=http)

    assert result["ok"] is True, result
    assert result["issuer"] == ISSUER
    assert set(result["tools"]) == {"queryMenstruationCycles", "querySleepOverview", "querySleepHrv"}
    assert result["tools"]["querySleepHrv"]["text"] == "data for querySleepHrv"
    assert result["refresh"]["refresh_token_rotated"] is True
    assert result["refresh"]["refresh_expires_in"] == 2592000
    assert result["refresh"]["works_after_refresh"] is True
    for token in ("AT-1", "AT-2", "RT-1", "RT-2", "abc"):
        assert token not in json.dumps(result)

    login_form = next(c[2] for c in http.calls if c[1].startswith("https://accounts.coros.com/login"))
    assert login_form["userName"] == SECRETS["COROS_EMAIL"]
    # Read-only: only the read tools are ever called.
    called = [c[3]["params"]["name"] for c in http.calls if c[3] and c[3].get("method") == "tools/call"]
    assert set(called) == {"queryMenstruationCycles", "querySleepOverview", "querySleepHrv"}


def test_corosmcp_failure_reports_stage_and_status_only(spike):  # noqa: F811
    result = spike._coros_mcp(SECRETS, http=_FakeHttp(fail_at="/oauth2/token"))
    assert result["ok"] is False and result["stage"] == "login"
    assert result["detail"] == "token: HTTP 401"
    assert "Long Run" not in json.dumps(result)


def test_corosmcp_mode_logs_status_only(spike, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(spike, "_coros_mcp", lambda creds: {
        "ok": True, "stage": "done", "duration_ms": 5, "tools": {"queryMenstruationCycles": {"text": "Luteal phase"}},
    })
    result = spike.handler({"mode": "corosmcp"}, None)
    logged = capsys.readouterr().out.strip().splitlines()[-1]
    assert result["coros"]["tools"]
    assert set(json.loads(logged)["coros"]) <= STATUS_FIELDS
    assert "Luteal" not in logged


def test_corosmcp_is_never_scheduled(spike):  # noqa: F811
    from pathlib import Path

    tf = (Path(spike.__file__).parent / "main.tf").read_text()
    assert "corosmcp" not in tf
