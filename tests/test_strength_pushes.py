"""Sending tomorrow's strength workout to the Gym Monster 2 (`backend/strength_pushes.py`).

Seams: `push_strength_workouts(database, creds, user_id, today, dry_run, run)` and
`mark_done_from_machine(database, creds, user_id, today, dry_run, run)`. Only the system boundaries are
faked: speediance-cli (a stand-in for subprocess.run) and Turso (`backend_db`).
"""

import json
import sqlite3
import subprocess
from datetime import date, datetime, timedelta

import pytest

from backend import speediance_api, speediance_client
from backend.coros_client import MELBOURNE
from backend.nightly_failure_reasons import Reason, alarm_message, reason_for
from backend.strength_pushes import StrengthPushError, mark_done_from_machine, push_name, push_strength_workouts
from tests.support.core_rows import paired_sends, plan_row, seed_user_with_plan, strength_workout_row
from tests.support.database import RacingDatabase
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli, install_fake_tool, signed_out_tool
from tests.support.strength_replies import save_shortlist_and_strength_day, sample_strength_workout

TODAY = date(2026, 12, 5)
NAME = "Cadence · 2026-12-06 · Legs"


def _pushes(database, user_id):
    """Her sends (date, name, version, status), the same in both tables."""
    return paired_sends(database, user_id, ("scheduled_date", "name", "version", "status"))


def _email_offers_a_rerun_tonight(error: StrengthPushError) -> bool:
    """Whether the failed night's email, sent at 22:30 that night, tells her a rerun can still send the workout."""
    _subject, body = alarm_message("ab12cd34", [reason_for(error, "strength push")], TODAY,
                                   datetime(2026, 12, 5, 22, 30, tzinfo=MELBOURNE))
    return "rerun after 22:00" in body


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
                                           steps_json=json.dumps(workout)))

    # A practice run builds it through the tool's dry run and records nothing.
    practice = FakeSpeedianceCli(stdout="{}", read_cwd=True)
    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=practice)
    assert len(practice.calls) == 1 and "--dry-run" in practice.calls[0][0]
    assert f"would send {NAME}" in lines
    assert _pushes(database, user_id) == []

    # The real night: one push of tomorrow's workout under its dated name, recorded as sent.
    cli = FakeSpeedianceCli(stdout="null", read_cwd=True)
    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 1 and "--dry-run" not in cli.calls[0][0]
    assert _sent_plan(cli) == [{"name": NAME, "exercises": workout["exercises"]}]
    assert f"sent {NAME}" in lines
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent")]

    # A rerun the same night sends nothing more: Speediance would make a second copy.
    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 1
    assert any("already sent" in line for line in lines)

    # The coach's workout for that day changed: the new one goes as v2 (the night's removal step takes the old one).
    changed = sample_strength_workout(sets_per_exercise=2)
    database.execute("UPDATE workouts SET steps_json = ? WHERE type = 'strength' AND id = 'tomorrow'", (json.dumps(changed),))
    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)
    assert len(cli.calls) == 2
    assert _sent_plan(cli)[1] == {"name": f"{NAME} · v2", "exercises": changed["exercises"]}
    assert lines == [f"sent {NAME} · v2"]
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent"), ("2026-12-06", f"{NAME} · v2", 2, "sent")]


def _off_shortlist_workout():
    workout = sample_strength_workout()
    workout["exercises"][0]["id"] = 999999  # not one of her exercises
    return json.dumps(workout)


def test_tomorrows_workout_is_not_sent_again_after_its_send_failed(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    save_shortlist_and_strength_day(database, user_id, plan_id, "2026-12-06")
    # Speediance refused it last night: it may exist anyway, so it's never sent blindly again
    with pytest.raises(StrengthPushError, match=r"^strength push failed \(exit 1\)$"):
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(returncode=1))

    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli) == [
        "strength: not sent again: earlier push failed"]
    assert cli.calls == []


