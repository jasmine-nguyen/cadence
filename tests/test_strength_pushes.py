"""Sending tomorrow's strength workout to the Gym Monster 2 (`backend/strength_pushes.py`).

Seam: `push_strength_workouts(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db` runs it on both back ends).
"""

import json

import pytest
from datetime import date, datetime, timezone

from backend.exercise_catalog import refresh_exercise_catalog
from backend.strength_generation import to_speediance_plan
from backend.strength_pushes import StrengthPushError, push_strength_workouts
from tests.support.core_rows import seed_user_with_plan, strength_workout_row
from tests.support.fake_speediance_cli import FakeSpeedianceCli, install_fake_tool
from tests.support.strength_replies import LIBRARY, OWNED, sample_strength_reply

TODAY = date(2026, 12, 5)
CREDS = {"SPEEDIANCE_EMAIL": "jas@example.com", "SPEEDIANCE_PASSWORD": "gm2-password"}
NAME = "Cadence · 2026-12-06 · Legs"


def _pushes(database, user_id):
    return [(row["scheduled_date"], row["name"], row["version"], row["status"]) for row in database.execute(
        "SELECT scheduled_date, name, version, status FROM strength_pushes WHERE user_id = ? ORDER BY version",
        (user_id,))]


def _sent_plan(cli):
    """The plan file each call handed to speediance-cli."""
    return [json.loads(files["plan.json"]) for files in cli.files_in_cwd]


def test_tomorrows_workout_is_sent_once_with_its_date_and_focus_and_a_changed_workout_is_sent_as_v2(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime(2026, 12, 1, tzinfo=timezone.utc))
    workout = to_speediance_plan(sample_strength_reply())
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-06", plan_json=json.dumps(workout), strength_id="tomorrow"),
        strength_workout_row(user_id, plan_id, day="2026-12-08", plan_json=json.dumps(workout)),  # not tomorrow
    ])

    # A practice run builds it through the tool's dry run and records nothing.
    practice = FakeSpeedianceCli(stdout="{}", read_cwd=True)
    lines = push_strength_workouts(database, CREDS, user_id, TODAY, dry_run=True, run=practice)
    assert len(practice.calls) == 1 and "--dry-run" in practice.calls[0][0]
    assert f"would send {NAME}" in lines
    assert _pushes(database, user_id) == []

    # The real night: one push of tomorrow's workout under its dated name, recorded as sent.
    cli = FakeSpeedianceCli(stdout="null", read_cwd=True)
    lines = push_strength_workouts(database, CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 1 and "--dry-run" not in cli.calls[0][0]
    assert _sent_plan(cli) == [{"name": NAME, "exercises": workout["exercises"]}]
    assert f"sent {NAME}" in lines
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent")]

    # A rerun the same night sends nothing more: Speediance would make a second copy.
    lines = push_strength_workouts(database, CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 1
    assert any("already sent" in line for line in lines)

    # The coach's workout for that day changed: the new one goes as v2 and the old one is named for removal.
    changed = to_speediance_plan(sample_strength_reply(sets_per_exercise=2))
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE id = 'tomorrow'", (json.dumps(changed),))
    lines = push_strength_workouts(database, CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 2
    assert _sent_plan(cli)[1] == {"name": f"{NAME} · v2", "exercises": changed["exercises"]}
    assert any(f"{NAME} needs removing in the Speediance app" in line for line in lines)
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent"), ("2026-12-06", f"{NAME} · v2", 2, "sent")]


def _off_shortlist_workout():
    workout = to_speediance_plan(sample_strength_reply())
    workout["exercises"][0]["id"] = 999999  # not one of her exercises
    return json.dumps(workout)


@pytest.mark.parametrize("plan_json, earlier_push, line", [
    (None, None, "strength: no exercises yet for tomorrow, nothing sent"),
    (_off_shortlist_workout(), None, "strength: not sent: an exercise isn't on the shortlist"),
    (json.dumps(to_speediance_plan(sample_strength_reply())), "failed", "strength: not sent again: earlier push failed"),
], ids=["no exercises yet", "an exercise off her shortlist", "an earlier send of it failed"])
def test_tomorrows_workout_is_not_sent_without_exercises_off_her_shortlist_or_after_a_failed_send(
    backend_db, monkeypatch, tmp_path, plan_json, earlier_push, line
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime(2026, 12, 1, tzinfo=timezone.utc))
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-06", plan_json=plan_json))
    if earlier_push:  # Speediance refused it last night: it may exist anyway, so it's never sent blindly again
        with pytest.raises(StrengthPushError, match=r"^strength push failed \(exit 1\)$"):
            push_strength_workouts(database, CREDS, user_id, TODAY, run=FakeSpeedianceCli(returncode=1))

    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, CREDS, user_id, TODAY, run=cli) == [line]
    assert cli.calls == []
