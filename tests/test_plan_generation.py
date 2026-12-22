"""Plan generation (`backend/plan_generation.py`): settings → Claude's multi-week plan → saved → COROS week.

Seams: `generate_plan`, `goal_from_inputs`, `save_plan` and the command `main(argv)`. Only the system boundaries are
faked: the Claude client (or `generate_plan` itself in `main`), COROS (`sync_calendar`) and Turso (`backend_db`).
"""

import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend import calendar_sync, db, plan_generation
from backend.exercise_catalog import refresh_exercise_catalog
from backend.planned_workouts import parse_steps
from backend.workout_planner import NEW_PLAN_JSON_SCHEMA
from backend.workout_planners import claude
from tests.support.account_logins import KEY_SECRETS, STORED_COROS, store_login
from tests.support.commands import command_exit_code
from tests.support.core_rows import JAS_HEART_RATE, new_id, plan_row, set_heart_rate, strength_workout_row, user_row
from tests.support.core_rows import strength_push_rows, workout_row
from tests.support.fake_claude_client import FakeClient, RunsDuringCall, sent_strength_request
from tests.support.fake_coros_api import unreadable_secret
from tests.support.frozen_clock import frozen_datetime
from tests.support.database import local_connection
from tests.support.plan_goals import ONBOARDING_BODY, sample_goal
from tests.support.plan_replies import (
    HABIT_RUN_MINUTES, TEN_PERCENT_IN_WEEK_2, plan_with_strength, plan_with_workout, sample_plan,
)
from tests.support.strength_replies import LIBRARY, OWNED, sample_strength_reply, sample_upper_core_reply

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


def _midday(day: date) -> datetime:
    """Noon in Melbourne on `day`: well clear of the nightly check's 22:00."""
    return datetime(day.year, day.month, day.day, 12, tzinfo=plan_generation.MELBOURNE)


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
    (TODAY, {"strength_days": 2}, ("2026-11-30", 10)),  # strength days within the one-rest-day rule
    (TODAY, {"strength_session_minutes": 20}, sample_goal(start_date="2026-11-30", target_date="2027-02-07",
                                                          strength_session_minutes=20, **HEALTH)),
    (TODAY, {"strength_session_minutes": 45}, sample_goal(start_date="2026-11-30", target_date="2027-02-07",
                                                          strength_session_minutes=45, **HEALTH)),
    (TODAY, {"strength_session_minutes": None}, sample_goal(start_date="2026-11-30", target_date="2027-02-07",
                                                            **HEALTH)),  # blank: 30
    (TODAY, {"strength_session_minutes": 25}, "strength_session_minutes"),
    (TODAY, {"strength_session_minutes": "30"}, "strength_session_minutes"),
    (TODAY, {"strength_session_minutes": 30.0}, "strength_session_minutes"),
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
    (TODAY, {"progression": "habit", "max_run_min": 20}, sample_goal(
        start_date="2026-11-30", target_date="2027-02-07", progression="habit", max_run_min=20, **HEALTH)),
    (TODAY, {"progression": "goal_date", "max_run_min": 180}, ("2026-11-30", 10)),
    (TODAY, {"progression": "fast"}, "progression"),
    (TODAY, {"max_run_min": 19}, "max_run_min"),
    (TODAY, {"max_run_min": 181}, "max_run_min"),
    (TODAY, {"max_run_min": 30.5}, "max_run_min"),
    (TODAY, {"max_run_min": "45"}, "max_run_min"),
], ids=["5k_default", "habit_default", "10k_default", "target_date_given", "sunday", "monday", "target_is_start",
        "target_26_weeks", "age_10", "age_100", "runs_now_0", "strength_days", "session_20_min", "session_45_min",
        "session_blank_is_30", "session_25_min", "session_minutes_text", "session_minutes_fraction",
        "target_before_start",
        "target_27th_week", "target_not_a_date", "target_a_number", "bad_background", "bad_runs_now", "runs_now_yes",
        "runs_now_fraction", "runs_now_blank", "bad_age", "age_9", "age_fraction", "conditions_not_a_list",
        "condition_not_text", "injuries_not_a_list", "no_rest_day", "run_days_blank", "goal_capitalised",
        "goal_blank", "habit_capped_at_20", "goal_date_capped_at_180", "bad_progression", "cap_19", "cap_181",
        "cap_fraction", "cap_text"])
def test_goal_from_inputs_builds_the_planner_goal_from_settings_or_refuses_without_health_values(today, changes,
                                                                                                 expected):
    inputs = {**SETTINGS, **changes}

    if isinstance(expected, dict):
        assert plan_generation.goal_from_inputs(inputs, today, _midday(today)) == expected
        return
    if isinstance(expected, tuple):
        goal = plan_generation.goal_from_inputs(inputs, today, _midday(today))
        assert (goal["start_date"], goal["weeks_total"]) == expected
        return
    with pytest.raises(plan_generation.PlanInputsError) as refused:
        plan_generation.goal_from_inputs(inputs, today, _midday(today))
    message = str(refused.value)
    assert expected in message
    for health_value in ("asthma", "140", "47"):
        assert health_value not in message


# A build that may finish after the 22:00 nightly check (from 21:00 Melbourne) can't start tomorrow: that night
# already sent tomorrow's GM2 workout, before the build wrote it. Times are Melbourne (AEDT, UTC+11).
@pytest.mark.parametrize("now, start", [
    (datetime(2026, 11, 29, 9, 59, tzinfo=timezone.utc), "2026-11-30"),  # Sun 20:59: tomorrow
    (datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc), "2026-12-07"),  # Sun 21:00: the Monday after next
    (datetime(2026, 11, 29, 11, 30, tzinfo=timezone.utc), "2026-12-07"),  # Sun 22:30
    (datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc), "2026-11-30"),  # Wed: next Monday
], ids=["sunday_20_59", "sunday_21_00", "sunday_22_30", "wednesday"])
def test_a_plan_built_from_21_00_on_sunday_starts_the_monday_after_next(now, start):
    today = now.astimezone(plan_generation.MELBOURNE).date()

    goal = plan_generation.goal_from_inputs(SETTINGS, today, now)

    assert (goal["start_date"], goal["weeks_total"]) == (start, 10)
    assert goal["target_date"] == (date.fromisoformat(start) + timedelta(weeks=10, days=-1)).isoformat()


# She may pick the day her plan starts (Wed 25 Nov at noon: the earliest day is Thu 26 Nov, the latest 27 days on,
# Wed 23 Dec). Weeks stay Monday to Sunday: `start_date` is week 1's Monday, `first_day` the day she starts, and a
# short week 1 gets fewer runs and strength days (4 runs + 2 strength over 6 or 5 days: 3 + 1; over 4 days: 2 + 1). A day
# that's become too early moves to the earliest day; no day keeps the first-Monday rule.
@pytest.mark.parametrize("changes, expected", [
    ({"start_date": "2026-12-01"}, ("2026-11-30", "2026-12-01", {"run_days": 3, "strength_days": 1}, 10)),
    ({"start_date": date(2026, 12, 1)}, ("2026-11-30", "2026-12-01", {"run_days": 3, "strength_days": 1}, 10)),
    ({"start_date": "2026-11-20"}, ("2026-11-23", "2026-11-26", {"run_days": 2, "strength_days": 1}, 10)),
    ({"start_date": "2026-12-23"}, ("2026-12-21", "2026-12-23", {"run_days": 3, "strength_days": 1}, 10)),
    ({}, ("2026-11-30", "2026-11-30", {"run_days": 4, "strength_days": 2}, 10)),
    ({"start_date": None}, ("2026-11-30", "2026-11-30", {"run_days": 4, "strength_days": 2}, 10)),
    ({"start_date": "2026-12-01", "target_date": "2026-12-06"},
     ("2026-11-30", "2026-12-01", {"run_days": 3, "strength_days": 1}, 1)),  # the goal date may end short week 1
    ({"start_date": "2026-12-24"}, "start_date"),  # one day past the 4 weeks of choices
    ({"start_date": "next tuesday"}, "start_date"),
    ({"start_date": "2026-12-02", "target_date": "2026-12-01"}, "target_date"),  # before her first day
], ids=["tuesday_chosen", "tuesday_as_a_date", "too_early_moves_to_the_earliest_day", "latest_day",
        "not_chosen", "blank", "goal_date_in_week_1", "past_the_latest_day", "not_a_date",
        "goal_date_before_the_first_day"])
def test_a_new_plan_starts_on_the_day_she_chose_with_a_short_first_week(changes, expected):
    inputs = {**SETTINGS, "strength_days": 2, **changes}
    # The app's onboarding answers carry a day as `goal.startDate`.
    body = {**ONBOARDING_BODY, "goal": {**ONBOARDING_BODY["goal"], "startDate": "2026-12-01"}}
    from_app = plan_generation.goal_from_onboarding(body, TODAY, _midday(TODAY))
    assert (from_app["start_date"], from_app["first_day"]) == ("2026-11-30", "2026-12-01")

    if isinstance(expected, tuple):
        goal = plan_generation.goal_from_inputs(inputs, TODAY, _midday(TODAY))
        assert (goal["start_date"], goal["first_day"], goal["first_week_split"], goal["weeks_total"]) == expected
        assert goal["target_date"] >= goal["first_day"]
        return
    with pytest.raises(plan_generation.PlanInputsError) as refused:
        plan_generation.goal_from_inputs(inputs, TODAY, _midday(TODAY))
    assert expected in str(refused.value)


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
    assert "Week 4 build" in lines[week4]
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