# A gym day the plan build left without exercises (or with one off her shortlist) can't be sent: the night fails like
# a failed send, so the failure email says why and the days can be refilled. A practice run only says so.
# Filling the exercises then rerunning sends it; a workout off her shortlist needs a code fix, not a rerun
# (backend/README.md, "Strength day without exercises"), so its email mustn't offer one.
@pytest.mark.parametrize("plan_json, reason, kind, rerun_tonight", [
    (None, "no exercises for tomorrow", "no_exercises", True),
    (_off_shortlist_workout(), "an exercise isn't on the shortlist", "off_shortlist", False),
], ids=["no exercises", "an exercise off her shortlist"])
def test_tomorrows_workout_with_no_exercises_or_one_off_her_shortlist_fails_the_send_and_sends_nothing(
    backend_db, monkeypatch, tmp_path, plan_json, reason, kind, rerun_tonight
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    save_shortlist_and_strength_day(database, user_id, plan_id, "2026-12-06", steps_json=plan_json)
    cli = FakeSpeedianceCli(stdout="null")

    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=cli) == [
        f"strength: not sent: {reason}"]
    with pytest.raises(StrengthPushError, match=rf"^strength push failed \({reason}\)$") as error_info:
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)
    assert error_info.value.kind == kind
    assert _email_offers_a_rerun_tonight(error_info.value) is rerun_tonight
    assert cli.calls == []
    assert _pushes(database, user_id) == []


def _her_plan_and_strength_day(database, day="2026-12-06", status="planned", plan_status="active", focus="legs",
                               strength_id="day"):
    """Her (user id, plan id): a plan from Mon 30 Nov with one strength day and her shortlist."""
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", status=plan_status)
    save_shortlist_and_strength_day(database, user_id, plan_id, day, focus=focus, status=status,
                                    strength_id=strength_id)
    return user_id, plan_id


def _her_plan_with_a_strength_day(database, **kwargs):
    return _her_plan_and_strength_day(database, **kwargs)[0]


@pytest.mark.parametrize("day, status, plan_status", [
    ("2026-12-05", "planned", "active"),
    ("2026-12-07", "planned", "active"),
    ("2026-12-06", "skipped", "active"),
    ("2026-12-06", "replaced", "active"),
    ("2026-12-06", "completed", "active"),
    ("2026-12-06", "planned", "paused"),
    ("2026-12-06", "planned", "replaced"),
], ids=["today", "the day after tomorrow", "skipped", "replaced", "done", "plan paused", "old plan"])
def test_only_tomorrows_planned_day_on_her_active_plan_is_ever_sent(
    backend_db, monkeypatch, tmp_path, day, status, plan_status
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=day, status=status, plan_status=plan_status)

    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli) == []
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=cli) == []
    assert cli.calls == []
    assert _pushes(database, user_id) == []


def test_a_runs_only_plan_with_no_speediance_login_never_calls_the_tool_and_never_fails_the_night(
    backend_db, monkeypatch, tmp_path
):
    # No Gym Monster: no strength days and no SPEEDIANCE_* keys in her creds.
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, _ = seed_user_with_plan(database, {"day": "2026-12-06"}, start_date="2026-11-30")
    cli = FakeSpeedianceCli(stdout="null")

    assert push_strength_workouts(database, {}, user_id, TODAY, run=cli) == []
    assert mark_done_from_machine(database, {}, user_id, TODAY, run=cli) == []
    assert cli.calls == []


def test_an_upper_core_day_is_named_for_its_focus():
    assert [push_name(date(2026, 12, 6), "upper_core", version) for version in (1, 3)] == [
        "Cadence · 2026-12-06 · Upper-Core", "Cadence · 2026-12-06 · Upper-Core · v3"]


def test_the_same_workout_saved_with_other_spacing_or_key_order_is_not_sent_again(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)
    cli = FakeSpeedianceCli(stdout="null")
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    reordered = {key: value for key, value in reversed(sample_strength_workout().items())}
    database.execute("UPDATE workouts SET steps_json = ? WHERE type = 'strength' AND id = 'day'",
                     (json.dumps(reordered, indent=2, sort_keys=False),))
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli) == [f"strength: already sent {NAME}"]
    assert len(cli.calls) == 1


def test_a_practice_send_the_tool_refuses_is_only_a_line_and_records_nothing(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=FakeSpeedianceCli(returncode=65))

    assert lines == ["strength: practice send failed: speediance-cli push failed (exit 65)"]
    assert _pushes(database, user_id) == []


def _machine_sessions(*titles):
    """speediance-cli's `workouts --json` reply; its `date` is the Lambda's UTC day, so it's never trusted."""
    return json.dumps([{"training_id": 7000 + i, "title": title, "date": "2026-12-03", "duration_secs": 1800,
                        "calories": 150, "volume": 2000, "type": 1, "kind": "plan"} for i, title in enumerate(titles)])


