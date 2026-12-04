"""The strength coach command (`backend/strength_generation.py`): builds a request from her saved shortlist,
recovery and cycle, asks Claude for one GM2 workout, checks it (one retry), prints it in speediance-cli's plan
format and can pass it through the tool's dry run. Nothing is saved or sent to the machine.

Seam: `main(argv)`, with a fake database, secret, Claude client and speediance-cli.
"""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from backend import speediance_client, strength_generation
from backend.exercise_catalog import refresh_exercise_catalog
from backend.menstrual_cycle import add_period_start
from backend.recovery_signals import save_daily_signals
from backend.workout_planner import STRENGTH_WORKOUT_JSON_SCHEMA
from backend.workout_planners import claude
from tests.support.core_rows import new_user
from tests.support.fake_claude_client import FakeClient, tagged_block
from tests.support.strength_replies import LIBRARY, OWNED, sample_strength_reply

SECRET_USER_ID = "4242-secret-user-id"
CREDS = {"CLAUDE_API_KEY": "sk-test", "SPEEDIANCE_EMAIL": "jas@example.com", "SPEEDIANCE_PASSWORD": "gm2-password"}


def _fake_speediance_cli(monkeypatch, tmp_path):
    """A stand-in speediance-cli at the bundled path: keeps the plan file and its arguments, then prints a reply
    holding her user id (as the real tool does). Returns the folder it writes to."""
    seen = tmp_path / "seen"
    seen.mkdir()
    tool = tmp_path / "speediance-cli"
    tool.write_text(f'#!/bin/sh\n/bin/cat "$2" > {seen}/plan.json\necho "$@" > {seen}/args.txt\n'
                    f'echo \'{{"user_id": "{SECRET_USER_ID}", "dry_run": true}}\'\n')
    tool.chmod(0o755)
    monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tool)
    return seen


def _exit_code(argv):
    try:
        return strength_generation.main(argv) or 0
    except SystemExit as stop:
        return stop.code or 0


def test_command_prints_a_checked_leg_workout_eased_for_poor_recovery_and_passes_it_through_the_dry_run(
        backend_db, monkeypatch, capsys, tmp_path):
    database = backend_db[0]
    user_id = new_user(database)
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("Australia/Melbourne")).date()
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, now)
    save_daily_signals(database, user_id, [{"date": (today - timedelta(days=back)).isoformat(), "rhr": 58,
                                            "load_ratio": 1.87} for back in range(-1, 7)], now)
    add_period_start(database, user_id, today - timedelta(days=1), now)

    # The coach's first reply uses an exercise off her shortlist; the retry is a valid, eased leg day.
    bad = sample_strength_reply(sets_per_exercise=2)
    bad["exercises"][1]["id"] = 999
    good = sample_strength_reply(sets_per_exercise=2)
    client = FakeClient(texts=[json.dumps(bad), json.dumps(good)])
    monkeypatch.setattr(claude, "make_client", lambda api_key: client)
    monkeypatch.setattr(strength_generation, "get_secrets", lambda: dict(CREDS))
    monkeypatch.setattr(strength_generation, "connect", lambda secrets: database)
    seen = _fake_speediance_cli(monkeypatch, tmp_path)

    assert _exit_code(["--focus", "legs", "--speediance-dry-run"]) == 0

    # One request, plus one retry carrying what was wrong, under the strength coach's instructions and schema.
    assert len(client.calls) == 2
    request = client.calls[0]
    assert "<strength_request>" in request["system"]
    assert request["output_config"]["format"]["schema"] == STRENGTH_WORKOUT_JSON_SCHEMA
    assert "999" in client.calls[1]["messages"][-1]["content"]
    sent = json.loads(tagged_block(request["messages"][0]["content"], "strength_request"))
    assert sent["focus"] == "legs"
    assert "202 Barbell Back Squat" in sent["catalog"]
    assert sent["starting_weights_kg"]["barbell"] == 10 and sent["starting_weights_kg"]["bodyweight"] == 0
    assert sent["recovery"]["poor"] is True
    assert sent["ease_off"] is True, "poor recovery (and period days 1-2) ease the session off"
    assert "exercise_ids" not in sent and "exercises_by_id" not in sent, "code-only keys stay out of the prompt"

    # The tool's dry run got the workout in its plan format, named so Cadence can find its own.
    assert "--dry-run" in (seen / "args.txt").read_text().split()
    assert json.loads((seen / "plan.json").read_text()) == {"name": "Cadence · Legs and glutes",
                                                           "exercises": good["exercises"]}

    out = capsys.readouterr().out
    assert "Cadence · Legs and glutes" in out
    assert "Barbell Back Squat" in out and "8" in out
    assert "accepted by speediance-cli dry run" in out
    # Never printed: the tool's output, the rest of her shortlist, her recovery values or cycle.
    assert SECRET_USER_ID not in out
    assert "Dual-Handle Chest Press" not in out
    assert "1.87" not in out and "58" not in out
    assert "period" not in out.lower() and "luteal" not in out.lower()


def test_command_refuses_before_asking_the_coach_when_no_shortlist_is_saved(backend_db, monkeypatch, capsys):
    database = backend_db[0]
    new_user(database)
    client = FakeClient(text=json.dumps(sample_strength_reply()))
    monkeypatch.setattr(claude, "make_client", lambda api_key: client)
    monkeypatch.setattr(strength_generation, "get_secrets", lambda: dict(CREDS))
    monkeypatch.setattr(strength_generation, "connect", lambda secrets: database)

    assert _exit_code(["--focus", "upper_core"]) == 1

    assert client.calls == []
    assert "python -m backend.exercise_catalog" in capsys.readouterr().err
