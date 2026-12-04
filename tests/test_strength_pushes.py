"""Sending tomorrow's strength workout to the Gym Monster 2 (`backend/strength_pushes.py`).

Seam: `push_strength_workouts(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db` runs it on both back ends).
"""

import json

import pytest
from datetime import date, datetime, timezone

from backend.exercise_catalog import refresh_exercise_catalog
from backend.strength_generation import to_speediance_plan
from backend.strength_pushes import StrengthPushError, push_name, push_strength_workouts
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


def _a_shortlisted_workout():
    return to_speediance_plan(sample_strength_reply())


def _her_plan_with_a_strength_day(database, day="2026-12-06", status="planned", plan_status="active", focus="legs"):
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", status=plan_status)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, datetime(2026, 12, 1, tzinfo=timezone.utc))
    database.execute(*strength_workout_row(user_id, plan_id, day=day, focus=focus, status=status,
                                           plan_json=json.dumps(_a_shortlisted_workout()), strength_id="day"))
    return user_id


@pytest.mark.parametrize("day, status, plan_status", [
    ("2026-12-05", "planned", "active"),
    ("2026-12-07", "planned", "active"),
    ("2026-12-06", "skipped", "active"),
    ("2026-12-06", "replaced", "active"),
    ("2026-12-06", "done", "active"),
    ("2026-12-06", "planned", "paused"),
    ("2026-12-06", "planned", "replaced"),
], ids=["today", "the day after tomorrow", "skipped", "replaced", "done", "plan paused", "old plan"])
def test_only_tomorrows_planned_day_on_her_active_plan_is_ever_sent(
    backend_db, monkeypatch, tmp_path, day, status, plan_status
):
    # [A1] [A2] [A3]
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=day, status=status, plan_status=plan_status)

    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, CREDS, user_id, TODAY, run=cli) == []
    assert push_strength_workouts(database, CREDS, user_id, TODAY, dry_run=True, run=cli) == []
    assert cli.calls == []
    assert _pushes(database, user_id) == []


def test_an_upper_core_day_is_named_for_its_focus():
    # [A5]
    assert [push_name(date(2026, 12, 6), "upper_core", version) for version in (1, 3)] == [
        "Cadence · 2026-12-06 · Upper/Core", "Cadence · 2026-12-06 · Upper/Core · v3"]


def test_the_same_workout_saved_with_other_spacing_or_key_order_is_not_sent_again(backend_db, monkeypatch, tmp_path):
    # [A6]
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)
    cli = FakeSpeedianceCli(stdout="null")
    push_strength_workouts(database, CREDS, user_id, TODAY, run=cli)

    reordered = {key: value for key, value in reversed(_a_shortlisted_workout().items())}
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE id = 'day'",
                     (json.dumps(reordered, indent=2, sort_keys=False),))
    assert push_strength_workouts(database, CREDS, user_id, TODAY, run=cli) == [f"strength: already sent {NAME}"]
    assert len(cli.calls) == 1


def test_a_practice_send_the_tool_refuses_is_only_a_line_and_records_nothing(backend_db, monkeypatch, tmp_path):
    # [A8]
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    lines = push_strength_workouts(database, CREDS, user_id, TODAY, dry_run=True, run=FakeSpeedianceCli(returncode=65))

    assert lines == ["strength: practice send failed: speediance-cli push failed (exit 65)"]
    assert _pushes(database, user_id) == []