# A broken secret shows one fixed line, not the generic `database failed (SecretsError)`.
def test_main_unreadable_secret_exits_1_with_a_fixed_message(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text(SETTINGS_YAML)

    monkeypatch.setattr(plan_generation, "get_secrets", unreadable_secret)
    monkeypatch.setattr(plan_generation, "generate_plan", _must_not_run)

    with pytest.raises(SystemExit) as exited:
        plan_generation.main(["--dry-run", "--config", str(config)])

    assert exited.value.code == 1
    assert capsys.readouterr().err.splitlines()[-1] == "error: could not read secret"


# [A5] The committed template, copied as-is (age blank), makes a valid 10-week 5K goal: Jas's first run works.
def test_the_settings_template_builds_a_goal_as_copied():
    template = plan_generation.CONFIG_PATH.with_name("config.example.yaml")

    goal = plan_generation.goal_from_inputs(plan_generation.load_plan_inputs(template), TODAY, _midday(TODAY))

    assert goal == sample_goal(start_date="2026-11-30", target_date="2027-02-07", age=None, health_conditions=[])


def _seed_user(database):
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    return user_id


def _saved_workouts(database, user_id):
    return database.execute(
        "SELECT plan_id, scheduled_date, type, title, steps_json, planned_duration_s, session_type, why_today, status,"
        " adjustment_id FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))


PLAN_RESULT = {"ok": True, "status": "ok", "plan": sample_plan(), "usage": {}, "duration_ms": 1}


def _wire_main(database, tmp_path, monkeypatch, result, sync_error=None):
    """Point `main` at `database`, a fake planner returning `result` and a fake sync. Returns (config, asked, synced)."""
    config = tmp_path / "config.yaml"
    config.write_text(SETTINGS_YAML)
    # 14:30 UTC on Tuesday 17 Nov is Wednesday 18 Nov in Melbourne: the plan starts Monday 23 Nov, like sample_plan.
    monkeypatch.setattr(plan_generation, "datetime",
                        frozen_datetime(datetime(2026, 11, 17, 14, 30, tzinfo=timezone.utc)))
    monkeypatch.setattr(plan_generation, "connect", lambda secrets: database)
    asked, synced = [], []
    monkeypatch.setattr(plan_generation, "generate_plan", lambda creds, goal: asked.append(goal) or result)

    def fake_sync(database, creds, user_id, today, *args, **kwargs):
        synced.append((user_id, today, len(_saved_workouts(database, user_id))))
        if sync_error:
            raise sync_error

    monkeypatch.setattr(plan_generation, "sync_calendar", fake_sync)
    return config, asked, synced


# A checked plan is saved in one go: one active plan with its split and rationale, and one planned row per run with
# heart-rate watch steps the calendar sync can read (from Jas's values: the bands she always had). Strength days are
# saved apart, never as runs.
def test_save_plan_saves_an_active_plan_and_its_runs_as_watch_steps_and_strength_days_apart(backend_db):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    set_heart_rate(database, user_id)
    plan = plan_with_strength("2026-11-24", "Upper body/core")

    plan_id, saved, strength_saved = plan_generation.save_plan(
        database, user_id, sample_goal(), plan, datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))

    assert (saved, strength_saved) == (40, 1), backend_name
    [row] = database.execute(
        "SELECT id, goal_type, target_date, days_per_week, strength_days_per_week, status, start_date, weeks_total,"
        " rationale FROM plans WHERE user_id = ?", (user_id,))
    assert row == {"id": plan_id, "goal_type": "5k", "target_date": "2027-01-31", "days_per_week": 4,
                   "strength_days_per_week": 0, "status": "active", "start_date": "2026-11-23", "weeks_total": 10,
                   "rationale": sample_plan()["rationale"]}

    workouts = _saved_workouts(database, user_id)
    assert len(workouts) == 40
    assert "2026-11-24" not in {w["scheduled_date"] for w in workouts}  # the strength day
    assert all((w["plan_id"], w["status"], w["adjustment_id"]) == (plan_id, "planned", None) for w in workouts)
    by_day = {w["scheduled_date"]: w for w in workouts}

    easy_walk = {"name": "Easy walk", "duration_minutes": 5, "intensity_low": 90, "intensity_high": 120}
    first = by_day["2026-11-23"]  # week 1, Monday: walk 5, easy run 10, walk 5
    assert (first["type"], first["title"], first["session_type"]) == ("run", "Easy run", "easy_run")
    assert first["why_today"] == "Builds the habit gently."
    assert first["planned_duration_s"] == 1200
    assert json.loads(first["steps_json"]) == [
        easy_walk, {"name": "Easy run", "duration_minutes": 10, "intensity_low": 100, "intensity_high": 135},
        easy_walk]
    assert parse_steps(first["steps_json"])[1] == 20

    long_run = by_day["2026-11-29"]  # week 1, Sunday
    assert (long_run["type"], long_run["session_type"]) == ("long", "long_easy_run")

    intervals = by_day["2027-01-13"]  # week 8, Wednesday: walk 5, 4 × (hard 4.75 min, walk 2), walk 5
    assert (intervals["type"], intervals["session_type"]) == ("run", "intervals")
    assert json.loads(intervals["steps_json"])[1] == {"repeat": 4, "steps": [
        {"name": "Hard run", "duration_minutes": 4.75, "intensity_low": 148, "intensity_high": 162},
        {"name": "Easy walk", "duration_minutes": 2, "intensity_low": 90, "intensity_high": 120}]}
    assert intervals["planned_duration_s"] == 2220
    assert parse_steps(intervals["steps_json"])[1] == 37


# Each person's watch steps follow her own values: none saved means time-only steps, other values their own bands.
@pytest.mark.parametrize("heart_rate, easy_run_target", [
    (None, {}),
    ({"lthr_bpm": 165, "max_hr_bpm": 185}, {"intensity_low": 108, "intensity_high": 145}),
])
def test_save_plan_builds_each_persons_watch_steps_from_her_own_heart_rate_values(backend_db, heart_rate,
                                                                                  easy_run_target):
    database = backend_db[0]
    user_id = _seed_user(database)
    if heart_rate:
        set_heart_rate(database, user_id, heart_rate)

    plan_generation.save_plan(database, user_id, sample_goal(), sample_plan(),
                              datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))

    first = {w["scheduled_date"]: w for w in _saved_workouts(database, user_id)}["2026-11-23"]
    assert json.loads(first["steps_json"])[1] == {"name": "Easy run", "duration_minutes": 10, **easy_run_target}


# Every week of the plan is saved with it, name and details as the coach sent them, so the Plan screen can show
# "Ease back in" rather than "Week 1".
def test_save_plan_saves_each_week_with_its_name_phase_deload_and_focus(backend_db):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)

    plan_id, _, _ = plan_generation.save_plan(
        database, user_id, sample_goal(), sample_plan(), datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))

    weeks = database.execute(
        "SELECT plan_id, week, title, phase, deload, focus FROM plan_weeks ORDER BY week")
    phases = ["walk_run", "walk_run", "build", "build", "build", "build", "build", "intervals", "intervals", "goal"]
    assert weeks == [
        {"plan_id": plan_id, "week": week, "title": f"Week {week} build", "phase": phase,
         "deload": 1 if week == 4 else 0, "focus": "Steady build"}
        for week, phase in enumerate(phases, start=1)
    ], backend_name


# Without --dry-run the command saves the checked plan, then puts the coming week on COROS through the calendar
# sync (once, after the save). Run again, it stops at the existing plan before asking Claude: a refusal costs nothing.
def test_main_saves_the_plan_then_syncs_the_week_and_a_second_run_refuses_before_asking(
        backend_db, env_claude_key, tmp_path, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    config, asked, synced = _wire_main(database, tmp_path, monkeypatch, PLAN_RESULT)

    assert plan_generation.main(["--config", str(config)]) == 0, backend_name

    assert len(asked) == 1
    assert synced == [(user_id, date(2026, 11, 18), 40)]  # the runs were saved before the sync
    [plan] = database.execute("SELECT status, start_date FROM plans WHERE user_id = ?", (user_id,))
    assert plan == {"status": "active", "start_date": "2026-11-23"}
    out = capsys.readouterr().out
    assert "40 runs" in out
    assert "asthma" not in out

    with pytest.raises(SystemExit) as exited:
        plan_generation.main(["--config", str(config)])

    assert exited.value.code == 1
    assert "a plan already exists" in capsys.readouterr().err
    assert len(asked) == 1 and len(synced) == 1
    assert len(database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,))) == 1


# Nothing is saved or synced when the plan can't be saved cleanly: a paused plan or an old plan finished by hand
# that still has a planned run on the start date (both refused before the paid call), or a reply that failed the checks.
# [A1] [A2]
@pytest.mark.parametrize("seed, result, asks, message, old_runs", [
    ("old_plan_run_on_start", PLAN_RESULT, 0, "an old plan still has planned runs; nothing was asked or saved", 1),
    ("paused_plan", PLAN_RESULT, 0, "a plan already exists (active or paused)", 0),
    (None, {"ok": False, "status": "invalid", "error_type": "invalid", "usage": {}, "duration_ms": 1}, 1, "", 0),
], ids=["old_plan_run_on_start", "paused_plan", "failed_reply"])
def test_main_saves_and_syncs_nothing_when_an_old_plan_has_runs_or_the_reply_fails(
        backend_db, env_claude_key, tmp_path, monkeypatch, capsys, seed, result, asks, message, old_runs):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    old_plan = new_id()
    if seed == "old_plan_run_on_start":
        database.batch([plan_row(old_plan, user_id, status="finished"),
                        workout_row(user_id, old_plan, day="2026-11-23")])  # the new plan's first day
    elif seed == "paused_plan":
        database.batch([plan_row(old_plan, user_id, status="paused")])
    config, asked, synced = _wire_main(database, tmp_path, monkeypatch, result)

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == 1, backend_name

    assert len(asked) == asks and synced == []
    assert message in capsys.readouterr().err
    assert database.execute("SELECT id FROM plans WHERE user_id = ? AND status = 'active'", (user_id,)) == []
    assert len(_saved_workouts(database, user_id)) == old_runs


# [A3] An old plan's leftover run before the new start date doesn't clash, so it doesn't block a new plan.
def test_main_saves_a_new_plan_when_an_old_plans_planned_run_is_before_the_start(
        backend_db, env_claude_key, tmp_path, monkeypatch):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    old_plan = new_id()
    database.batch([plan_row(old_plan, user_id, status="finished"),
                    workout_row(user_id, old_plan, day="2026-11-22"),  # the Sunday before the start
                    workout_row(user_id, None, day="2026-11-21", status="done")])  # a run she did, two days before
    set_heart_rate(database, user_id)
    config, asked, synced = _wire_main(database, tmp_path, monkeypatch, PLAN_RESULT)

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == 0, backend_name

    assert len(asked) == 1 and len(synced) == 1
    # Her run days just before the start go to the planner (the leftover planned run was never on the watch).
    assert asked[0]["held_before_start"] == [{"date": "2026-11-21", "session_type": "run"}]
    assert asked[0]["heart_rate"] == JAS_HEART_RATE  # her own values, for the coach's targets
    assert len(database.execute("SELECT id FROM plans WHERE user_id = ? AND status = 'active'", (user_id,))) == 1


# B1: an active plan past its target date with nothing left planned is marked finished, so her next goal builds; one
# with a run still planned from today (18 Nov) on still blocks it, before the paid call.
@pytest.mark.parametrize("old_run_day, exit_code, old_status", [
    ("2026-11-15", 0, "finished"),
    ("2026-11-19", 1, "active"),
], ids=["last_run_past", "run_still_planned"])
def test_main_finishes_an_old_active_plan_that_is_over_and_builds_the_next_one(
        backend_db, env_claude_key, tmp_path, monkeypatch, old_run_day, exit_code, old_status):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    old_plan = new_id()
    database.batch([plan_row(old_plan, user_id, target_date="2026-11-15"),
                    workout_row(user_id, old_plan, day=old_run_day)])
    config, asked, _ = _wire_main(database, tmp_path, monkeypatch, PLAN_RESULT)

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == exit_code, backend_name

    assert len(asked) == 1 - exit_code
    assert database.execute("SELECT status FROM plans WHERE id = ?", (old_plan,)) == [{"status": old_status}]


