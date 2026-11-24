"""The new-plan preview (`backend/plan_generation.py`): ask Claude for a multi-week plan and report.

Seam: `generate_plan(creds, goal, client=...)`. Only the Claude client (network) is faked.
"""

import json
from datetime import date, datetime, timezone

import pytest

from backend import calendar_sync, db, plan_generation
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


# Jas's settings (`backend/config.yaml`, as yaml.safe_load reads it). Wednesday 25 Nov 2026 → start Monday 30 Nov.
SETTINGS = {
    "goal": "5k", "target_date": None, "run_days": 4, "strength_days": 0, "running_background": "getting-back",
    "runs_per_week_now": 2, "injuries": [], "age": 47, "health_conditions": ["asthma"],
}
TODAY = date(2026, 11, 25)
HEALTH = {"age": 47, "health_conditions": ["asthma"]}


# Boundaries: the start is always the next Monday (a Monday moves a full week on), the target may be the start day
# itself or exactly 26 weeks on, age 10 and 100 are allowed, and yes/no or fractional numbers are refused. Rows with a
# (start_date, weeks_total) pair check only those two fields.
@pytest.mark.parametrize("today, changes, expected", [
    (TODAY, {}, sample_goal(start_date="2026-11-30", target_date="2027-02-07", **HEALTH)),  # 5K: 10 weeks
    (TODAY, {"goal": "habit"}, sample_goal(goal_type="habit", start_date="2026-11-30", target_date="2027-01-24",
                                           weeks_total=8, **HEALTH)),
    (TODAY, {"goal": "10k"}, sample_goal(goal_type="10k", start_date="2026-11-30", target_date="2027-02-21",
                                         weeks_total=12, **HEALTH)),
    (TODAY, {"target_date": date(2027, 2, 28), "injuries": ["left knee"], "age": None, "health_conditions": []},
     sample_goal(start_date="2026-11-30", target_date="2027-02-28", weeks_total=13, injuries=["left knee"],
                 age=None, health_conditions=[])),
    (date(2026, 11, 29), {}, ("2026-11-30", 10)),  # Sunday: tomorrow
    (date(2026, 11, 30), {}, ("2026-12-07", 10)),  # Monday: next week's Monday, not today
    (TODAY, {"target_date": date(2026, 11, 30)}, ("2026-11-30", 1)),
    (TODAY, {"target_date": "2027-05-30"}, ("2026-11-30", 26)),  # a quoted date, exactly 26 weeks
    (TODAY, {"age": 10}, ("2026-11-30", 10)),
    (TODAY, {"age": 100}, ("2026-11-30", 10)),
    (TODAY, {"runs_per_week_now": 0}, ("2026-11-30", 10)),
    (TODAY, {"strength_days": 2}, "ADR-007"),
    (TODAY, {"target_date": date(2026, 11, 29)}, "target_date"),  # before the start Monday
    (TODAY, {"target_date": "2027-05-31"}, "target_date"),  # one day into week 27: over the 26-week limit
    (TODAY, {"target_date": "next spring"}, "target_date"),
    (TODAY, {"target_date": 2027}, "target_date"),
    (TODAY, {"running_background": "elite"}, "running_background"),
    (TODAY, {"runs_per_week_now": 9}, "runs_per_week_now"),
    (TODAY, {"runs_per_week_now": True}, "runs_per_week_now"),  # YAML "yes" is not 1
    (TODAY, {"runs_per_week_now": 2.5}, "runs_per_week_now"),
    (TODAY, {"runs_per_week_now": None}, "runs_per_week_now"),
    (TODAY, {"age": 140}, "age"),
    (TODAY, {"age": 9}, "age"),
    (TODAY, {"age": 47.5}, "age"),
    (TODAY, {"health_conditions": "asthma"}, "health_conditions"),
    (TODAY, {"health_conditions": ["asthma", 3]}, "health_conditions"),
    (TODAY, {"injuries": "left knee"}, "injuries"),
    (TODAY, {"run_days": 7}, "run days"),  # no rest day
    (TODAY, {"run_days": None}, "run days"),
    (TODAY, {"goal": "5K"}, "goal"),
    (TODAY, {"goal": None}, "goal"),
], ids=["5k_default", "habit_default", "10k_default", "target_date_given", "sunday", "monday", "target_is_start",
        "target_26_weeks", "age_10", "age_100", "runs_now_0", "strength_waits", "target_before_start",
        "target_27th_week", "target_not_a_date", "target_a_number", "bad_background", "bad_runs_now", "runs_now_yes",
        "runs_now_fraction", "runs_now_blank", "bad_age", "age_9", "age_fraction", "conditions_not_a_list",
        "condition_not_text", "injuries_not_a_list", "no_rest_day", "run_days_blank", "goal_capitalised",
        "goal_blank"])
def test_goal_from_inputs_builds_the_planner_goal_from_settings_or_refuses_without_health_values(today, changes,
                                                                                                 expected):
    inputs = {**SETTINGS, **changes}

    if isinstance(expected, dict):
        assert plan_generation.goal_from_inputs(inputs, today) == expected
        return
    if isinstance(expected, tuple):
        goal = plan_generation.goal_from_inputs(inputs, today)
        assert (goal["start_date"], goal["weeks_total"]) == expected
        return
    with pytest.raises(plan_generation.PlanInputsError) as refused:
        plan_generation.goal_from_inputs(inputs, today)
    message = str(refused.value)
    assert expected in message
    for health_value in ("asthma", "140", "47"):
        assert health_value not in message


