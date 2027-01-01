"""The strength coach command (`backend/strength_generation.py`): builds a request from her saved shortlist,
recovery and cycle, asks Claude for one GM2 workout, checks it (one retry), prints it in speediance-cli's plan
format and can pass it through the tool's dry run. Nothing is saved or sent to the machine.

Seam: `main(argv)`, with a fake database, secret, Claude client and speediance-cli.
"""

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from backend import speediance_client, strength_generation
from backend.exercise_catalog import refresh_exercise_catalog
from backend.menstrual_cycle import add_period_start
from backend.plan_validation import check_strength_workout
from backend.recovery_signals import save_daily_signals
from backend.workout_planner import STRENGTH_WORKOUT_JSON_SCHEMA
from tests.support.commands import command_exit_code
from tests.support.core_rows import new_user, strength_workout_row
from tests.support.fake_claude_client import FakeClient, sent_strength_request, use_claude_client
from tests.support.strength_replies import LIBRARY, OWNED, sample_strength_reply, strength_request
from tests.support.strength_sets import save_sets

SECRET_USER_ID = "4242-secret-user-id"
CREDS = {"CLAUDE_API_KEY": "sk-test", "SPEEDIANCE_EMAIL": "jas@example.com", "SPEEDIANCE_PASSWORD": "gm2-password"}


def _fake_speediance_cli(monkeypatch, tmp_path, exit_code=0):
    """A stand-in speediance-cli at the bundled path: keeps the plan file and its arguments, then prints a reply
    holding her user id (as the real tool does) and exits with `exit_code`. Returns the folder it writes to."""
    seen = tmp_path / "seen"
    seen.mkdir()
    tool = tmp_path / "speediance-cli"
    tool.write_text(f'#!/bin/sh\n/bin/cat "$2" > {seen}/plan.json\necho "$@" > {seen}/args.txt\n'
                    f'echo \'{{"user_id": "{SECRET_USER_ID}", "dry_run": true}}\'\nexit {exit_code}\n')
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tool)
    return seen


def _fake_coach(monkeypatch, database, replies):
    """A fake secret, `database` as the connection and a fake Claude giving `replies`. Returns the fake client."""
    client = FakeClient(texts=[json.dumps(reply) for reply in replies])
    use_claude_client(monkeypatch, client)
    monkeypatch.setattr(strength_generation, "get_secrets", lambda: dict(CREDS))
    monkeypatch.setattr(strength_generation, "connect", lambda secrets: database)
    return client