# [A4] --user-id picks whose plan is saved and synced when there's more than one user; without it, nothing is asked.
def test_main_saves_for_the_user_id_given_and_refuses_to_guess_between_users(
        backend_db, env_claude_key, tmp_path, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    _seed_user(database)
    other = new_id()
    database.batch([user_row(other)])
    config, asked, synced = _wire_main(database, tmp_path, monkeypatch, PLAN_RESULT)

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == 1, backend_name
    assert asked == [] and "expected exactly one user" in capsys.readouterr().err

    assert command_exit_code(plan_generation.main, ["--config", str(config), "--user-id", other]) == 0
    assert [user for user, _, _ in synced] == [other]
    assert database.execute("SELECT user_id FROM plans") == [{"user_id": other}]


# [A5] Each planner session type is saved with the workouts.type the app and nightly check read.
@pytest.mark.parametrize("session_type, run_type", [
    ("walk_run", "walk"), ("strides", "run"),  # long_easy_run and easy_run: the save_plan test above
])
def test_save_plan_maps_each_session_type_to_a_workout_type(backend_db, session_type, run_type):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)

    plan_generation.save_plan(database, user_id, sample_goal(), plan_with_workout(0, session_type=session_type),
                              datetime(2026, 11, 18, tzinfo=timezone.utc))

    first = _saved_workouts(database, user_id)[0]
    assert (first["scheduled_date"], first["type"], first["session_type"]) == ("2026-11-23", run_type, session_type)


# [A6] One transaction: when any row can't be saved (here two runs on one day), no plan and no runs are left behind.
def test_save_plan_saves_nothing_when_one_row_fails(backend_db):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)

    with pytest.raises(Exception):
        plan_generation.save_plan(database, user_id, sample_goal(), plan_with_workout(1, date="2026-11-23"),
                                  datetime(2026, 11, 18, tzinfo=timezone.utc))

    assert database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,)) == [], backend_name
    assert _saved_workouts(database, user_id) == []
    assert database.execute("SELECT week FROM plan_weeks") == []


# A COROS sync that fails leaves the saved plan in place (the nightly check adds the week) and exits 1 with a fixed
# message that never quotes the error.
def test_main_keeps_the_saved_plan_when_the_coros_sync_fails(backend_db, env_claude_key, tmp_path, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    config, _, synced = _wire_main(database, tmp_path, monkeypatch, PLAN_RESULT,
                                   sync_error=RuntimeError("secret-token"))

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == 1, backend_name

    assert len(synced) == 1
    assert len(_saved_workouts(database, user_id)) == 40
    err = capsys.readouterr().err
    assert "error: COROS sync failed (RuntimeError)" in err and "secret-token" not in err


# A step's timing line: "<label>: <step> <whole seconds> s<detail>".
_TIMING_LINE = re.compile(r": (?P<step>[^:]+?) (?P<seconds>\d+) s(?P<detail>\W.*)?$")


def _timing_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if _TIMING_LINE.search(line)]


# The app's background build steps through analysing → paces (Claude) → scheduling (save) → done, and only then
# syncs COROS, so the app leaves Generating as soon as the plan is saved. A COROS failure keeps the build done and the
# plan active (the nightly check adds the week), and the strength step still runs after it. A failed reply ends failed
# with nothing saved or synced. A build no longer running (e.g. already marked failed) asks nothing. Each step logs a
# timing line in whole seconds, the plan call says why it retried (a category, never a problem's own text), and a
# saved build ends with its total. The output never holds her goal's health values.
@pytest.mark.parametrize("reply, sync_error, already_failed, status, asks, retried", [
    (json.dumps(sample_plan()), None, False, "done", 1, None),
    (json.dumps(sample_plan()), RuntimeError("secret-token"), False, "done", 1, None),
    ("{not json", None, False, "failed", 2, "malformed"),
    (json.dumps(sample_plan()), None, True, "failed", 0, None),
], ids=["synced", "coros_fails", "reply_fails", "no_longer_running"])
def test_run_generation_steps_through_the_build_and_records_how_it_ended(
        backend_db, monkeypatch, capsys, reply, sync_error, already_failed, status, asks, retried):
    from backend import plan_generation_runs  # imported here so the rest of the file runs without it

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    store_login(database, user_id, "coros", STORED_COROS)
    goal = sample_goal(injuries=["left knee"], age=34, health_conditions=["asthma"])
    run_id = plan_generation_runs.start_run(database, user_id, goal, datetime.now(timezone.utc))
    if already_failed:
        plan_generation_runs.finish_run(database, run_id, "failed", datetime.now(timezone.utc))

    def current_run():
        return database.execute(
            "SELECT step, status, plan_id FROM plan_generation_runs WHERE id = ?", (run_id,))[0]

    seen_at_call, seen_at_sync = [], []
    client = RunsDuringCall(lambda: seen_at_call.append(current_run()["step"]), reply)
    synced = []

    def fake_sync(database, creds, sync_user, today, *args, **kwargs):
        run = current_run()
        seen_at_sync.append((run["status"], run["plan_id"] is not None))
        synced.append((sync_user, today, len(_saved_workouts(database, user_id)), creds.get("COROS_EMAIL")))
        if sync_error:
            raise sync_error

    monkeypatch.setattr(plan_generation, "sync_calendar", fake_sync)
    strength_ran = []
    _before_strength(monkeypatch, lambda: strength_ran.append(True))
    secret = dict(CREDS, COROS_EMAIL="old.shared@example.com", **KEY_SECRETS)  # the old shared login: never used

    plan_generation.run_generation(database, secret, run_id, date(2026, 11, 18), client=client)

    assert len(client.calls) == asks, backend_name
    [run] = database.execute(
        "SELECT status, plan_id FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert run["status"] == status
    plans = database.execute("SELECT id, status, start_date FROM plans WHERE user_id = ?", (user_id,))
    output = capsys.readouterr()
    lines = [line.replace(run_id, "<run>") for line in _timing_lines(output.out + output.err)]
    if status == "done":
        assert seen_at_call == ["paces"]
        assert seen_at_sync == [("done", True)]  # the app leaves Generating before the watch has the plan
        # saved before the sync; the watch signs in with her stored login
        assert synced == [(user_id, date(2026, 11, 18), 40, STORED_COROS["email"])]
        assert plans == [{"id": run["plan_id"], "status": "active", "start_date": "2026-11-23"}]
        assert strength_ran == [True]  # a failed sync still goes on to the strength step
        steps = [_TIMING_LINE.search(line)["step"].lower() for line in lines]
        for step in ("plan", "save", "sync", "total"):
            assert any(step in name for name in steps), (step, lines)
        assert "total" in steps[-1]
    else:
        assert synced == [] and plans == [] and _saved_workouts(database, user_id) == []
    if retried:  # the retry's reason is a category, on the plan call's line
        assert any(retried in line for line in lines), lines
    for line in lines:
        assert "min" not in (_TIMING_LINE.search(line)["detail"] or "")  # rule labels only, never a problem's minutes
        assert not re.search(r"\d{4}-\d{2}-\d{2}", line)  # nor its dates
    for private in ("knee", "asthma", "secret-token"):
        assert private not in output.out + output.err


@pytest.mark.parametrize("sync_error, watch_synced", [(None, 1), (RuntimeError("coros down"), 0)],
                         ids=["synced", "coros_fails"])
def test_me_and_today_say_the_watch_sync_is_pending_from_done_until_the_builds_sync_ends_or_16_minutes_pass(
        backend_db, monkeypatch, sync_error, watch_synced):
    from backend import app_api, plan_generation_runs
    from backend.app_api import handle_request
    from tests.support.login_claims import login_claims

    database = backend_db[0]
    db.apply_migrations(database)
    built_at = datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc)  # 11:00 Melbourne; the plan starts Monday 23rd
    email, user_id = "jas@example.test", new_id()
    invited = frozenset({email})

    def replies(minutes_after_build):
        monkeypatch.setattr(app_api, "datetime", frozen_datetime(built_at + timedelta(minutes=minutes_after_build)))
        me = handle_request(database, "GET", "/me", login_claims(user_id, email), None, invited)
        today = handle_request(database, "GET", "/today", login_claims(user_id, email), None, invited)
        assert (me.status, today.status) == (200, 200)
        assert today.body["state"] != "empty"
        return me.body["watchSyncPending"], today.body["watchSyncPending"]

    assert handle_request(database, "GET", "/me", login_claims(user_id, email), None, invited).status == 200
    store_login(database, user_id, "coros", STORED_COROS)
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(built_at))
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), built_at)
    during_sync = []

    def fake_sync(*args, **kwargs):
        try:  # the build swallows a sync's error: keep what the replies said, or why they couldn't be read
            during_sync.append({"just after done": replies(1), "16+ minutes after the build": replies(17)})
        except Exception as error:
            during_sync.append(repr(error))
        if sync_error:
            raise sync_error

    monkeypatch.setattr(plan_generation, "sync_calendar", fake_sync)
    plan_generation.run_generation(database, dict(CREDS, **KEY_SECRETS), run_id, date(2026, 11, 18),
                                   client=FakeClient(text=json.dumps(sample_plan())))

    # While the build's sync runs, Today and Settings can say "Your runs are on their way to your COROS watch…"; a build past the
    # worker's limit can't still be syncing, so the flag ends there.
    assert during_sync == [{"just after done": (True, True), "16+ minutes after the build": (False, False)}]
    # Once the sync ends, either way, the flag clears (a failure falls back to the app's usual warnings).
    assert replies(2) == (False, False)
    [run] = database.execute("SELECT status, watch_synced FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert (run["status"], run["watch_synced"]) == ("done", watch_synced)


def test_run_generation_asks_nothing_for_a_build_started_more_than_16_minutes_ago(backend_db):
    # Lambda can deliver the start late; a build past the stale limit already shows failed in the app.
    from backend import plan_generation_runs

    database = backend_db[0]
    user_id = _seed_user(database)
    started = datetime.now(timezone.utc) - plan_generation_runs.STALE_AFTER - timedelta(minutes=1)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), started)
    client = FakeClient(text=json.dumps(sample_plan()))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert client.calls == []
    assert database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,)) == []


def test_run_generation_delivered_twice_asks_the_coach_once(backend_db, monkeypatch, capsys):
    # AWS can deliver the worker's event twice, even while the first is still asking the coach.
    from backend import plan_generation_runs

    database = backend_db[0]
    user_id = _seed_user(database)
    store_login(database, user_id, "coros", STORED_COROS)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)

    secret = dict(CREDS, **KEY_SECRETS)

    def deliver_again():
        plan_generation.run_generation(database, secret, run_id, date(2026, 11, 18), client=client)

    client = RunsDuringCall(deliver_again, json.dumps(sample_plan()))
    plan_generation.run_generation(database, secret, run_id, date(2026, 11, 18), client=client)
    deliver_again()  # and once more after it finished

    assert len(client.calls) == 1
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))[0]["status"] == "done"
    assert len(database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,))) == 1
    assert capsys.readouterr().err.count("already claimed; nothing was asked") == 2