@pytest.mark.parametrize("day, status, title, dry_run, returncode, expected", [
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", False, 0, "completed"),
    ("2026-12-05", "planned", "Cadence · 2026-12-05 · Legs", False, 0, "completed"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs · v2", False, 0, "planned"),
    ("2026-12-04", "planned", "cadence · 2026-12-04 · legs", False, 0, "planned"),
    ("2026-12-03", "planned", "Cadence · 2026-12-03 · Legs", False, 0, "planned"),
    ("2026-12-04", "skipped", "Cadence · 2026-12-04 · Legs", False, 0, "skipped"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", True, 0, "planned"),
    ("2026-12-04", "planned", "Cadence · 2026-12-04 · Legs", False, 1, "planned"),
], ids=["yesterday, exact name", "today, exact name", "another version's name", "different case",
        "two days back", "skipped day", "practice run", "machine read fails"])
def test_a_sent_strength_day_is_marked_done_only_when_the_machine_has_a_session_with_its_exact_name(
    backend_db, monkeypatch, tmp_path, day, status, title, dry_run, returncode, expected
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=day)
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date.fromisoformat(day) - timedelta(days=1),
                           run=FakeSpeedianceCli(stdout="null"))  # sent the night before her strength day
    database.execute("UPDATE workouts SET status = ? WHERE type = 'strength' AND id = 'day'", (status,))

    machine = FakeSpeedianceCli(returncode=returncode, stdout=_machine_sessions("Morning walk", title))
    lines = mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=dry_run, run=machine)

    [row] = database.execute("SELECT status FROM workouts WHERE type = 'strength' AND id = 'day'")
    assert row["status"] == expected
    assert not any(title in line or "Morning walk" in line for line in lines)  # session titles are never printed


@pytest.mark.parametrize("sent_for, send_fails, plan_status", [
    (None, False, "active"),
    ("2026-12-03", False, "active"),
    ("2026-12-04", True, "active"),
    ("2026-12-04", False, "paused"),
], ids=["nothing sent", "sent for two days back", "the send failed", "plan paused"])
def test_the_machine_is_never_read_without_a_successful_send_for_a_planned_day_today_or_yesterday(
    backend_db, monkeypatch, tmp_path, sent_for, send_fails, plan_status
):
    # Most nights skip the Speediance login.
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day=sent_for or "2026-12-04")
    if sent_for:
        send = FakeSpeedianceCli(returncode=1 if send_fails else 0, stdout="null")
        try:
            push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date.fromisoformat(sent_for) - timedelta(days=1), run=send)
        except StrengthPushError:
            pass
    database.execute("UPDATE plans SET status = ? WHERE user_id = ?", (plan_status, user_id))

    machine = FakeSpeedianceCli(stdout=_machine_sessions(f"Cadence · {sent_for or '2026-12-04'} · Legs"))
    assert mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine) == []
    assert machine.calls == []


def test_a_day_sent_twice_is_marked_done_once_by_either_name_and_the_count_says_so(backend_db, monkeypatch, tmp_path):
    # v1 and v2 both on the machine with a session each: still one day done.
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day="2026-12-05")
    the_night_before = date(2026, 12, 4)
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, the_night_before, run=FakeSpeedianceCli(stdout="null"))
    database.execute("UPDATE workouts SET steps_json = ? WHERE type = 'strength' AND id = 'day'",
                     (json.dumps(sample_strength_workout(sets_per_exercise=2)),))
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, the_night_before, run=FakeSpeedianceCli(stdout="null"))
    machine = FakeSpeedianceCli(stdout=_machine_sessions("Cadence · 2026-12-05 · Legs", "Cadence · 2026-12-05 · Legs · v2"))

    assert mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine) == [
        "strength: 1 marked done from the machine"]
    assert database.execute("SELECT status FROM workouts WHERE type = 'strength' AND id = 'day'")[0]["status"] == "completed"
    # Once done, the next read has nothing to look for and skips the login.
    assert mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine) == []
    assert len(machine.calls) == 1
    assert machine.calls[0][1]["timeout"] == 45  # the machine read fits the night's 900 s budget


def test_a_session_hidden_by_an_ended_speediance_sign_in_is_still_found_and_the_day_marked_done(
    backend_db, monkeypatch, tmp_path
):
    # Speediance ended the saved sign-in (code 90): the tool lists nothing until it signs in again.
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, "session-token-1", "4242-secret-user-id")
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", FakeSpeedianceApi(
        {"app/v4/customTrainingTemplate/appPage": {"code": 90, "data": None}}))
    user_id = _her_plan_with_a_strength_day(database, day="2026-12-05")
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date(2026, 12, 4), run=FakeSpeedianceCli(stdout="null"))
    machine = signed_out_tool(SPEEDIANCE_CREDS, json.loads(_machine_sessions("Cadence · 2026-12-05 · Legs")))

    assert mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine) == [
        "strength: 1 marked done from the machine"]
    assert machine.cache_at_each_run == [True, False]


