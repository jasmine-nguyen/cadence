"""The nightly adjustment preview (`backend/plan_adjustment.py`): ask Claude whether tonight's plan needs
changing, and print the decision. Read-only: nothing is saved or written to COROS.

Seam: `adjust_plan(creds, situation, client=...)` and `format_adjustment(result)`. Only the Claude client
(network) is faked.
"""

import json
from datetime import date, timedelta

import pytest

from backend import plan_adjustment, secrets
from backend.workout_planner import ADJUSTMENT_JSON_SCHEMA
from tests.support.fake_claude_client import FakeClient

CREDS = {"CLAUDE_API_KEY": "sk-test-not-real"}

SITUATION = {
    "today": "2026-11-24", "is_sunday": False,
    "today_outcomes": [{"workout_id": "w-1", "date": "2026-11-24", "status": "missed", "title": "Easy run"}],
    "upcoming": [{"workout_id": "w-2", "date": "2026-11-26", "week": 1, "session_type": "easy",
                  "title": "Easy run", "duration_min": 30}],
    "daily": [], "life_events": [],
}

MOVED = {
    "no_change": False,
    "changes": [{
        "action": "move", "kind": "missed", "workout_id": "w-1", "from_date": "2026-11-24", "date": "2026-11-25",
        "workout": None, "reason": "Shifted from yesterday — no stress, the week still works.",
    }],
    "summary": "Moved the missed easy run to tomorrow.",
}

NO_CHANGE = {"no_change": True, "changes": [], "summary": "All on track."}


@pytest.mark.parametrize(
    "client_kwargs, ok, status, adjustment",
    [
        ({"text": json.dumps(MOVED)}, True, "ok", MOVED),
        ({"text": json.dumps(NO_CHANGE)}, True, "ok", NO_CHANGE),
        ({"stop_reason": "refusal", "content": []}, False, "refusal", None),
        ({"text": "{", "stop_reason": "max_tokens"}, False, "max_tokens", None),
        ({"text": "{not json"}, False, "malformed", None),
        ({"text": "[]"}, False, "malformed", None),
        ({"error": RuntimeError("boom")}, False, "api_error", None),
    ],
    ids=["moved", "no_change", "refusal", "max_tokens", "bad_json", "non_object", "api_error"],
)
def test_adjust_plan_returns_the_decision_or_a_failure_status_and_prints_it_without_raising(
        client_kwargs, ok, status, adjustment):
    client = FakeClient(**client_kwargs)

    result = plan_adjustment.adjust_plan(CREDS, SITUATION, client=client)

    assert (result["ok"], result["status"]) == (ok, status), result
    assert isinstance(result["duration_ms"], int)
    # One request, shaped by the adjustment schema, carrying tonight's data.
    assert len(client.calls) == 1
    request = client.calls[0]
    assert request["output_config"]["format"]["schema"] == ADJUSTMENT_JSON_SCHEMA
    assert "<nightly_data>" in request["messages"][0]["content"]

    out = plan_adjustment.format_adjustment(result)
    if ok:
        assert result["adjustment"] == adjustment
        assert result["usage"] == {"input_tokens": 4200, "output_tokens": 1900}
        assert "Nothing was saved" in out
        if adjustment["no_change"]:
            assert "No change" in out and "All on track." in out
        else:
            change = adjustment["changes"][0]
            assert "move" in out and "missed" in out and change["from_date"] in out and change["date"] in out
            assert f"why: {change['reason']}" in out
    else:
        assert "adjustment" not in result
        assert status in out


def test_adjust_plan_without_a_claude_key_is_an_api_error_not_a_crash():
    result = plan_adjustment.adjust_plan({}, SITUATION)

    assert (result["ok"], result["status"], result["error_type"]) == (False, "api_error", "KeyError")
    assert isinstance(result["duration_ms"], int)


@pytest.mark.parametrize("today", [date(2026, 11, 23) + timedelta(days=offset) for offset in range(7)],
                         ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_example_situations_cover_each_rule_and_only_the_period_night_carries_cycle_data(today):
    nights = plan_adjustment.example_situations(today)

    assert set(nights) == {"normal", "missed_run", "period_soon", "low_recovery", "sunday_review"}
    assert [name for name, night in nights.items() if "cycle" in night] == ["period_soon"]
    for name, night in nights.items():
        sunday = date.fromisoformat(night["today"]).weekday() == 6
        missed = any(outcome["status"] == "missed" for outcome in night["today_outcomes"])
        assert night["is_sunday"] is sunday, name
        # Every rule's night is one the nightly check sends to the planner: a Sunday or a miss.
        if name != "normal":
            assert sunday or missed, name
        assert all(night["today"] < item["date"] for item in night["upcoming"]), name
        assert all(outcome["workout_id"] for outcome in night["today_outcomes"]), name
    assert nights["period_soon"]["is_sunday"] and nights["sunday_review"]["is_sunday"]
    assert any(outcome["status"] == "missed" for outcome in nights["missed_run"]["today_outcomes"])
    assert any(outcome["status"] == "missed" for outcome in nights["low_recovery"]["today_outcomes"])
    low = nights["low_recovery"]["daily"]
    assert all(day["sleep_hrv"] < day["hrv_baseline"] for day in low) and low[-1]["load_ratio"] > 1.3


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """main with an empty .env, CLAUDE_API_KEY from the environment, and adjust_plan recorded instead of sent."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CLAUDE_API_KEY=\n")
    monkeypatch.setenv("CLAUDE_API_KEY", "sk-from-env")
    secrets.clear_cache()
    calls, replies = [], []
    monkeypatch.setattr(plan_adjustment, "adjust_plan",
                        lambda creds, situation: calls.append((creds, situation)) or replies.pop(0))
    return calls, replies


@pytest.mark.parametrize("argv", [[], ["nope"]], ids=["no_argument", "unknown"])
def test_main_without_a_scenario_lists_them_and_calls_nothing(fake_claude, capsys, argv):
    calls, _ = fake_claude

    assert plan_adjustment.main(argv) == 2

    assert calls == []
    out = capsys.readouterr().out
    assert "missed_run" in out and "all" in out


@pytest.mark.parametrize("second_ok, code", [(True, 0), (False, 1)], ids=["all_ok", "one_failed"])
def test_main_all_asks_once_per_example_and_exits_by_result(fake_claude, capsys, second_ok, code):
    calls, replies = fake_claude
    ok = {"ok": True, "status": "ok", "adjustment": NO_CHANGE, "usage": {}, "duration_ms": 1}
    failed = {"ok": False, "status": "refusal", "error_type": "refusal", "usage": {}, "duration_ms": 1}
    replies += [ok, ok if second_ok else failed, ok, ok, ok]

    assert plan_adjustment.main(["all"]) == code

    assert len(calls) == 5
    assert {creds["CLAUDE_API_KEY"] for creds, _ in calls} == {"sk-from-env"}
    assert capsys.readouterr().out.count("Nothing was saved") == (5 if second_ok else 4)