def test_run_generation_whose_stored_login_cant_be_read_ends_failed_before_asking_the_coach(backend_db, capsys):
    # [A4] a missing logins key in the secret: the build fails with fixed text, no paid call, nothing saved
    from backend import plan_generation_runs

    database = backend_db[0]
    user_id = _seed_user(database)
    store_login(database, user_id, "coros", STORED_COROS)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    client = FakeClient(text=json.dumps(sample_plan()))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert client.calls == []
    [run] = database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert run["status"] == "failed"
    assert database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,)) == []
    err = capsys.readouterr().err
    assert f"plan generation {run_id}: failed (AccountLoginsError); nothing was saved" in err
    assert STORED_COROS["email"] not in err and STORED_COROS["password"] not in err


# [A2] The app's answers map onto the planner goal: "none" and unknown injuries are dropped, her goal date sets the
# plan's length (none picked: the goal's default length), strength defaults to 0, the strength session to 30 min, and
# health conditions are always empty.
@pytest.mark.parametrize("goal_type, injuries, extra_goal, expected_injuries, weeks, session_minutes", [
    ("5k", ["none"], {}, [], 10, 30),
    ("10k", ["knee", "left-calf-secret", "hip"], {}, ["knee", "hip"], 12, 30),
    ("habit", None, {"strengthDays": 0, "strengthSessionMinutes": 20}, [], 8, 20),
    ("10k", [], {"targetDate": "2027-01-31"}, [], 10, 30),
    ("5k", [], {"targetDate": "2027-05-23"}, [], 26, 30),
    ("5k", [], {"targetDate": None}, [], 10, 30),
], ids=["none_injury", "unknown_injury", "injuries_left_out_and_a_20_min_session", "goal_date",
        "goal_date_26_weeks_out", "no_goal_date"])
def test_goal_from_onboarding_maps_the_app_answers_onto_the_planner_goal(
        goal_type, injuries, extra_goal, expected_injuries, weeks, session_minutes):
    background = {"ability": "new", "runsPerWeekNow": 0, **({} if injuries is None else {"injuries": injuries})}
    body = {"profile": {}, "background": background, "goal": {"type": goal_type, "runDays": 3, **extra_goal}}

    goal = plan_generation.goal_from_onboarding(body, date(2026, 11, 18), _midday(date(2026, 11, 18)))

    assert goal == {
        "goal_type": goal_type, "start_date": "2026-11-23", "first_day": "2026-11-23",
        "first_week_split": {"run_days": 3, "strength_days": 0},
        "target_date": (date(2026, 11, 23) + timedelta(weeks=weeks, days=-1)).isoformat(), "weeks_total": weeks,
        "run_days": 3, "strength_days": 0, "ability": "new", "runs_per_week_now": 0,
        "injuries": expected_injuries, "age": None, "health_conditions": [],
        "strength_session_minutes": session_minutes, "progression": "balanced", "max_run_min": None}


# Her answers to "What matters most right now?" and "My runs should never be longer than __ min" go into the build's
# goal, are saved on the plan and come back on GET /plan's reply. An app that doesn't send them, or a build whose goal
# was stored before them, gives Balanced with no cap.
@pytest.mark.parametrize("answers, progression, max_run_min", [
    ({"progression": "habit", "maxRunMin": 45}, "habit", 45),
    ({"progression": "goal_date", "maxRunMin": None}, "goal_date", None),
    ({}, "balanced", None),
], ids=["habit_capped", "goal_date_uncapped", "not_answered"])
def test_the_onboarding_pace_and_run_cap_are_saved_on_the_plan_and_shown_on_the_plan_screen(
        backend_db, answers, progression, max_run_min):
    from backend.plan_overview import build_plan_overview

    database = backend_db[0]
    user_id = _seed_user(database)
    body = {**ONBOARDING_BODY, "goal": {**ONBOARDING_BODY["goal"], **answers}}
    today = date(2026, 11, 18)

    goal = plan_generation.goal_from_onboarding(body, today, _midday(today))
    plan_id, _, _ = plan_generation.save_plan(database, user_id, goal, sample_plan(), _midday(today))

    [row] = database.execute("SELECT progression, max_run_min FROM plans WHERE id = ?", (plan_id,))
    assert row == {"progression": progression, "max_run_min": max_run_min}
    reply = build_plan_overview(database, user_id, today)
    assert (reply["progression"], reply["maxRunMin"]) == (progression, max_run_min)


# A plan starting Wed 25 Nov keeps week 1's Monday as its start and saves her first day; the runs held before it are
# the 2 days before Wednesday, not before the Monday. A goal from before a start day could be picked starts on Monday.
@pytest.mark.parametrize("goal, first_day, held", [
    (sample_goal(first_day="2026-11-25", first_week_split={"run_days": 2, "strength_days": 0}), "2026-11-25",
     ["2026-11-23", "2026-11-24"]),
    ({key: value for key, value in sample_goal().items() if key not in ("first_day", "first_week_split")},
     "2026-11-23", ["2026-11-21"]),
], ids=["wednesday", "goal_without_a_first_day"])
def test_a_plan_saves_its_first_day_and_holds_her_runs_just_before_it(backend_db, goal, first_day, held):
    database = backend_db[0]
    user_id = _seed_user(database)
    database.batch([workout_row(user_id, None, day=day, status="done")
                    for day in ("2026-11-20", "2026-11-21", "2026-11-23", "2026-11-24")])

    plan_id, _, _ = plan_generation.save_plan(database, user_id, goal, sample_plan(), _midday(date(2026, 11, 18)))

    [row] = database.execute("SELECT start_date, first_day FROM plans WHERE id = ?", (plan_id,))
    assert row == {"start_date": "2026-11-23", "first_day": first_day}
    held_days = plan_generation.read_held_before_start(
        database, user_id, plan_generation.goal_first_day(goal), date(2026, 11, 18), coros=None)
    assert [run["date"] for run in held_days] == held


# A build already running when this shipped stored its goal without the two answers: its plan saves as Balanced.
def test_a_goal_stored_without_the_pace_and_run_cap_saves_a_balanced_plan_with_no_cap(backend_db):
    database = backend_db[0]
    user_id = _seed_user(database)
    goal = {key: value for key, value in sample_goal().items() if key not in ("progression", "max_run_min")}

    plan_id, _, _ = plan_generation.save_plan(database, user_id, goal, sample_plan(), _midday(date(2026, 11, 18)))

    [row] = database.execute("SELECT progression, max_run_min FROM plans WHERE id = ?", (plan_id,))
    assert row == {"progression": "balanced", "max_run_min": None}


# [A5] The app's build keeps her pace from the stored goal to the planner's check: a Build the habit build whose reply
# rises 10% in a week over an hour is asked again with the 5% rule named, and saves only a reply that keeps to it.
@pytest.mark.parametrize("second_reply, saved", [
    (HABIT_RUN_MINUTES, True),
    (TEN_PERCENT_IN_WEEK_2, False),
], ids=["retry_keeps_to_the_habit", "retry_still_rises_10_percent"])
def test_run_generation_retries_a_habit_plan_that_rises_too_fast_and_saves_only_one_that_keeps_to_it(
        backend_db, monkeypatch, capsys, second_reply, saved):
    from backend import plan_generation_runs

    database = backend_db[0]
    user_id = _seed_user(database)
    goal = sample_goal(progression="habit", max_run_min=45)
    run_id = plan_generation_runs.start_run(database, user_id, goal, datetime.now(timezone.utc))
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    client = FakeClient(texts=[json.dumps(sample_plan(run_minutes=TEN_PERCENT_IN_WEEK_2)),
                               json.dumps(sample_plan(run_minutes=second_reply))])

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert len(client.calls) == 2
    assert "over the 5% rule" in client.calls[1]["messages"][2]["content"]
    [run] = database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))
    plans = database.execute("SELECT progression, max_run_min FROM plans WHERE user_id = ?", (user_id,))
    if saved:
        assert (run["status"], plans) == ("done", [{"progression": "habit", "max_run_min": 45}])
    else:
        assert (run["status"], plans) == ("failed", [])
    # The plan call's timing line names each try's outcome and the broken rule by its label only, never the
    # problem's text (it quotes her minutes).
    output = capsys.readouterr()
    [line] = [line for line in (output.out + output.err).splitlines() if ": plan call " in line]
    second = "ok" if saved else "invalid: weekly_volume"
    assert re.search(rf"\(tries: \d+ s invalid: weekly_volume; \d+ s {second}\)$", line), line
    assert "5%" not in line and "min" not in line


# [A4] A plan saved after the app started the build (e.g. from the command line) is refused by the worker too:
# nothing is asked, the build ends failed and the existing plan is left alone.
def test_run_generation_refuses_a_plan_that_appeared_after_the_build_started(backend_db):
    from backend import plan_generation_runs

    database = backend_db[0]
    user_id = _seed_user(database)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    plan_id = new_id()
    database.batch([plan_row(plan_id, user_id)])
    client = FakeClient(text=json.dumps(sample_plan()))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert client.calls == []
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "failed"}]
    assert database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,)) == [{"id": plan_id}]


def _plan_with_upper_core_days() -> dict:
    """The sample plan with one upper-body/core strength day in each of weeks 1 and 2 (Tuesday, Thursday)."""
    plan = plan_with_strength("2026-11-24", "Upper body and core")
    second = plan_with_strength("2026-12-03", "Core strength")
    plan["workouts"] += [w for w in second["workouts"] if w["session_type"] == "strength"]
    plan["workouts"].sort(key=lambda workout: workout["date"])
    return plan


# A plan with strength days saves each one, with its focus, in the strength-workouts table, and asks the coach once
# per focus the plan uses (here only upper body/core: one extra call for two days). Both days of that focus get the
# GM2 workout, named `Cadence · <title>`. A failed strength call doesn't fail the build: the plan and its runs are
# saved and synced, and the strength days stay without exercises (nothing fills them in yet).
@pytest.mark.parametrize("strength_reply, workout_ids", [
    (json.dumps(sample_upper_core_reply()), [206, 204, 205]),
    ("{not json", None),
], ids=["coach_writes_the_workout", "strength_call_fails"])
def test_run_generation_saves_each_strength_day_with_its_focus_and_one_coach_workout_per_focus(
        backend_db, monkeypatch, capsys, strength_reply, workout_ids):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime.now(timezone.utc))
    goal = sample_goal(strength_days=1, injuries=["left knee"], age=34, health_conditions=["asthma"])
    run_id = plan_generation_runs.start_run(database, user_id, goal, datetime.now(timezone.utc))
    client = FakeClient(texts=[json.dumps(_plan_with_upper_core_days()), strength_reply])
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    [run] = database.execute("SELECT status, plan_id FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert run["status"] == "done", backend_name
    assert len(client.calls) == (2 if workout_ids else 3)  # the plan, then upper body/core (retried once on failure)
    [plan] = database.execute("SELECT strength_days_per_week FROM plans WHERE id = ?", (run["plan_id"],))
    assert plan == {"strength_days_per_week": 1}
    assert len(_saved_workouts(database, user_id)) == 40  # the runs, as before
    rows = database.execute(
        "SELECT plan_id, scheduled_date, focus, title, status, plan_json FROM strength_workouts WHERE user_id = ?"
        " ORDER BY scheduled_date", (user_id,))
    assert [(r["plan_id"], r["scheduled_date"], r["focus"], r["title"], r["status"]) for r in rows] == [
        (run["plan_id"], "2026-11-24", "upper_core", "Upper body and core", "planned"),
        (run["plan_id"], "2026-12-03", "upper_core", "Core strength", "planned")]
    for row in rows:
        if workout_ids is None:
            assert row["plan_json"] is None
            continue
        gm2_workout = json.loads(row["plan_json"])
        assert gm2_workout["name"] == "Cadence · Upper body and core"
        assert [exercise["id"] for exercise in gm2_workout["exercises"]] == workout_ids
    output = capsys.readouterr()
    for private in ("knee", "asthma"):
        assert private not in output.out + output.err


# A saved leg workout (speediance-cli plan format), written for 30 min unless a row says otherwise.
LEG_WORKOUT = json.dumps({"name": "Cadence · Legs and glutes", "exercises": []})


def _seed_shortlist(database, user_id):
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime.now(timezone.utc))