@pytest.mark.parametrize("stdout", ["{not json", '{"title": "x"}', "[1, 2]"],
                         ids=["not json", "an object, not a list", "rows that aren't objects"])
def test_an_unreadable_machine_reply_marks_nothing_and_never_raises(backend_db, monkeypatch, tmp_path, stdout):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database, day="2026-12-05")
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date(2026, 12, 4), run=FakeSpeedianceCli(stdout="null"))

    lines = mark_done_from_machine(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(stdout=stdout))

    assert len(lines) == 1 and lines[0].startswith("strength: machine read failed (")
    assert database.execute("SELECT status FROM workouts WHERE type = 'strength' AND id = 'day'")[0]["status"] == "planned"


def test_the_send_is_recorded_before_speediance_is_called_so_a_crash_mid_send_never_sends_it_twice(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)
    seen_during_send = []
    cli = FakeSpeedianceCli(stdout="null", on_call=lambda: seen_during_send.append(_pushes(database, user_id)))

    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    assert seen_during_send == [[("2026-12-06", NAME, 1, "sending")]]
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent")]


# Its email offers a rerun tonight only where one can work: after reconnecting the login (2, 78). A usage error, a
# refused plan or a missing tool fails the same way again until a code fix (backend/README.md, step 2).
@pytest.mark.parametrize("returncode, rerun_tonight", [(2, True), (64, False), (65, False), (78, True), (None, False)],
                         ids=["login refused", "usage error", "plan refused", "config error", "tool not found"])
def test_a_send_the_tool_stopped_before_pushing_is_forgotten_so_a_rerun_the_same_night_sends_it(
    backend_db, monkeypatch, tmp_path, returncode, rerun_tonight
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)
    if returncode is None:  # no bundled tool and none on PATH
        monkeypatch.setattr(speediance_client, "SPEEDIANCE_CLI_PATH", tmp_path / "missing")
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    with pytest.raises(StrengthPushError, match=rf"^strength push failed \(exit {returncode or 127}\)$") as error_info:
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(returncode=returncode or 0))
    assert _email_offers_a_rerun_tonight(error_info.value) is rerun_tonight
    # Nothing reached the GM2, so the email never sends her to check the Speediance app for it.
    assert reason_for(error_info.value, "strength push")[0] is not Reason.STRENGTH_SEND_UNSURE
    assert _pushes(database, user_id) == []

    install_fake_tool(monkeypatch, tmp_path)
    # The next night only looks at the day after: the missed day is never sent again from then on.
    next_night = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY + timedelta(days=1), run=next_night) == []
    assert next_night.calls == []
    assert _pushes(database, user_id) == []

    # A rerun the same night (same Melbourne day) sends it.
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=FakeSpeedianceCli(stdout="null")) == [
        f"sent {NAME}"]
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "sent")]


def test_a_tool_that_cannot_start_is_forgotten_like_one_not_found_so_a_rerun_sends_it(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    def cannot_start(args, **kwargs):
        raise PermissionError("not executable")

    with pytest.raises(StrengthPushError, match=r"^strength push failed \(exit 127\)$"):
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cannot_start)
    assert _pushes(database, user_id) == []


def test_a_temp_folder_that_cannot_be_made_is_forgotten_like_a_tool_that_cannot_start(
    backend_db, monkeypatch, tmp_path
):
    # /tmp full or unwritable: the plan file never reached the tool, so the record mustn't stay `sending`.
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    def no_space(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(speediance_client.tempfile, "TemporaryDirectory", no_space)
    cli = FakeSpeedianceCli(stdout="null")

    with pytest.raises(StrengthPushError, match=r"^strength push failed \(exit 127\)$"):
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)
    assert cli.calls == []
    assert _pushes(database, user_id) == []


def _timing_out(args, **kwargs):
    raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))


@pytest.mark.parametrize("cli", [FakeSpeedianceCli(returncode=1), FakeSpeedianceCli(stdout="{not json"), _timing_out],
                         ids=["exit 1", "unreadable reply", "timed out"])