def test_command_prints_a_checked_leg_workout_eased_for_poor_recovery_and_passes_it_through_the_dry_run(
        backend_db, monkeypatch, capsys, tmp_path):
    database = backend_db[0]
    user_id = new_user(database)
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("Australia/Melbourne")).date()
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, now)
    # She has squatted 12 kg (a reading over the barbell's 40 kg cap is left out).
    database.execute(*strength_workout_row(user_id, None, day="2026-12-30", strength_id="done", status="completed"))
    save_sets(database, user_id, "done", "2026-12-30", [(1, 0, 202, "Barbell Back Squat", 10, 10, 12, 120),
                                                        (1, 1, 202, "Barbell Back Squat", 10, 10, 90, 900)])
    save_daily_signals(database, user_id, [{"date": (today - timedelta(days=back)).isoformat(), "rhr": 58,
                                            "load_ratio": 1.87} for back in range(-1, 7)], now)
    add_period_start(database, user_id, today - timedelta(days=1), now)

    # The coach's first reply uses an exercise off her shortlist; the retry is a valid, eased leg day.
    bad = sample_strength_reply(sets_per_exercise=2)
    bad["exercises"][1]["id"] = 999
    good = sample_strength_reply(sets_per_exercise=2)
    good["rationale"] = "Lighter today: load ratio 1.87 and resting HR 58."  # never printed
    client = _fake_coach(monkeypatch, database, [bad, good])
    seen = _fake_speediance_cli(monkeypatch, tmp_path)

    assert command_exit_code(strength_generation.main, ["--focus", "legs", "--speediance-dry-run"]) == 0

    # One request, plus one retry carrying what was wrong, under the strength coach's instructions and schema.
    assert len(client.calls) == 2
    request = client.calls[0]
    assert "<strength_request>" in request["system"]
    assert request["output_config"]["format"]["schema"] == STRENGTH_WORKOUT_JSON_SCHEMA
    assert "999" in client.calls[1]["messages"][-1]["content"]
    sent = sent_strength_request(request)
    assert sent["focus"] == "legs"
    assert "202 Barbell Back Squat" in sent["catalog"]
    assert sent["starting_weights_kg"]["barbell"] == 10 and sent["starting_weights_kg"]["bodyweight"] == 0
    assert sent["exercise_ceilings_kg"] == {"202": 13}, "what she lifted plus one step"
    assert sent["recovery"]["poor"] is True
    assert sent["ease_off"] is True, "poor recovery (and period days 1-2) ease the session off"
    assert "exercises_by_id" not in sent, "code-only keys stay out of the prompt"

    # The tool's dry run got the workout in its plan format, named so Cadence can find its own.
    assert "--dry-run" in (seen / "args.txt").read_text().split()
    assert json.loads((seen / "plan.json").read_text()) == {"name": "Cadence · Legs and glutes",
                                                           "exercises": good["exercises"]}

    out = capsys.readouterr().out
    assert "Cadence · Legs and glutes" in out
    assert "Barbell Back Squat" in out and "8" in out
    assert "accepted by speediance-cli dry run" in out
    # Never printed: the tool's output, the rest of her shortlist, the coach's rationale (it may quote her
    # recovery values), her recovery values or cycle.
    assert SECRET_USER_ID not in out
    assert "Dual-Handle Chest Press" not in out
    assert "1.87" not in out and "58" not in out and "Lighter today" not in out
    assert "period" not in out.lower() and "luteal" not in out.lower()


def test_command_asks_for_the_session_length_and_retries_a_workout_too_long_for_it(
        backend_db, monkeypatch, capsys):
    database = backend_db[0]
    refresh_exercise_catalog(database, new_user(database), LIBRARY, OWNED, datetime.now(timezone.utc))
    # 3 sets each is about 23 min by sets, reps and rest: too long for 20. 2 sets each (about 17 min) fits.
    client = _fake_coach(monkeypatch, database, [sample_strength_reply(sets_per_exercise=3),
                                                 sample_strength_reply(sets_per_exercise=2)])

    assert command_exit_code(strength_generation.main, ["--focus", "legs", "--minutes", "20"]) == 0

    sent = sent_strength_request(client.calls[0])
    assert sent["session_minutes"] == 20
    assert len(client.calls) == 2, "the too-long first workout is refused and retried"
    assert "20 min" in client.calls[1]["messages"][-1]["content"]
    assert "Cadence · Legs and glutes" in capsys.readouterr().out


def test_command_refuses_before_asking_the_coach_when_no_shortlist_is_saved(backend_db, monkeypatch, capsys):
    database = backend_db[0]
    new_user(database)
    client = _fake_coach(monkeypatch, database, [sample_strength_reply()])

    assert command_exit_code(strength_generation.main, ["--focus", "upper_core"]) == 1

    assert client.calls == []
    assert "python -m backend.exercise_catalog" in capsys.readouterr().err


# [A1] Each trigger eases the session on its own; an ordinary day with calm recovery doesn't.
EASE_OFF_CASES = {
    "ordinary_day": (False, 0.9, None, False),
    "asked_for": (True, 0.9, None, True),
    "poor_recovery_only": (False, 1.87, None, True),
    "her_period_day_2": (False, 0.9, 1, True),
    "her_period_due_in_2_days": (False, 0.9, 26, True),
    "mid_cycle": (False, 0.9, 10, False),
}