def _strength_lengths(database, plan_id):
    """The plan's live strength days by date: (plan_json, the session length it was written for)."""
    return {row["scheduled_date"]: (row["plan_json"], row["session_minutes"]) for row in database.execute(
        "SELECT scheduled_date, plan_json, session_minutes FROM strength_workouts WHERE plan_id = ?"
        " AND status != 'replaced'", (plan_id,))}


def _strength_rows(database, user_id):
    return {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, focus, plan_json FROM strength_workouts WHERE user_id = ?", (user_id,))}


def _plan_with_a_leg_and_an_upper_core_day() -> dict:
    """The sample plan plus a leg day (Tue 24 Nov) and an upper-body/core day (Thu 26 Nov)."""
    plan = plan_with_strength("2026-11-24", "Legs and glutes")
    plan["workouts"] += [w for w in plan_with_strength("2026-11-26", "Upper body and core")["workouts"]
                         if w["session_type"] == "strength"]
    plan["workouts"].sort(key=lambda workout: workout["date"])
    return plan


def _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id) -> str:
    """Saves `_plan_with_a_leg_and_an_upper_core_day`. Returns its id."""
    plan_id, _, strength_saved = plan_generation.save_plan(
        database, user_id, sample_goal(strength_days=2), _plan_with_a_leg_and_an_upper_core_day(),
        datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))
    assert strength_saved == 2
    return plan_id


# [A1] One coach call per focus, and each focus's workout lands only on its own days. A focus whose reply fails the
# checks twice leaves its days without exercises while the other focus is still written.
@pytest.mark.parametrize("replies, expected_names, calls", [
    ({}, {"2026-11-24": "Cadence · Legs and glutes", "2026-11-26": "Cadence · Upper body and core"}, 2),
    ({"legs": ["{not json"]}, {"2026-11-24": None, "2026-11-26": "Cadence · Upper body and core"}, 3),
], ids=["both_foci_written", "legs_fails_upper_core_still_written"])
def test_write_strength_workouts_stores_each_focus_workout_only_on_that_focus_days(
        backend_db, capsys, replies, expected_names, calls):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    client = _FocusClient(replies=replies)

    plan_generation.write_strength_workouts(database, CREDS, user_id, plan_id, date(2026, 11, 18), "build", client)

    assert len(client.calls) == calls, backend_name
    rows = _strength_rows(database, user_id)
    assert {day: row["focus"] for day, row in rows.items()} == {"2026-11-24": "legs", "2026-11-26": "upper_core"}
    assert {day: row["plan_json"] and json.loads(row["plan_json"])["name"] for day, row in rows.items()} == \
        expected_names
    err = capsys.readouterr().err
    assert ("legs strength workout failed" in err) == (expected_names["2026-11-24"] is None)


def _before_strength(monkeypatch, record):
    """Call `record()` each time the build starts its strength workouts, then write them as usual."""
    write = plan_generation.write_strength_workouts

    def recorded(*args, **kwargs):
        record()
        return write(*args, **kwargs)

    monkeypatch.setattr(plan_generation, "write_strength_workouts", recorded)


class _FocusClient(FakeClient):
    """Replies by the focus in the strength request, and holds each call until `together` calls are in flight
    (a `threading.Barrier`: broken, so the call raises, if they never are). `replies` gives a focus its reply texts
    in turn (the last one repeats); without, each focus gets its sample reply. `delays_s` holds a focus's call for
    that many seconds."""

    def __init__(self, together: int = 1, replies: dict | None = None, delays_s: dict | None = None):
        super().__init__()
        self._delays_s = delays_s or {}
        self._barrier = threading.Barrier(together, timeout=5)
        self._lock = threading.Lock()
        self._replies = {focus: list(texts) for focus, texts in (replies or {}).items()}

    def _text_for(self, kwargs):
        focus = sent_strength_request(kwargs)["focus"]
        self._barrier.wait()
        time.sleep(self._delays_s.get(focus, 0))
        with self._lock:
            texts = self._replies.get(focus)
            if not texts:
                return json.dumps(sample_strength_reply() if focus == "legs" else sample_upper_core_reply())
            return texts.pop(0) if len(texts) > 1 else texts[0]


# The strength coach is asked for every focus at the same time, not one after the other, and each focus's workout
# still lands only on its own days. Under MIN_RETRY_S of the shared budget nothing is asked.
@pytest.mark.parametrize("budget_s, written", [
    (claude.CLIENT_TIMEOUT_S, True),
    (claude.MIN_RETRY_S - 1, False),
], ids=["both_asked_at_once", "too_little_left"])
def test_write_strength_workouts_asks_for_each_focus_at_the_same_time(backend_db, budget_s, written):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    client = _FocusClient(together=2)

    all_written = plan_generation.write_strength_workouts(
        database, CREDS, user_id, plan_id, date(2026, 11, 18), "build", client, budget_s)

    assert all_written is written, backend_name
    assert len(client.calls) == (2 if written else 0)
    rows = _strength_rows(database, user_id)
    assert {day: row["plan_json"] and json.loads(row["plan_json"])["name"] for day, row in rows.items()} == (
        {"2026-11-24": "Cadence · Legs and glutes", "2026-11-26": "Cadence · Upper body and core"} if written
        else {"2026-11-24": None, "2026-11-26": None})


# [A5] Each strength call's timing line is its own call's time: a quick focus waiting behind a slow one in the log
# still says how long it took, so the log shows which focus is slow.
def test_write_strength_workouts_times_each_focus_by_its_own_call(backend_db, capsys):
    database = backend_db[0]
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)

    plan_generation.write_strength_workouts(database, CREDS, user_id, plan_id, date(2026, 11, 18), "build",
                                            _FocusClient(together=2, delays_s={"legs": 1.7}))

    out = capsys.readouterr().out
    assert "build: legs strength call 2 s" in out, out
    assert "build: upper_core strength call 0 s" in out, out


# Strength days added from the app reuse the workout their focus already has (no paid call); only a focus with no
# workout yet asks the coach.
def test_fill_strength_days_copies_a_focus_existing_workout_and_asks_only_for_a_focus_without_one(backend_db):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    leg_workout = LEG_WORKOUT
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE focus = 'legs'", (leg_workout,))
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-28")])  # a leg day added in the app
    client = FakeClient(texts=[json.dumps(sample_upper_core_reply())])

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 18), client)

    assert len(client.calls) == 1, backend_name  # upper/core only
    rows = _strength_rows(database, user_id)
    assert rows["2026-11-28"]["plan_json"] == leg_workout
    assert json.loads(rows["2026-11-26"]["plan_json"])["name"] == "Cadence · Upper body and core"


# The plan keeps the session length she picked, and its strength days get workouts written for it: a new day never
# copies a workout written for another length, so the coach is asked, for her length, and the day records it.
def test_a_plan_keeps_her_session_length_and_a_new_strength_day_gets_a_workout_written_for_it(backend_db):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id, _, _ = plan_generation.save_plan(
        database, user_id, sample_goal(strength_days=1, strength_session_minutes=20),
        plan_with_strength("2026-11-24", "Legs and glutes"), datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))
    thirty_min_workout = LEG_WORKOUT
    database.execute("UPDATE strength_workouts SET plan_json = ?, session_minutes = 30", (thirty_min_workout,))
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-28")])  # a leg day added in the app
    client = FakeClient(texts=[json.dumps(sample_strength_reply(sets_per_exercise=2))])  # about 17 min

    plan_generation.write_strength_workouts(database, CREDS, user_id, plan_id, date(2026, 11, 18), "build", client)

    assert database.execute("SELECT strength_session_minutes FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_session_minutes": 20}], backend_name
    [call] = client.calls
    assert sent_strength_request(call)["session_minutes"] == 20
    rows = _strength_lengths(database, plan_id)
    assert rows["2026-11-24"] == (thirty_min_workout, 30)
    assert len(json.loads(rows["2026-11-28"][0])["exercises"][1]["sets"]) == 2
    assert rows["2026-11-28"][1] == 20


# After she changes the session length in the app, the fill job rewrites only her upcoming planned days written for
# another length, from the earliest change day on (11:00 Tue 24 Nov Melbourne: Wed 25), and never one already sent
# to the GM2; today's, done and sent days keep their workout, and a failed coach call leaves the old one in place.
@pytest.mark.parametrize("texts, rewritten", [
    ([json.dumps(sample_strength_reply(sets_per_exercise=2))], True),  # about 17 min: fits 20
    (["{not json", "{not json"], False),
], ids=["coach_writes_the_new_length", "coach_fails_old_workout_kept"])
def test_fill_strength_days_rewrites_upcoming_unsent_days_written_for_another_length(
        backend_db, monkeypatch, texts, rewritten):
    database, backend_name, _, _ = backend_db
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc)))
    user_id, plan_id = _seed_user(database), new_id()
    _seed_shortlist(database, user_id)
    old = LEG_WORKOUT  # written for 30 min (the default)
    sent_id = new_id()
    database.batch([
        plan_row(plan_id, user_id, strength_session_minutes=20),
        strength_workout_row(user_id, plan_id, day="2026-11-24", plan_json=old),  # today
        strength_workout_row(user_id, plan_id, day="2026-11-26", plan_json=old, strength_id=sent_id),
        strength_workout_row(user_id, plan_id, day="2026-11-27", plan_json=old, status="done"),
        strength_workout_row(user_id, plan_id, day="2026-11-28", plan_json=old),
        *strength_push_rows(user_id, sent_id, "2026-11-26"),
    ])
    client = FakeClient(texts=texts)

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 24), client)

    assert len(client.calls) == len(texts), backend_name
    assert sent_strength_request(client.calls[0])[
        "session_minutes"] == 20
    rows = _strength_lengths(database, plan_id)
    for kept in ("2026-11-24", "2026-11-26", "2026-11-27"):
        assert rows[kept] == (old, 30), kept
    if rewritten:
        assert len(json.loads(rows["2026-11-28"][0])["exercises"][1]["sets"]) == 2
        assert rows["2026-11-28"][1] == 20
    else:
        assert rows["2026-11-28"] == (old, 30)


