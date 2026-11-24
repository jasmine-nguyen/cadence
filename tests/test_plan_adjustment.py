"""The nightly adjustment preview (`backend/plan_adjustment.py`): ask Claude whether tonight's plan needs
changing, and print the decision. Read-only: nothing is saved or written to COROS.

Seam: `adjust_plan(creds, situation, client=...)` and `format_adjustment(result)`. Only the Claude client
(network) is faked.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import plan_adjustment
from backend.workout_planner import ADJUSTMENT_JSON_SCHEMA
from tests.support.fake_claude_client import FakeClient
from tests.support.frozen_clock import frozen_datetime
from tests.support.plan_replies import sample_adjustment, sample_situation

CREDS = {"CLAUDE_API_KEY": "sk-test-not-real"}

SITUATION = sample_situation()

MOVED = sample_adjustment()

NO_CHANGE = dict(sample_adjustment(no_change=True), summary="All on track.")


@pytest.mark.parametrize(
    "client_kwargs, ok, status, adjustment",
    [
        ({"text": json.dumps(MOVED)}, True, "ok", MOVED),
        ({"text": json.dumps(NO_CHANGE)}, True, "ok", NO_CHANGE),
        ({"stop_reason": "refusal", "content": []}, False, "refusal", None),
        ({"text": "{", "stop_reason": "max_tokens"}, False, "max_tokens", None),
        ({"text": "{not json"}, False, "malformed", None),
        ({"text": "[]"}, False, "malformed", None),
        ({"text": json.dumps(dict(MOVED, no_change=True))}, False, "invalid", None),
        ({"error": RuntimeError("boom")}, False, "api_error", None),
    ],
    ids=["moved", "no_change", "refusal", "max_tokens", "bad_json", "non_object", "rule_broken", "api_error"],
)
def test_adjust_plan_returns_the_decision_or_a_failure_status_and_prints_it_without_raising(
        client_kwargs, ok, status, adjustment):
    client = FakeClient(**client_kwargs)

    result = plan_adjustment.adjust_plan(CREDS, SITUATION, client=client)

    assert (result["ok"], result["status"]) == (ok, status), result
    assert isinstance(result["duration_ms"], int)
    # One request (two when a bad reply is retried), shaped by the adjustment schema, carrying tonight's data.
    assert len(client.calls) == (2 if status in ("malformed", "invalid") else 1)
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
        assert all(problem in out for problem in result.get("problems", []))


# [A6] A retry that ends on a stop (refusal, max_tokens) reports that stop, not the first reply's problems,
# with both calls' usage and no adjustment.
@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_adjust_plan_reports_a_stop_on_its_retry_and_returns_no_adjustment(stop):
    client = FakeClient(texts=[json.dumps(dict(MOVED, no_change=True)), "{"], stop_reasons=["end_turn", stop])

    result = plan_adjustment.adjust_plan(CREDS, SITUATION, client=client)

    assert (result["ok"], result["status"], len(client.calls)) == (False, stop, 2), result
    assert "adjustment" not in result
    assert result["usage"] == {"input_tokens": 8400, "output_tokens": 3800}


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
        # [A2] The coming week is tomorrow + 6 days, each item carries its week, and it keeps a rest day.
        first = date.fromisoformat(night["today"])
        days = [date.fromisoformat(item["date"]) for item in night["upcoming"]]
        assert all(first < day <= first + timedelta(days=7) for day in days), name
        assert all("week" in item for item in night["upcoming"]), name
        assert len(set(days)) < 7, name
        assert night["daily"][-1]["date"] == night["today"], name
    # [A2] The cycle and recovery nights hold a hard session for the rule to ease.
    for name in ("period_soon", "low_recovery"):
        assert {"intervals", "fartlek"} & {item["session_type"] for item in nights[name]["upcoming"]}, name
    assert nights["period_soon"]["is_sunday"] and nights["sunday_review"]["is_sunday"]
    assert any(outcome["status"] == "missed" for outcome in nights["missed_run"]["today_outcomes"])
    assert any(outcome["status"] == "missed" for outcome in nights["low_recovery"]["today_outcomes"])
    low = nights["low_recovery"]["daily"]
    assert all(day["sleep_hrv"] < day["hrv_baseline"] for day in low) and low[-1]["load_ratio"] > 1.3


@pytest.fixture
def fake_claude(env_claude_key, monkeypatch):
    """main with CLAUDE_API_KEY from the environment, and adjust_plan recorded instead of sent."""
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


EASY_30 = {
    "date": "2026-11-27", "week": 1, "session_type": "easy_run", "title": "Easy run 30 min", "duration_min": 30,
    "hr_target": "below 140 bpm",
    "blocks": [{"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]}],
    "why_today": "Your period is due soon, so this stays easy.",
}


# [A1] An add or modify prints the new workout (minutes, HR target, title) and a "-" when there's no from date.
def test_format_adjustment_prints_the_new_workout_for_an_add_or_modify():
    adjustment = {"no_change": False, "summary": "Eased the week.", "changes": [
        {"action": "modify", "kind": "period", "workout_id": "w-2", "from_date": "2026-11-27", "date": "2026-11-27",
         "workout": EASY_30, "reason": EASY_30["why_today"]},
        {"action": "add", "kind": "reschedule", "workout_id": "", "from_date": "", "date": "2026-11-28",
         "workout": dict(EASY_30, date="2026-11-28"), "reason": "A short easy run keeps the week ticking."},
    ]}

    out = plan_adjustment.format_adjustment({"ok": True, "adjustment": adjustment, "usage": {}, "duration_ms": 1})

    assert "modify period 2026-11-27 → 2026-11-27  w-2" in out
    assert "add reschedule - → 2026-11-28" in out
    assert "Fri 11-27" in out and "Sat 11-28" in out
    assert out.count("below 140 bpm") == 2 and out.count("Easy run 30 min") == 2
    assert "No change" not in out and "Summary: Eased the week." in out


# [A3] One night by name: one call, for that night, dated from Melbourne's today (not UTC's).
def test_main_with_one_name_asks_once_for_that_night_dated_in_melbourne(fake_claude, monkeypatch):
    calls, replies = fake_claude
    replies.append({"ok": True, "status": "ok", "adjustment": NO_CHANGE, "usage": {}, "duration_ms": 1})
    # 14:30 UTC on Saturday 28 Nov is already Sunday 29 Nov in Melbourne.
    monkeypatch.setattr(plan_adjustment, "datetime", frozen_datetime(datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc)))

    assert plan_adjustment.main(["missed_run"]) == 0

    (_, situation), = calls
    assert situation == plan_adjustment.example_situations(date(2026, 11, 29))["missed_run"]
    assert (situation["today"], situation["is_sunday"]) == ("2026-11-29", True)
