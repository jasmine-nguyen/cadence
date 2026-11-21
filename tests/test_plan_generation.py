"""The new-plan preview (`backend/plan_generation.py`): ask Claude for a multi-week plan and report.

Seam: `generate_plan(creds, goal, client=...)`. Only the Claude client (network) is faked.
"""

import json
from datetime import date

import pytest

from backend import plan_generation
from backend.workout_planner import NEW_PLAN_JSON_SCHEMA
from tests.support.fake_claude_client import FakeClient

CREDS = {"CLAUDE_API_KEY": "sk-test-not-real"}

GOAL = {
    "goal_type": "5k", "start_date": "2026-11-23", "target_date": "2027-01-31", "weeks_total": 10,
    "run_days": 4, "strength_days": 0, "ability": "getting-back", "runs_per_week_now": 2, "injuries": [],
}

WALK_5 = {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]}

PLAN = {
    "weeks_total": 10,
    "weeks": [{"week": 1, "phase": "walk_run", "deload": False, "weekly_run_min": 40, "focus": "Ease in"}],
    "workouts": [
        {
            "date": "2026-11-23", "week": 1, "session_type": "walk_run", "title": "Walk/run", "duration_min": 30,
            "hr_target": "below 140 bpm",
            "blocks": [WALK_5, {"repeat": 5, "steps": [{"kind": "run", "effort": "easy", "duration_s": 60},
                                                       {"kind": "walk", "effort": "easy", "duration_s": 120}]},
                       WALK_5],
            "why_today": "Short run pieces rebuild the habit without loading your legs too soon.",
        }
    ],
    "rationale": "Ten weeks from two runs a week: start with walk/run and rise slowly.",
}


@pytest.mark.parametrize(
    "client_kwargs, ok, status",
    [
        ({"text": json.dumps(PLAN)}, True, "ok"),
        ({"stop_reason": "refusal", "content": []}, False, "refusal"),
        ({"text": "{", "stop_reason": "max_tokens"}, False, "max_tokens"),
        ({"text": "{not json"}, False, "malformed"),
        ({"error": RuntimeError("boom")}, False, "api_error"),
    ],
    ids=["ok", "refusal", "max_tokens", "bad_json", "api_error"],
)
def test_generate_plan_returns_the_plan_or_a_failure_status_without_raising(client_kwargs, ok, status):
    client = FakeClient(**client_kwargs)

    result = plan_generation.generate_plan(CREDS, GOAL, client=client)

    assert result["ok"] is ok, result
    assert result["status"] == status
    # One request, shaped by the new-plan schema, carrying the goal.
    assert len(client.calls) == 1
    request = client.calls[0]
    assert request["output_config"]["format"]["schema"] == NEW_PLAN_JSON_SCHEMA
    assert "<plan_request>" in request["messages"][0]["content"]
    if ok:
        assert result["plan"] == PLAN
        assert result["usage"] == {"input_tokens": 4200, "output_tokens": 1900}
    else:
        assert "plan" not in result


@pytest.mark.parametrize(
    "start, target, weeks",
    [
        (date(2026, 11, 23), date(2027, 1, 31), 10),  # Monday to the Sunday ten weeks on
        (date(2026, 11, 23), date(2026, 11, 29), 1),
        (date(2026, 11, 23), date(2026, 11, 30), 2),  # one day into week 2 counts as a week
        (date(2026, 11, 23), date(2027, 1, 27), 10),  # part-way through week 10
    ],
    ids=["ten_exact", "one_exact", "one_day_over", "partial_last_week"],
)
def test_weeks_between_counts_both_ends_and_rounds_a_part_week_up(start, target, weeks):
    assert plan_generation.weeks_between(start, target) == weeks