@pytest.mark.parametrize("asked, load_ratio, period_started_days_ago, eased", EASE_OFF_CASES.values(),
                         ids=EASE_OFF_CASES)
def test_the_session_is_eased_when_asked_on_poor_recovery_or_in_her_cycles_easy_window(
        backend_db, asked, load_ratio, period_started_days_ago, eased):
    database = backend_db[0]
    user_id = new_user(database)
    today, now = date(2026, 12, 4), datetime(2026, 12, 4, 9, tzinfo=timezone.utc)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, now)
    # She has squatted 12 kg (a reading over the barbell's 40 kg cap is left out).
    database.execute(*strength_workout_row(user_id, None, day="2026-12-30", strength_id="done", status="completed"))
    save_sets(database, user_id, "done", "2026-12-30", [(1, 0, 202, "Barbell Back Squat", 10, 10, 12, 120),
                                                        (1, 1, 202, "Barbell Back Squat", 10, 10, 90, 900)])
    save_daily_signals(database, user_id, [{"date": today.isoformat(), "load_ratio": load_ratio}], now)
    if period_started_days_ago is not None:
        add_period_start(database, user_id, today - timedelta(days=period_started_days_ago), now)

    request = strength_generation.build_strength_request(database, user_id, "legs", today, ease_off=asked)

    assert request["ease_off"] is eased
    # The checks hold her to it: three sets an exercise pass only on a day that isn't eased.
    assert (check_strength_workout(sample_strength_reply(sets_per_exercise=3), request) == []) is not eased


def test_command_prints_no_workout_and_exits_1_when_the_coach_fails_twice(backend_db, monkeypatch, capsys, tmp_path):
    # [A3]
    bad = sample_strength_reply()
    bad["exercises"][1]["id"] = 999
    database = backend_db[0]
    refresh_exercise_catalog(database, new_user(database), LIBRARY, OWNED, datetime.now(timezone.utc))
    client = _fake_coach(monkeypatch, database, [bad, bad])
    seen = _fake_speediance_cli(monkeypatch, tmp_path)

    assert command_exit_code(strength_generation.main, ["--focus", "legs", "--speediance-dry-run"]) == 1

    assert len(client.calls) == 2
    out = capsys.readouterr().out
    assert "No strength workout" in out and "999" in out
    assert "Cadence · " not in out
    assert not (seen / "args.txt").exists(), "a refused workout never reaches speediance-cli"


def test_command_prints_only_a_fixed_error_when_speediance_refuses_the_dry_run(
        backend_db, monkeypatch, capsys, tmp_path):
    # [A4]
    database = backend_db[0]
    refresh_exercise_catalog(database, new_user(database), LIBRARY, OWNED, datetime.now(timezone.utc))
    _fake_coach(monkeypatch, database, [sample_strength_reply()])
    _fake_speediance_cli(monkeypatch, tmp_path, exit_code=65)

    assert command_exit_code(strength_generation.main, ["--focus", "legs", "--speediance-dry-run"]) == 1

    captured = capsys.readouterr()
    assert "speediance-cli push failed (exit 65)" in captured.err
    assert "accepted by speediance-cli dry run" not in captured.out
    assert SECRET_USER_ID not in captured.out + captured.err


def test_generate_strength_workout_is_not_ok_after_two_replies_that_fail_the_checks():
    # Off her shortlist twice: one retry, then ok False with what was wrong and no workout.
    bad = sample_strength_reply()
    bad["exercises"][1]["id"] = 999
    client = FakeClient(texts=[json.dumps(bad), json.dumps(bad)])

    result = strength_generation.generate_strength_workout(CREDS, strength_request(), client)

    assert len(client.calls) == 2
    assert result["ok"] is False and "workout" not in result
    assert any("999" in problem for problem in result["problems"])