def test_a_send_that_may_have_reached_the_machine_stays_failed_and_is_never_sent_again(
    backend_db, monkeypatch, tmp_path, cli
):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    with pytest.raises(StrengthPushError) as error_info:
        push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    assert not _email_offers_a_rerun_tonight(error_info.value)  # it says check the Speediance app instead
    assert _pushes(database, user_id) == [("2026-12-06", NAME, 1, "failed")]
    retry = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=retry) == [
        "strength: not sent again: earlier push failed"]
    assert retry.calls == []


def test_a_workout_changed_back_is_sent_again_as_the_next_version_after_a_failed_send(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)
    first, second = sample_strength_workout(), sample_strength_workout(sets_per_exercise=2)

    def push_with(workout, cli):
        database.execute("UPDATE workouts SET steps_json = ? WHERE type = 'strength' AND id = 'day'", (json.dumps(workout),))
        return push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    cli = FakeSpeedianceCli(stdout="null")
    push_with(first, cli)
    push_with(second, cli)
    # Back to the first workout: the machine's latest copy is the second, so the first goes again as v3.
    assert push_with(first, cli) == [f"sent {NAME} · v3"]
    with pytest.raises(StrengthPushError):
        push_with(second, FakeSpeedianceCli(returncode=1))
    # The failed v4 may or may not be on the machine: it counts as a version all the same.
    assert push_with(first, cli) == [f"sent {NAME} · v5"]
    assert [(version, status) for _, _, version, status in _pushes(database, user_id)] == [
        (1, "sent"), (2, "sent"), (3, "sent"), (4, "failed"), (5, "sent")]


def test_a_failed_database_read_while_checking_the_machine_never_fails_the_night():
    class BrokenDatabase:
        def execute(self, *args):
            raise sqlite3.OperationalError("disk I/O error")

    machine = FakeSpeedianceCli(stdout="[]")
    assert mark_done_from_machine(BrokenDatabase(), SPEEDIANCE_CREDS, "jas", TODAY, run=machine) == [
        "strength: machine read failed (OperationalError)"]
    assert machine.calls == []


# Removing a plan she never trained on deletes its strength days and their send records, but the GM2 still holds what
# was sent. A new plan's strength day on that date must still see that send: the same workout is already there, and
# a changed one goes as the next version with the old one named for removal, never as a second v1 under the same name.
@pytest.mark.parametrize("changed", [False, True], ids=["same_workout", "changed_workout"])
def test_a_send_from_a_removed_plan_still_counts_for_a_new_plans_day_on_that_date(
        backend_db, monkeypatch, tmp_path, changed):
    from backend.plan_cleanup import remove_plan_statements

    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id, old_plan = _her_plan_and_strength_day(database, strength_id="old-day")
    cli = FakeSpeedianceCli(stdout="null", read_cwd=True)
    assert f"sent {NAME}" in push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    database.batch(remove_plan_statements(old_plan))
    new_plan = "new-plan"
    workout = sample_strength_workout(sets_per_exercise=2) if changed else sample_strength_workout()
    database.batch([
        plan_row(new_plan, user_id, start_date="2026-11-30"),
        strength_workout_row(user_id, new_plan, day="2026-12-06", steps_json=json.dumps(workout), strength_id="new-day"),
    ])
    lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, TODAY, run=cli)

    if changed:
        assert _sent_plan(cli)[1:] == [{"name": f"{NAME} · v2", "exercises": workout["exercises"]}]
        assert lines == [f"sent {NAME} · v2"]
    else:
        assert len(cli.calls) == 1  # never sent a second time: Speediance would make a second copy
        assert any("already sent" in line for line in lines)


# Two runs at once read the same version: whichever claims it in the send history first sends; the other writes no
# record and never sends.
def test_a_send_another_run_claimed_first_is_never_sent_twice(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    install_fake_tool(monkeypatch, tmp_path)
    user_id = _her_plan_with_a_strength_day(database)

    # The other run's claim lands just before this one's.
    rival = RacingDatabase(database, rival=(
        "INSERT INTO strength_push_history (id, user_id, scheduled_date, name, plan_hash, version, status,"
        " created_at) VALUES ('rival', ?, '2026-12-06', ?, 'hash', 1, 'sending', '')", (user_id, NAME)))
    cli = FakeSpeedianceCli(stdout="null")
    assert push_strength_workouts(rival, SPEEDIANCE_CREDS, user_id, TODAY, run=cli) == [
        f"strength: already sent {NAME}"]
    assert cli.calls == []
    assert database.execute("SELECT id FROM strength_pushes") == []
    assert [row["id"] for row in database.execute("SELECT id FROM strength_push_history")] == ["rival"]