# [A1] The fill job's first day is worked out when it runs: from 21:00 Melbourne tomorrow's day may already be on its
# way to the GM2, so only the day after tomorrow on is rewritten. A date already sent is kept even when the send
# belongs to an earlier row of that date (a day replaced then added again), or to a plan since deleted (only its
# `strength_push_history` row is left).
@pytest.mark.parametrize("now_utc, sent_from, rewritten", [
    (datetime(2026, 11, 24, 10, 30, tzinfo=timezone.utc), None, {"2026-11-26", "2026-11-28"}),  # 21:30 Tue
    (datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc), "replaced_row", {"2026-11-25", "2026-11-28"}),  # 11:00 Tue
    (datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc), "deleted_plan", {"2026-11-25", "2026-11-28"}),
], ids=["evening_skips_tomorrow", "date_sent_from_a_replaced_row", "date_sent_by_a_deleted_plan"])
def test_fill_strength_days_rewrites_from_the_day_a_change_can_still_reach_and_never_a_sent_date(
        backend_db, monkeypatch, now_utc, sent_from, rewritten):
    database, backend_name, _, _ = backend_db
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(now_utc))
    user_id, plan_id, replaced_id = _seed_user(database), new_id(), new_id()
    _seed_shortlist(database, user_id)
    old = LEG_WORKOUT  # written for 30 min
    statements = [plan_row(plan_id, user_id, strength_session_minutes=20),
                  *[strength_workout_row(user_id, plan_id, day=day, plan_json=old)
                    for day in ("2026-11-25", "2026-11-26", "2026-11-28")]]
    if sent_from == "replaced_row":
        statements += [
            strength_workout_row(user_id, plan_id, day="2026-11-26", plan_json=old, status="replaced",
                                 strength_id=replaced_id),
            *strength_push_rows(user_id, replaced_id, "2026-11-26"),
        ]
    elif sent_from == "deleted_plan":
        _, history = strength_push_rows(user_id, replaced_id, "2026-11-26")
        statements.append(history)  # the history row alone
    database.batch(statements)
    client = FakeClient(texts=[json.dumps(sample_strength_reply(sets_per_exercise=2))])

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 24), client)

    rows = _strength_lengths(database, plan_id)
    assert {day for day, (_, minutes) in rows.items() if minutes == 20} == rewritten, backend_name
    assert all(rows[day] == (old, 30) for day in rows.keys() - rewritten)


# [A2] Switching back to a length the plan already has a workout for (a done 20-min day) copies it onto her upcoming
# days written for another length: no paid coach call.
def test_fill_strength_days_copies_a_workout_already_written_for_the_new_length_without_asking_the_coach(
        backend_db, monkeypatch):
    database, backend_name, _, _ = backend_db
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc)))
    user_id, plan_id = _seed_user(database), new_id()
    _seed_shortlist(database, user_id)
    twenty = json.dumps({"name": "Cadence · Legs and glutes", "exercises": [], "minutes": 20})
    thirty = json.dumps({"name": "Cadence · Legs and glutes", "exercises": [], "minutes": 30})
    database.batch([
        plan_row(plan_id, user_id, strength_session_minutes=20),
        strength_workout_row(user_id, plan_id, day="2026-11-23", plan_json=twenty, status="done",
                             session_minutes=20),
        strength_workout_row(user_id, plan_id, day="2026-11-28", plan_json=thirty),
    ])
    client = FakeClient(texts=[json.dumps(sample_strength_reply(sets_per_exercise=2))])

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 24), client)

    assert client.calls == [], backend_name
    assert _strength_lengths(database, plan_id)["2026-11-28"] == (twenty, 20)


# [A3] She changes the length again while the coach writes the first one: its late reply (for 20 min) is dropped,
# and her days keep their old workout for the next job to rewrite at the newest length.
def test_fill_strength_days_drops_a_reply_for_a_length_she_changed_while_the_coach_answered(backend_db, monkeypatch):
    database, backend_name, _, local_file = backend_db
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc)))
    user_id, plan_id = _seed_user(database), new_id()
    _seed_shortlist(database, user_id)
    old = LEG_WORKOUT  # written for 30 min
    database.batch([plan_row(plan_id, user_id, strength_session_minutes=20),
                    strength_workout_row(user_id, plan_id, day="2026-11-28", plan_json=old)])

    def change_length_from_the_app():  # the app's server has its own connection (the coach call runs on a thread)
        app_db = database if backend_name == "turso" else local_connection(local_file)
        app_db.execute("UPDATE plans SET strength_session_minutes = 45 WHERE id = ?", (plan_id,))

    client = RunsDuringCall(change_length_from_the_app, json.dumps(sample_strength_reply(sets_per_exercise=2)))

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 24), client)

    assert len(client.calls) == 1, backend_name
    assert _strength_lengths(database, plan_id)["2026-11-28"] == (old, 30)


# [A3] A build the app asked for before the release saved its goal without a session length: the worker still saves
# the plan, as 30 min, and its strength days record 30.
def test_save_plan_from_a_goal_saved_before_the_session_length_existed_counts_as_30_min(backend_db):
    database = backend_db[0]
    user_id = _seed_user(database)
    goal = {key: value for key, value in sample_goal(strength_days=1).items() if key != "strength_session_minutes"}

    plan_id, _, _ = plan_generation.save_plan(database, user_id, goal, plan_with_strength("2026-11-24", "Legs"),
                                              datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc))

    assert database.execute("SELECT strength_session_minutes FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_session_minutes": 30}]
    assert database.execute("SELECT session_minutes FROM strength_workouts WHERE plan_id = ?", (plan_id,)) == [
        {"session_minutes": 30}]


# [A7] A plan paused (or ended) before the fill job ran: nothing is asked or written.
def test_fill_strength_days_on_a_plan_no_longer_active_asks_nothing(backend_db):
    database = backend_db[0]
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))
    client = FakeClient(texts=[json.dumps(sample_strength_reply()), json.dumps(sample_upper_core_reply())])

    plan_generation.fill_strength_days(database, CREDS, plan_id, date(2026, 11, 18), client)

    assert client.calls == []
    assert all(row["plan_json"] is None for row in _strength_rows(database, user_id).values())


# [A2] Without her shortlist saved, a plan with strength days still builds and syncs; the strength coach isn't paid
# for (refused before the call) and the strength days are saved without exercises.
def test_run_generation_without_a_shortlist_saves_strength_days_without_asking_the_strength_coach(
        backend_db, monkeypatch, capsys):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(strength_days=1), datetime.now(timezone.utc))
    client = FakeClient(text=json.dumps(plan_with_strength("2026-11-24", "Upper body and core")))
    synced = []
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: synced.append(args[2]))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert len(client.calls) == 1, backend_name  # the plan only
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "done"}]
    assert synced == [user_id]
    rows = _strength_rows(database, user_id)
    assert {day: (row["focus"], row["plan_json"]) for day, row in rows.items()} == {
        "2026-11-24": ("upper_core", None)}
    output = capsys.readouterr()
    assert "upper_core strength workout failed" in output.err
    assert "1 strength days saved" in output.out


# [A3] Sign-off Q3: the coach writes one workout per focus for the whole plan, then plain code eases them on bad
# days. A build on a period day (or with poor recovery) must still store the normal workout, not bake that day's
# ease-off caps into every strength day of the plan.
def test_write_strength_workouts_stores_the_normal_workout_even_when_built_on_an_eased_day(backend_db):
    from backend.menstrual_cycle import add_period_start

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    add_period_start(database, user_id, date(2026, 11, 18), datetime.now(timezone.utc))  # today: period day 1
    plan_id = _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    database.execute("DELETE FROM strength_workouts WHERE focus = 'legs'")
    client = FakeClient(texts=[json.dumps(sample_upper_core_reply())])  # 3 sets on two exercises: not eased

    plan_generation.write_strength_workouts(database, CREDS, user_id, plan_id, date(2026, 11, 18), "build", client)

    assert len(client.calls) == 1, backend_name
    [row] = _strength_rows(database, user_id).values()
    assert row["plan_json"] is not None


# [A4] A plan finished by hand can leave planned strength days, like planned runs: the build must refuse before the
# paid call (as it does for runs), not pay for a plan and then fail to save it on the one-strength-day-a-day index.
def test_run_generation_refuses_before_asking_when_an_old_plan_still_has_a_planned_strength_day(backend_db):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    old_plan = new_id()
    database.batch([plan_row(old_plan, user_id, status="finished"), (
        "INSERT INTO strength_workouts (id, user_id, plan_id, scheduled_date, focus, title, status, created_at)"
        " VALUES (?, ?, ?, '2026-11-24', 'upper_core', 'Upper body and core', 'planned', '2026-11-01T00:00:00')",
        (new_id(), user_id, old_plan))])
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(strength_days=1), datetime.now(timezone.utc))
    client = FakeClient(text=json.dumps(plan_with_strength("2026-11-24", "Upper body and core")))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert client.calls == [], backend_name
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "failed"}]


