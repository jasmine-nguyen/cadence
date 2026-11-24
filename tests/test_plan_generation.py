"""The new-plan preview (`backend/plan_generation.py`): ask Claude for a multi-week plan and report.

Seam: `generate_plan(creds, goal, client=...)`. Only the Claude client (network) is faked.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import plan_generation, secrets
from backend.workout_planner import NEW_PLAN_JSON_SCHEMA
from tests.support.fake_claude_client import FakeClient
from tests.support.frozen_clock import frozen_datetime
from tests.support.plan_goals import sample_goal
from tests.support.plan_replies import plan_with_strength, plan_with_workout, sample_plan

CREDS = {"CLAUDE_API_KEY": "sk-test-not-real"}

GOAL = sample_goal()

@pytest.mark.parametrize(
    "client_kwargs, ok, status",
    [
        ({"text": json.dumps(sample_plan())}, True, "ok"),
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
    # One request (two when a bad reply is retried), shaped by the new-plan schema, carrying the goal.
    assert len(client.calls) == (2 if status == "malformed" else 1)
    request = client.calls[0]
    assert request["output_config"]["format"]["schema"] == NEW_PLAN_JSON_SCHEMA
    assert "<plan_request>" in request["messages"][0]["content"]
    if ok:
        assert result["plan"] == sample_plan()
        assert result["usage"] == {"input_tokens": 4200, "output_tokens": 1900}
    else:
        assert "plan" not in result


BROKEN_PLAN = json.dumps(plan_with_workout(0, date="2026-11-22"))  # a workout before the start date


@pytest.mark.parametrize(
    "texts, ok, status",
    [
        (["{not json", json.dumps(sample_plan())], True, "ok"),
        ([BROKEN_PLAN, BROKEN_PLAN], False, "invalid"),
        ([json.dumps({"weeks_total": 10})] * 2, False, "malformed"),
    ],
    ids=["bad_json_then_good", "rule_broken_twice", "shape_broken_twice"],
)
def test_generate_plan_retries_a_bad_reply_once_with_its_problems_then_fails_without_a_plan(texts, ok, status):
    client = FakeClient(texts=texts)

    result = plan_generation.generate_plan(CREDS, GOAL, client=client)

    assert (result["ok"], result["status"]) == (ok, status), result
    assert len(client.calls) == 2
    first, retry = client.calls
    # The retry is the first request plus the bad reply and a message listing what failed.
    assert retry["messages"][0] == first["messages"][0]
    assert retry["messages"][1] == {"role": "assistant", "content": texts[0]}
    feedback = retry["messages"][2]
    assert feedback["role"] == "user"
    assert result["usage"] == {"input_tokens": 8400, "output_tokens": 3800}
    if ok:
        assert result["plan"] == sample_plan()
        assert "reply is not a JSON object" in feedback["content"]
    else:
        assert "plan" not in result
        assert result["problems"] and all(problem in feedback["content"] for problem in result["problems"])
        assert all(problem in plan_generation.format_plan(result) for problem in result["problems"])


def test_generate_plan_retries_an_empty_reply_with_a_placeholder_and_adds_up_missing_usage():
    client = FakeClient(texts=[None, json.dumps(sample_plan())])  # the first reply has no text block
    create = client.beta.messages.create

    def create_without_first_usage(**kwargs):
        response = create(**kwargs)
        if len(client.calls) == 1:
            response.usage = None
        return response

    client.beta.messages.create = create_without_first_usage

    result = plan_generation.generate_plan(CREDS, GOAL, client=client)

    assert (result["ok"], len(client.calls)) == (True, 2)
    assert client.calls[1]["messages"][1] == {"role": "assistant", "content": "(empty reply)"}
    assert result["usage"] == {"input_tokens": 4200, "output_tokens": 1900}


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


# [A1] A reply that is valid JSON but not a plan object is malformed, not a plan (after its one retry).
@pytest.mark.parametrize("reply", ["[]", "null", '"a plan"', "42"])
def test_generate_plan_treats_a_non_object_reply_as_malformed(reply):
    result = plan_generation.generate_plan(CREDS, GOAL, client=FakeClient(text=reply))

    assert (result["ok"], result["status"]) == (False, "malformed")
    assert "plan" not in result
    assert result["usage"] == {"input_tokens": 8400, "output_tokens": 3800}


# [A2] No Claude key and no client: reported, not raised, and timed.
def test_generate_plan_without_a_claude_key_is_an_api_error_not_a_crash():
    result = plan_generation.generate_plan({}, GOAL)

    assert (result["ok"], result["status"], result["error_type"]) == (False, "api_error", "KeyError")
    assert isinstance(result["duration_ms"], int)


# [A3] The example goal always starts on the coming Monday (never today) and lasts exactly ten weeks.
@pytest.mark.parametrize("today", [date(2026, 11, 23) + timedelta(days=offset) for offset in range(7)],
                         ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_example_goal_is_ten_weeks_from_the_coming_monday(today):
    goal = plan_generation.example_goal(today)

    start, target = date.fromisoformat(goal["start_date"]), date.fromisoformat(goal["target_date"])
    assert start.weekday() == 0 and 1 <= (start - today).days <= 7
    assert target.weekday() == 6 and (target - start).days == 69
    assert (goal["goal_type"], goal["weeks_total"], goal["run_days"], goal["strength_days"]) == ("5k", 10, 4, 0)


# [A4] The printout groups workouts under their week, flags deloads, and says nothing was saved.
def test_format_plan_lists_each_week_with_its_workouts_and_says_nothing_was_saved():
    plan = plan_with_strength("2026-11-24", "Upper body/core")
    strength = next(w for w in plan["workouts"] if w["session_type"] == "strength")
    strength.update(hr_target="", why_today="Keeps your core strong between runs.")

    out = plan_generation.format_plan({"ok": True, "status": "ok", "plan": plan, "usage": {}, "duration_ms": 5})
    lines = out.splitlines()

    week1 = next(i for i, line in enumerate(lines) if line.startswith("Week 1"))
    week4 = next(i for i, line in enumerate(lines) if line.startswith("Week 4"))
    assert "deload" not in lines[week1] and "deload" in lines[week4] and "44 run min" in lines[week4]
    assert lines[week1 + 1].startswith("  Mon 11-23") and "below 140 bpm" in lines[week1 + 1]
    assert lines[week1 + 3].startswith("  Tue 11-24") and " - " in lines[week1 + 3]
    assert "why: Keeps your core strong" in lines[week1 + 4]
    assert f"Why: {plan['rationale']}" in out
    assert "Nothing was saved" in out


def test_format_plan_marks_benchmark_workouts():
    plan = plan_with_workout(2, session_type="benchmark", title="5-min benchmark")

    out = plan_generation.format_plan({"ok": True, "status": "ok", "plan": plan, "usage": {}, "duration_ms": 5})
    workout_lines = [line for line in out.splitlines() if line.startswith("  ") and "why:" not in line]

    benchmark, = [line for line in workout_lines if "5-min benchmark" in line]
    others = [line for line in workout_lines if line is not benchmark]
    assert "★" in benchmark
    assert others and not any("★" in line for line in others)


# [A5] main takes CLAUDE_API_KEY from the environment when .env leaves it empty, and exits 0 only with a plan.
@pytest.mark.parametrize("result, code", [
    ({"ok": True, "status": "ok", "plan": sample_plan(), "usage": {}, "duration_ms": 1}, 0),
    ({"ok": False, "status": "refusal", "error_type": "refusal", "usage": {}, "duration_ms": 1}, 1),
], ids=["plan", "no_plan"])
def test_main_uses_the_environment_key_and_exits_by_result(env_claude_key, monkeypatch, capsys, result, code):
    seen = []
    monkeypatch.setattr(plan_generation, "generate_plan", lambda creds, goal: seen.append((creds, goal)) or result)

    assert plan_generation.main() == code

    (creds, goal), = seen
    assert creds["CLAUDE_API_KEY"] == "sk-from-env"
    out = capsys.readouterr().out
    assert f"({goal['weeks_total']} weeks)" in out
    assert ("Week 1" in out) is (code == 0)


# [A6] main counts "next Monday" from Melbourne's date, not UTC's.
def test_main_starts_the_example_from_melbournes_date(tmp_path, monkeypatch):
    # 14:30 UTC on Sunday 22 Nov is already Monday 23 Nov in Melbourne → start the following Monday.
    monkeypatch.chdir(tmp_path)
    secrets.clear_cache()
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 22, 14, 30, tzinfo=timezone.utc)))
    seen = []
    monkeypatch.setattr(plan_generation, "generate_plan",
                        lambda creds, goal: seen.append(goal) or {"ok": False, "status": "x"})

    plan_generation.main()

    assert seen[0]["start_date"] == "2026-11-30"


# The preview takes an optional split for a goal other than 4 run days and no strength; a split with no rest day
# stops before any paid call.
# [A3] Words instead of numbers stop too.
@pytest.mark.parametrize("argv, split", [([], (4, 0)), (["3", "1"], (3, 1)), (["6", "1"], None), (["3"], None),
                                         (["three", "1"], None)],
                         ids=["default", "three_and_one", "no_rest_day", "one_number", "not_a_number"])
def test_main_takes_an_optional_weekly_split(env_claude_key, monkeypatch, capsys, argv, split):
    seen = []
    monkeypatch.setattr(plan_generation, "generate_plan",
                        lambda creds, goal: seen.append(goal) or {"ok": False, "status": "x"})

    if split is None:
        with pytest.raises(SystemExit) as exit_info:
            plan_generation.main(argv)
        assert exit_info.value.code == 1 and seen == []
        assert capsys.readouterr().err.startswith("error: ")
    else:
        plan_generation.main(argv)
        assert [(goal["run_days"], goal["strength_days"]) for goal in seen] == [split]