# [A4] The printout groups workouts under their week and flags deloads.
def test_format_plan_lists_each_week_with_its_workouts():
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


def test_format_plan_marks_benchmark_workouts():
    plan = plan_with_workout(2, session_type="benchmark", title="5-min benchmark")

    out = plan_generation.format_plan({"ok": True, "status": "ok", "plan": plan, "usage": {}, "duration_ms": 5})
    workout_lines = [line for line in out.splitlines() if line.startswith("  ") and "why:" not in line]

    benchmark, = [line for line in workout_lines if "5-min benchmark" in line]
    others = [line for line in workout_lines if line is not benchmark]
    assert "★" in benchmark
    assert others and not any("★" in line for line in others)


SETTINGS_YAML = """\
goal: 5k
target_date:
run_days: 4
strength_days: 0
running_background: getting-back
runs_per_week_now: 2
injuries: []
age: 47
health_conditions: [asthma]
"""


def _must_not_run(*args, **kwargs):
    raise AssertionError("a dry run must not touch the database or COROS")


# A dry run reads the settings file, asks the planner with the goal from it (age and health included, next Monday
# counted from Melbourne's date, the Claude key taken from the environment when .env leaves it empty), prints the
# plan and writes nothing. It exits 0 only with a plan.
@pytest.mark.parametrize("result, code", [
    ({"ok": True, "status": "ok", "plan": sample_plan(), "usage": {}, "duration_ms": 1}, 0),
    ({"ok": False, "status": "refusal", "error_type": "refusal", "usage": {}, "duration_ms": 1}, 1),
], ids=["plan", "no_plan"])
def test_main_dry_run_asks_with_the_settings_goal_and_writes_nothing(env_claude_key, tmp_path, monkeypatch, capsys,
                                                                    result, code):
    config = tmp_path / "config.yaml"
    config.write_text(SETTINGS_YAML)
    # 14:30 UTC on Tuesday 24 Nov is already Wednesday 25 Nov in Melbourne.
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc)))
    for module, name in ((plan_generation, "connect"), (plan_generation, "sync_calendar"),
                         (db, "connect"), (calendar_sync, "sync_calendar")):
        monkeypatch.setattr(module, name, _must_not_run, raising=False)
    seen = []
    monkeypatch.setattr(plan_generation, "generate_plan", lambda creds, goal: seen.append((creds, goal)) or result)

    assert plan_generation.main(["--dry-run", "--config", str(config)]) == code

    (creds, goal), = seen
    assert creds["CLAUDE_API_KEY"] == "sk-from-env"
    assert goal == sample_goal(start_date="2026-11-30", target_date="2027-02-07", age=47, health_conditions=["asthma"])
    out = capsys.readouterr().out
    assert "(10 weeks)" in out
    assert "asthma" not in out
    assert ("Week 1" in out) is (code == 0)
    if code == 0:
        assert "Dry run: nothing was saved." in out


# A missing or broken settings file is a fixed error before any paid call; it never quotes the file.
@pytest.mark.parametrize("text, message", [
    (None, "no settings file at"),
    ("age: 47\nhealth_conditions: [asthma\n", "isn't valid YAML"),
    # [A8] Empty, a list or plain text: not one setting per line.
    ("", "one setting per line"),
    ("- goal: 5k\n", "one setting per line"),
    ("asthma\n", "one setting per line"),
], ids=["missing", "broken_yaml", "empty", "a_list", "plain_text"])
def test_main_refuses_a_missing_or_broken_settings_file_without_asking(tmp_path, monkeypatch, capsys, text, message):
    config = tmp_path / "config.yaml"
    if text is not None:
        config.write_text(text)
    monkeypatch.setattr(plan_generation, "generate_plan", _must_not_run)

    with pytest.raises(SystemExit) as exited:
        plan_generation.main(["--dry-run", "--config", str(config)])

    assert exited.value.code == 1
    err = capsys.readouterr().err
    assert message in err and "asthma" not in err


# [A7] Without --dry-run (saving isn't built yet) the command refuses before reading secrets or asking Claude.
def test_main_without_dry_run_refuses_before_any_paid_call(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text(SETTINGS_YAML)
    monkeypatch.setattr(plan_generation, "generate_plan", _must_not_run)
    monkeypatch.setattr(plan_generation, "get_secrets", _must_not_run)

    with pytest.raises(SystemExit) as exited:
        plan_generation.main(["--config", str(config)])

    assert exited.value.code == 1
    assert "--dry-run" in capsys.readouterr().err


# [A5] The committed template, copied as-is (age blank), makes a valid 10-week 5K goal: Jas's first run works.
def test_the_settings_template_builds_a_goal_as_copied():
    template = plan_generation.CONFIG_PATH.with_name("config.example.yaml")

    goal = plan_generation.goal_from_inputs(plan_generation.load_plan_inputs(template), TODAY)

    assert goal == sample_goal(start_date="2026-11-30", target_date="2027-02-07", age=None, health_conditions=[])