# A plan using both foci gets one coach call each, and every strength day gets its own focus's workout. The order is
# save, done, COROS sync, then the strength coach, so neither a sync failure nor a strength timeout turns a saved
# plan into a failed build.
@pytest.mark.parametrize("mark_fails", [False, True], ids=["sync_marked", "sync_mark_fails"])
def test_run_generation_writes_both_foci_workouts_after_the_sync_and_done(backend_db, monkeypatch, mark_fails):
    from backend import plan_generation_runs

    if mark_fails:  # [A2] a database blip recording the sync's result never skips the strength step
        def failing_mark(*args, **kwargs):
            raise RuntimeError("turso blip")
        monkeypatch.setattr(plan_generation_runs, "mark_watch_sync", failing_mark)
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    plan = _plan_with_a_leg_and_an_upper_core_day()
    # The plan reply itself is tested above; here it's taken as checked so both foci reach the strength coach.
    monkeypatch.setattr(plan_generation, "generate_plan", lambda *args, **kwargs: {"ok": True, "plan": plan})
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(strength_days=2), datetime.now(timezone.utc))
    steps, written_at_sync, status_at_strength = [], [], []
    set_step = plan_generation_runs.set_step
    monkeypatch.setattr(plan_generation_runs, "set_step",
                        lambda db_, run, step, now: (steps.append(step), set_step(db_, run, step, now)))
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: written_at_sync.append(
        sorted(row["focus"] for row in database.execute(
            "SELECT focus FROM strength_workouts WHERE user_id = ? AND plan_json IS NOT NULL", (user_id,)))))
    client = _FocusClient()
    _before_strength(monkeypatch, lambda: status_at_strength.append(database.execute(
        "SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))[0]["status"]))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    [run] = database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert run["status"] == "done", backend_name
    assert len(client.calls) == 2
    assert steps == ["scheduling"]  # paces is set by the claim; done comes before the sync
    assert written_at_sync == [[]]  # nothing written yet at the sync
    assert status_at_strength == ["done"]
    names = {day: json.loads(row["plan_json"])["name"] for day, row in _strength_rows(database, user_id).items()}
    assert names == {"2026-11-24": "Cadence · Legs and glutes", "2026-11-26": "Cadence · Upper body and core"}


# The app build's strength calls share what's left of the plan call's 540 s: each waits at most what's left, and none
# starts with under 90 s left, so the build (plus its COROS sync) can't run past its 900 s Lambda.
@pytest.mark.parametrize("plan_call_s, strength_timeouts", [
    (100, [claude.CLIENT_TIMEOUT_S - 100] * 2),
    (claude.CLIENT_TIMEOUT_S - claude.MIN_RETRY_S + 1, []),
], ids=["time_left", "too_little_left"])
def test_run_generation_gives_the_strength_calls_only_what_is_left_of_the_plan_calls_budget(
        backend_db, monkeypatch, capsys, plan_call_s, strength_timeouts):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    clock = [0.0]
    monkeypatch.setattr(plan_generation, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def slow_plan_call(*args, **kwargs):
        clock[0] += plan_call_s
        return {"ok": True, "plan": _plan_with_a_leg_and_an_upper_core_day()}

    monkeypatch.setattr(plan_generation, "generate_plan", slow_plan_call)
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(strength_days=2), datetime.now(timezone.utc))
    client = _FocusClient()

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    assert [call.get("timeout") for call in client.calls] == strength_timeouts, backend_name
    filled = [row["plan_json"] is not None for row in _strength_rows(database, user_id).values()]
    assert filled == [bool(strength_timeouts)] * 2
    assert ("strength workout failed (no time left)" in capsys.readouterr().err) is not strength_timeouts


# The app asked late on Sunday 22 Nov (the plan starts Monday 23 Nov) and the build finished after midnight: the watch
# still gets the plan's first day, not just Tuesday on.
@pytest.mark.parametrize("built_on, synced_from", [
    (date(2026, 11, 18), date(2026, 11, 18)),
    (date(2026, 11, 23), date(2026, 11, 22)),
], ids=["built_before_the_start", "built_past_midnight_on_the_first_day"])
def test_run_generation_syncs_the_watch_from_the_plans_first_day_when_built_past_midnight(
        backend_db, monkeypatch, built_on, synced_from):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    synced = []
    monkeypatch.setattr(plan_generation, "sync_calendar",
                        lambda database, creds, sync_user, today, *args, **kwargs: synced.append(today))

    plan_generation.run_generation(database, CREDS, run_id, built_on, client=FakeClient(text=json.dumps(sample_plan())))

    assert synced == [synced_from], backend_name


# A plan build whose strength call failed left a focus without exercises (the nightly check fails before such a day):
# `--strength-only` asks again for that focus only, leaves a focus that has its workout alone, and a rerun asks nothing.
def test_main_strength_only_fills_only_the_strength_days_still_without_exercises(
        backend_db, env_claude_key, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    _seed_shortlist(database, user_id)
    _saved_plan_with_a_leg_and_an_upper_core_day(database, user_id)
    kept = json.dumps({"name": "Cadence · Upper body and core", "exercises": []})
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE focus = 'upper_core'", (kept,))
    monkeypatch.setattr(plan_generation, "connect", lambda secrets: database)
    client = FakeClient(texts=[json.dumps(sample_strength_reply())])
    monkeypatch.setattr(claude, "make_client", lambda api_key: client)

    assert plan_generation.main(["--strength-only"]) == 0, backend_name
    assert plan_generation.main(["--strength-only"]) == 0

    assert len(client.calls) == 1  # legs, once
    rows = _strength_rows(database, user_id)
    assert json.loads(rows["2026-11-24"]["plan_json"])["name"] == "Cadence · Legs and glutes"
    assert rows["2026-11-26"]["plan_json"] == kept
    assert capsys.readouterr().out.count("every planned strength day has its exercises") == 2


# `--strength-only` is the fallback when the app's fill job couldn't start: after a length change it rewrites her
# upcoming days written for another length too (11:00 Tue 24 Nov Melbourne: from Wed 25), never today's.
def test_main_strength_only_rewrites_upcoming_days_written_for_another_length(
        backend_db, env_claude_key, monkeypatch):
    database, backend_name, _, _ = backend_db
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc)))
    user_id, plan_id = _seed_user(database), new_id()
    _seed_shortlist(database, user_id)
    old = LEG_WORKOUT  # written for 30 min
    database.batch([
        plan_row(plan_id, user_id, strength_session_minutes=20),
        strength_workout_row(user_id, plan_id, day="2026-11-24", plan_json=old),
        strength_workout_row(user_id, plan_id, day="2026-11-28", plan_json=old),
    ])
    monkeypatch.setattr(plan_generation, "connect", lambda secrets: database)
    client = FakeClient(texts=[json.dumps(sample_strength_reply(sets_per_exercise=2))])
    monkeypatch.setattr(claude, "make_client", lambda api_key: client)

    assert plan_generation.main(["--strength-only"]) == 0, backend_name

    assert len(client.calls) == 1
    rows = _strength_lengths(database, plan_id)
    assert rows["2026-11-24"] == (old, 30)
    assert rows["2026-11-28"][1] == 20 and rows["2026-11-28"][0] != old


# The command keeps the app build's order: save, COROS sync, then the strength coach. A failed sync still writes the
# strength workouts (then the command reports the sync failure).
@pytest.mark.parametrize("sync_error, code", [(None, 0), (RuntimeError("secret-token"), 1)],
                         ids=["synced", "sync_fails"])
def test_main_writes_the_strength_workouts_after_the_coros_sync(
        backend_db, env_claude_key, tmp_path, monkeypatch, sync_error, code):
    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    config, _, synced = _wire_main(database, tmp_path, monkeypatch, {"ok": True, "plan": plan_with_strength(
        "2026-11-26", "Upper body and core")}, sync_error=sync_error)
    order = []
    monkeypatch.setattr(plan_generation, "write_strength_workouts",
                        lambda *args, **kwargs: order.append(("strength", len(synced))))

    assert command_exit_code(plan_generation.main, ["--config", str(config)]) == code, backend_name

    assert order == [("strength", 1)]  # after the one sync


# The new plan's first day (Mon 23 Nov) is its only edge with days before it (nothing follows a plan's last day): its
# three-run-days and leg-day rules count her days in the RULE_REACH_DAYS before it, read at build time. Done runs
# from any plan or none and runs she added count, and a done leg day the day before. A missed or skipped run, an old
# plan's leftover planned run (never on the watch) and anything further back don't, so the plan saves.
@pytest.mark.parametrize("held, plan, problem", [
    ([("run", "2026-11-21", "done", "old"), ("run", "2026-11-22", "planned", None)], sample_plan(),
     "2026-11-21: three run days in a row"),
    ([("strength", "2026-11-22", "done", "old")], sample_plan(), "2026-11-22: leg strength next to a run day"),
    ([("run", "2026-11-22", "done", None)],
     plan_with_workout(0, session_type="strength", title="Legs and glutes", blocks=[]),
     "2026-11-23: leg strength next to a run day"),
    ([("run", "2026-11-20", "done", None), ("run", "2026-11-21", "missed", "old"),
      ("run", "2026-11-22", "skipped", "old"), ("run", "2026-11-22", "planned", "old"),
      ("strength", "2026-11-22", "skipped", "old")], sample_plan(), None),
], ids=["three_in_a_row", "next_to_her_leg_day", "leg_day_next_to_her_run", "not_counted"])
def test_run_generation_holds_the_new_plans_first_days_to_her_days_just_before_the_start(
        backend_db, monkeypatch, held, plan, problem):
    from backend import plan_generation_runs

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    old_plan = new_id()
    rows = [plan_row(old_plan, user_id, status="finished")]
    for kind, day, status, plan_id in held:
        plan_id = old_plan if plan_id == "old" else None
        rows.append(strength_workout_row(user_id, old_plan, day=day, status=status) if kind == "strength"
                    else workout_row(user_id, plan_id, day=day, status=status))
    database.batch(rows)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    client = FakeClient(text=json.dumps(plan))

    plan_generation.run_generation(database, CREDS, run_id, date(2026, 11, 18), client=client)

    [run] = database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))
    if problem is None:
        assert (run["status"], len(client.calls)) == ("done", 1), backend_name
        assert '"held_before_start": []' in client.calls[0]["messages"][0]["content"]
        assert '"heart_rate": null' in client.calls[0]["messages"][0]["content"]  # no values saved: effort targets
    else:  # refused, retried once with the problem, then nothing saved
        assert (run["status"], len(client.calls)) == ("failed", 2), backend_name
        assert problem in json.dumps(client.calls[1]["messages"])
        assert database.execute("SELECT id FROM plans WHERE status = 'active'") == []


# Her run today isn't saved until the 22:00 check, so a build whose held days include today reads today's COROS runs
# (any run, Cadence entry or not) with the session the sync then reuses. A walk isn't a run day; a failed read
# builds with her saved days only; a build further out doesn't read COROS at all.
@pytest.mark.parametrize("built_on, today_activity, problem", [
    (date(2026, 11, 22), 100, "2026-11-21: three run days in a row"),  # Sat saved, Sun on COROS, Mon in the plan
    (date(2026, 11, 22), 900, None),
    (date(2026, 11, 22), "read fails", None),
    (date(2026, 11, 18), 100, None),
], ids=["run_the_day_before", "walk_the_day_before", "coros_read_fails", "days_before_the_reach"])
def test_run_generation_holds_the_new_plans_first_days_to_her_coros_run_today(
        backend_db, monkeypatch, capsys, built_on, today_activity, problem):
    from backend import plan_generation_runs
    from backend.coros_client import CorosSession
    from tests.support.fake_coros_api import FakeCorosCalendar, melbourne_today

    database, backend_name, _, _ = backend_db
    user_id = _seed_user(database)
    store_login(database, user_id, "coros", STORED_COROS)
    database.batch([workout_row(user_id, None, day="2026-11-21", status="done")])
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    if today_activity == "read fails":
        def coros_down(self, day):
            raise ConnectionError("COROS is down")

        monkeypatch.setattr(CorosSession, "list_activities", coros_down)
    else:
        coros_fake.add_activity((built_on - melbourne_today()).days, sport_type=today_activity)
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), datetime.now(timezone.utc))
    client = FakeClient(text=json.dumps(sample_plan()))

    plan_generation.run_generation(database, dict(CREDS, **KEY_SECRETS), run_id, built_on, client=client)

    [run] = database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,))
    if problem is None:
        assert (run["status"], len(client.calls)) == ("done", 1), backend_name
        assert len(coros_fake.login_calls) == 1  # today's read and the sync share one sign-in
    else:  # refused, retried once with the problem, then nothing saved
        assert (run["status"], len(client.calls)) == ("failed", 2), backend_name
        assert problem in json.dumps(client.calls[1]["messages"])
    if built_on == date(2026, 11, 18):
        assert coros_fake.activity_calls == []
    err = capsys.readouterr().err
    assert ("today's COROS runs unread (ConnectionError)" in err) == (today_activity == "read fails")
    assert "COROS is down" not in err


