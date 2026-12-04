"""Sending tomorrow's strength workout to the Gym Monster 2 (`backend/strength_pushes.py`).

Seams: `push_strength_workouts(database, creds, user_id, today, dry_run, run)` and
`mark_done_from_machine(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db` runs it on both back ends).
"""

import json
from datetime import date, timedelta

import pytest

from backend.strength_pushes import StrengthPushError, mark_done_from_machine, push_name, push_strength_workouts
from tests.support.core_rows import seed_user_with_plan, strength_workout_row
from tests.support.fake_speediance_cli import FakeSpeedianceCli, install_fake_tool
from tests.support.strength_replies import save_shortlist_and_strength_day, sample_strength_workout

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
    workout = sample_strength_workout()
    save_shortlist_and_strength_day(database, user_id, plan_id, "2026-12-06", strength_id="tomorrow")
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-08",  # not tomorrow
                                           plan_json=json.dumps(workout)))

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
    changed = sample_strength_workout(sets_per_exercise=2)
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE id = 'tomorrow'", (json.dumps(changed),))
    lines = push_strength_workouts(database, CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 2
    assert _sent_plan(cli)[1] == {"name": f"{NAME} · v2", "exercises": changed["exercises"]}
    assert any(f"{NAME} needs removing in the Speediance app" in line for line in lines)
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent"), ("2026-12-06", f"{NAME} · v2", 2, "sent")]


def _off_shortlist_workout():
    workout = sample_strength_workout()
    workout["exercises"][0]["id"] = 999999  # not one of her exercises
    return json.dumps(workout)


@pytest.mark.parametrize("plan_json, earlier_push, line", [
    (None, None, "strength: no exercises yet for tomorrow, nothing sent"),
    (_off_shortlist_workout(), None, "strength: not sent: an exercise isn't on the shortlist"),
    (json.dumps(sample_strength_workout()), "failed", "strength: not sent again: earlier push failed"),
], ids=["no exercises yet", "an exercise off her shortlist", "an earlier send of it failed"])
def test_tomorrows_workout_is_not_sent_without_exercises_off_her_shortlist_or_after_a_failed_send(
    backend_db, monkeypatch, tmp_path, plan_json, earlier_push, line
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    save_shortlist_and_strength_day(database, user_id, plan_id, "2026-12-06", plan_json=plan_json)
    if earlier_push:  # Speediance refused it last night: it may exist anyway, so it's never sent blindly again
        with pytest.raises(StrengthPushError, match=r"^strength push failed \(exit 1\)$"):
            push_strength_workouts(database, CREDS, user_id, TODAY, run=FakeSpeedianceCli(returncode=1))

    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, CREDS, user_id, TODAY, run=cli) == [line]
    assert cli.calls == []


def _her_plan_with_a_strength_day(database, day="2026-12-06", status="planned", plan_status="active", focus="legs"):
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", status=plan_status)
    save_shortlist_and_strength_day(database, user_id, plan_id, day, focus=focus, status=status, strength_id="day")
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

    reordered = {key: value for key, value in reversed(sample_strength_workout().items())}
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


def _machine_sessions(*titles):
    """speediance-cli's `workouts --json` reply; its `date` is the Lambda's UTC day, so it's never trusted."""
    return json.dumps([{"training_id": 7000 + i, "title": title, "date": "2026-12-03", "duration_secs": 1800,
                        "calories": 150, "volume": 2000, "type": 1, "kind": "plan"} for i, title in enumerate(titles)])


@pytest.mark.parametrize("day, status, title, dry_run, returncode, expected", [
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", False, 0, "done"),
    ("2026-12-05", "planned", "Cadence · 2026-12-05 · Legs", False, 0, "done"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs · v2", False, 0, "planned"),
    ("2026-12-04", "planned", "cadence · 2026-12-04 · legs", False, 0, "planned"),
    ("2026-12-03", "planned", "Cadence · 2026-12-03 · Legs", False, 0, "planned"),
    ("2026-12-04", "skipped", "Cadence · 2026-12-04 · Legs", False, 0, "skipped"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", True, 0, "planned"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", False, 1, "planned"),
], ids=["yesterday, exact name", "today, exact name", "another version's name", "different case",
        "three days back", "skipped day", "practice run", "machine read fails"])
def test_a_sent_strength_day_is_marked_done_only_when_the_machine_has_a_session_with_its_exact_name(
    backend_db, monkeypatch, tmp_path, day, status, title, dry_run, returncode, expected
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=day)
    push_strength_workouts(database, CREDS, user_id, date.fromisoformat(day) - timedelta(days=1),
                           run=FakeSpeedianceCli(stdout="null"))  # sent the night before her strength day
    database.execute("UPDATE strength_workouts SET status = ? WHERE id = 'day'", (status,))

    machine = FakeSpeedianceCli(returncode=returncode, stdout=_machine_sessions("Morning walk", title))
    lines = mark_done_from_machine(database, CREDS, user_id, TODAY, dry_run=dry_run, run=machine)

    [row] = database.execute("SELECT status FROM strength_workouts WHERE id = 'day'")
    assert row["status"] == expected
    assert not any(title in line or "Morning walk" in line for line in lines)  # session titles are never printed


@pytest.mark.parametrize("sent_for, send_fails, plan_status", [
    (None, False, "active"),
    ("2026-12-03", False, "active"),
    ("2026-12-04", True, "active"),
    ("2026-12-04", False, "paused"),
], ids=["nothing sent", "sent for two days back", "the send failed", "plan paused"])
def test_the_machine_is_never_read_when_no_workout_was_sent_for_today_or_yesterday(
    backend_db, monkeypatch, tmp_path, sent_for, send_fails, plan_status
):
    # [A1] most nights skip the Speediance login
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=sent_for or "2026-12-04")
    if sent_for:
        send = FakeSpeedianceCli(returncode=1 if send_fails else 0, stdout="null")
        try:
            push_strength_workouts(database, CREDS, user_id, date.fromisoformat(sent_for) - timedelta(days=1), run=send)
        except StrengthPushError:
            pass
    database.execute("UPDATE plans SET status = ? WHERE user_id = ?", (plan_status, user_id))

    machine = FakeSpeedianceCli(stdout=_machine_sessions(f"Cadence · {sent_for} · Legs"))
    assert mark_done_from_machine(database, CREDS, user_id, TODAY, run=machine) == []
    assert machine.calls == []


def test_a_day_sent_twice_is_marked_done_once_by_either_name_and_the_count_says_so(backend_db, monkeypatch, tmp_path):
    # [A2] v1 and v2 both on the machine with a session each: still one day done
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day="2026-12-05")
    the_night_before = date(2026, 12, 4)
    push_strength_workouts(database, CREDS, user_id, the_night_before, run=FakeSpeedianceCli(stdout="null"))
    database.execute("UPDATE strength_workouts SET plan_json = ? WHERE id = 'day'",
                     (json.dumps(sample_strength_workout(sets_per_exercise=2)),))
    push_strength_workouts(database, CREDS, user_id, the_night_before, run=FakeSpeedianceCli(stdout="null"))
    machine = FakeSpeedianceCli(stdout=_machine_sessions("Cadence · 2026-12-05 · Legs", "Cadence · 2026-12-05 · Legs · v2"))

    assert mark_done_from_machine(database, CREDS, user_id, TODAY, run=machine) == [
        "strength: 1 marked done from the machine"]
    assert database.execute("SELECT status FROM strength_workouts WHERE id = 'day'")[0]["status"] == "done"
    # Once done, the next read has nothing to look for and skips the login.
    assert mark_done_from_machine(database, CREDS, user_id, TODAY, run=machine) == []
    assert len(machine.calls) == 1


@pytest.mark.parametrize("stdout", ["{not json", '{"title": "x"}', "[1, 2]"],
                         ids=["not json", "an object, not a list", "rows that aren't objects"])
def test_an_unreadable_machine_reply_marks_nothing_and_never_raises(backend_db, monkeypatch, tmp_path, stdout):
    # [A3]
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day="2026-12-05")
    push_strength_workouts(database, CREDS, user_id, date(2026, 12, 4), run=FakeSpeedianceCli(stdout="null"))

    lines = mark_done_from_machine(database, CREDS, user_id, TODAY, run=FakeSpeedianceCli(stdout=stdout))

    assert len(lines) == 1 and lines[0].startswith("strength: machine read failed (")
    assert database.execute("SELECT status FROM strength_workouts WHERE id = 'day'")[0]["status"] == "planned"