# Starting a new plan from the app replaces her current one (active or paused) in the new plan's own save. An old plan
# with a done session is kept, retired: its plan and its planned runs and strength days become `replaced`, and every
# other row (done, missed and skipped runs, ratings, week names, adjustments...) stays. One with nothing done is
# removed with every row that belongs to it. Her added runs and another person's plan are never touched.
@pytest.mark.parametrize("old_status, done", [("active", True), ("paused", False)],
                         ids=["with_a_done_run_is_retired", "with_nothing_done_is_removed"])
def test_a_build_started_to_replace_her_plan_retires_or_removes_the_old_plan_as_it_saves_the_new_one(
        backend_db, monkeypatch, old_status, done):
    from backend import app_api
    from backend.app_api import handle_request
    from tests.support.login_claims import login_claims
    from tests.support.plan_history import plan_with_history_rows, rows_of_plan

    database, backend_name, _, _ = backend_db
    db.apply_migrations(database)
    built_at = datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc)  # Wed 11:00 Melbourne: the new plan starts Mon 23rd
    monkeypatch.setattr(app_api, "datetime", frozen_datetime(built_at))
    monkeypatch.setattr(plan_generation, "datetime", frozen_datetime(built_at))
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    email, user_id = "jas@example.test", new_id()
    invited = frozenset({email})
    assert handle_request(database, "GET", "/me", login_claims(user_id, email), None, invited).status == 200
    store_login(database, user_id, "coros", STORED_COROS)
    old_plan, other_user, other_plan, added_run = new_id(), new_id(), new_id(), new_id()
    database.batch([
        *plan_with_history_rows(user_id, old_plan, status=old_status, done=done),
        workout_row(user_id, None, day="2026-11-26", title="Added run", workout_id=added_run),
        user_row(other_user),
        *plan_with_history_rows(other_user, other_plan, done=False),
    ])
    before = rows_of_plan(database, old_plan)
    other_before = rows_of_plan(database, other_plan)
    started = []

    def post(goal_changes):
        body = {**ONBOARDING_BODY, "goal": {**ONBOARDING_BODY["goal"], **goal_changes}}
        return handle_request(database, "POST", "/plan/generate", login_claims(user_id, email), body, invited,
                              start_plan_generation=started.append)

    accepted = post({"replacePlan": True})
    assert accepted.status == 202 and started == [accepted.body["id"]]
    assert rows_of_plan(database, old_plan) == before  # the old plan runs on until the new one is saved

    plan_generation.run_generation(database, dict(CREDS, **KEY_SECRETS), accepted.body["id"], date(2026, 11, 18),
                                   client=FakeClient(text=json.dumps(sample_plan())))

    [run] = database.execute("SELECT status, plan_id FROM plan_generation_runs WHERE id = ?", (accepted.body["id"],))
    assert run["status"] == "done"
    assert database.execute("SELECT id, status FROM plans WHERE user_id = ? AND status IN ('active', 'paused')",
                            (user_id,)) == [{"id": run["plan_id"], "status": "active"}]
    assert len(database.execute("SELECT id FROM workouts WHERE plan_id = ? AND status = 'planned'",
                                (run["plan_id"],))) == 40
    if done:
        retired = {table: (sorted("replaced" if status == "planned" else status for status in statuses)
                           if isinstance(statuses, list) else statuses)
                   for table, statuses in before.items()}
        retired["plans"] = ["replaced"]
        assert rows_of_plan(database, old_plan) == retired
    else:
        assert rows_of_plan(database, old_plan) == {}  # nothing left anywhere that belongs to it
    assert database.execute("SELECT plan_id, status FROM workouts WHERE id = ?", (added_run,)) == [
        {"plan_id": None, "status": "planned"}]
    assert rows_of_plan(database, other_plan) == other_before


def _start_replacing_build(database, old_plan_rows, old_plan, old_status):
    """Her user with a COROS login, her old plan (`old_plan_rows`) and a build started to replace it, as the app's
    build request with `replacePlan` stores it. Returns (user id, run id)."""
    from backend import plan_generation_runs

    user_id = _seed_user(database)
    store_login(database, user_id, "coros", STORED_COROS)
    database.batch(old_plan_rows(user_id))
    goal = dict(sample_goal(), replaces_plan={"id": old_plan, "status": old_status})
    return user_id, plan_generation_runs.start_run(database, user_id, goal, datetime.now(timezone.utc))


def _set_plan_status(status):
    return lambda database, plan_id: database.execute("UPDATE plans SET status = ? WHERE id = ?", (status, plan_id))


# A build replacing her plan that fails, or whose old plan was paused, resumed or finished while the coach answered,
# saves nothing: the old plan stays exactly as it then was, the run ends failed (the app's usual failure screen) and
# only the log says the plan changed.
@pytest.mark.parametrize("old_status, during, reply, logged", [
    ("active", None, "{not json", "failed (planner malformed)"),
    ("active", _set_plan_status("paused"), json.dumps(sample_plan()), "the current plan changed while building"),
    ("paused", _set_plan_status("active"), json.dumps(sample_plan()), "the current plan changed while building"),
    ("active", _set_plan_status("finished"), json.dumps(sample_plan()), "the current plan changed while building"),
], ids=["planner_fails", "paused_meanwhile", "resumed_meanwhile", "finished_meanwhile"])
def test_run_generation_replacing_her_plan_saves_nothing_when_it_fails_or_the_old_plan_changed_meanwhile(
        backend_db, monkeypatch, capsys, old_status, during, reply, logged):
    from tests.support.plan_history import plan_with_history_rows, rows_of_plan

    database = backend_db[0]
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    old_plan = new_id()
    user_id, run_id = _start_replacing_build(
        database, lambda user: plan_with_history_rows(user, old_plan, status=old_status, done=False),
        old_plan, old_status)
    seen = {}

    def meanwhile():
        if during:
            during(database, old_plan)
        seen["old"] = rows_of_plan(database, old_plan)

    plan_generation.run_generation(database, dict(CREDS, **KEY_SECRETS), run_id, date(2026, 11, 18),
                                   client=RunsDuringCall(meanwhile, reply))

    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "failed"}]
    assert rows_of_plan(database, old_plan) == seen["old"]
    assert [row["id"] for row in database.execute("SELECT id FROM plans WHERE user_id = ?", (user_id,))] == [old_plan]
    assert logged in capsys.readouterr().err


# What the replace keeps is decided in the save itself: a run saved done while the coach answered keeps the old plan
# (retired). A run done today isn't a done session until the 22:00 check saves it, so a plan whose only run today is
# still planned is removed (and a strength fill for it afterwards writes nothing). A plan `finish_past_plan` ends at
# the build's check is left finished and the build goes on as a normal one.
@pytest.mark.parametrize("case, old_plan_status", [
    ("done_meanwhile", ["replaced"]),
    ("todays_run_still_planned", []),
    ("over_at_the_check", ["finished"]),
])
def test_run_generation_replacing_her_plan_keeps_or_removes_it_by_what_is_done_at_the_save(
        backend_db, monkeypatch, case, old_plan_status):
    from tests.support.plan_history import plan_with_history_rows

    database = backend_db[0]
    monkeypatch.setattr(plan_generation, "sync_calendar", lambda *args, **kwargs: None)
    old_plan = new_id()
    rows = {
        "done_meanwhile": lambda user: [*plan_with_history_rows(user, old_plan, done=False),
                                        workout_row(user, old_plan, day="2026-11-18")],
        "todays_run_still_planned": lambda user: [plan_row(old_plan, user),
                                                  workout_row(user, old_plan, day="2026-11-18")],
        "over_at_the_check": lambda user: [plan_row(old_plan, user, target_date="2026-11-15")],
    }[case]
    user_id, run_id = _start_replacing_build(database, rows, old_plan, "active")

    def meanwhile():
        if case == "done_meanwhile":  # the 22:00 check saves today's run
            database.execute("UPDATE workouts SET status = 'done' WHERE plan_id = ? AND scheduled_date = '2026-11-18'",
                             (old_plan,))

    plan_generation.run_generation(database, dict(CREDS, **KEY_SECRETS), run_id, date(2026, 11, 18),
                                   client=RunsDuringCall(meanwhile, json.dumps(sample_plan())))

    [run] = database.execute("SELECT status, plan_id FROM plan_generation_runs WHERE id = ?", (run_id,))
    assert run["status"] == "done"
    assert database.execute("SELECT id FROM plans WHERE user_id = ? AND status = 'active'", (user_id,)) == [
        {"id": run["plan_id"]}]
    old = database.execute("SELECT status FROM plans WHERE id = ?", (old_plan,))
    assert [row["status"] for row in old] == old_plan_status
    if case == "todays_run_still_planned":
        assert database.execute("SELECT id FROM workouts WHERE plan_id = ?", (old_plan,)) == []
        plan_generation.fill_strength_days(database, KEY_SECRETS, old_plan, date(2026, 11, 18), client=FakeClient())
        assert database.execute("SELECT id FROM strength_workouts WHERE plan_id = ?", (old_plan,)) == []


# Replacing a plan she trained on retires it, and her skipped runs and strength days from the new plan's first day on
# go with it (`replaced`), so they never hold days the new plan may use; ones before that day stay as they were.
def test_replacing_a_plan_she_trained_on_retires_its_skipped_days_from_the_new_plans_first_day(backend_db):
    from tests.support.plan_history import day_statuses

    database = backend_db[0]
    user_id, old_plan = _seed_user(database), new_id()
    before, on_first_day, after, strength_after = new_id(), new_id(), new_id(), new_id()
    database.batch([
        plan_row(old_plan, user_id, start_date="2026-11-16"),
        workout_row(user_id, old_plan, day="2026-11-17", status="done", coros_activity_id="activity-old"),
        workout_row(user_id, old_plan, day="2026-11-19", status="skipped", workout_id=before),
        workout_row(user_id, old_plan, day="2026-11-23", status="skipped", workout_id=on_first_day),
        workout_row(user_id, old_plan, day="2026-11-26", status="skipped", workout_id=after),
        strength_workout_row(user_id, old_plan, day="2026-11-27", status="skipped", strength_id=strength_after),
    ])

    plan_generation.save_plan(database, user_id, sample_goal(), sample_plan(),
                              datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc),
                              replaces={"id": old_plan, "status": "active"})

    statuses = day_statuses(database)
    assert database.execute("SELECT status FROM plans WHERE id = ?", (old_plan,)) == [{"status": "replaced"}]
    assert {key: statuses[key] for key in (before, on_first_day, after, strength_after)} == {
        before: "skipped", on_first_day: "replaced", after: "replaced", strength_after: "replaced"}
