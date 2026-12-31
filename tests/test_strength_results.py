"""What she lifted on the Gym Monster 2 in a Cadence strength session (`backend/strength_results.py`).

Seams: `save_strength_results(database, creds, user_id, today, dry_run, run, opener)`,
`read_strength_results(database, workout_id)` and the command (`main`). Only the system boundaries are faked:
speediance-cli (a stand-in for subprocess.run, or a script at the tool's path), Speediance's own API (the opener),
the date and Turso (`backend_db`).
"""

import json
import urllib.error
from datetime import date, timedelta

import pytest

from backend import speediance_api, strength_results
from backend.strength_pushes import push_strength_workouts
from backend.strength_results import read_strength_results, save_strength_results
from tests.support.commands import command_exit_code
from tests.support.core_rows import seed_user_with_plan
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli, install_fake_tool
from tests.support.strength_replies import save_shortlist_and_strength_day, sample_strength_workout

TODAY = date(2026, 12, 5)
DAY = "2026-12-04"  # yesterday's leg day, sent to the GM2 the night before
TRAINING_ID = 7001
TOKEN = "session-token-1"
DETAIL_PATH = f"app/trainingInfo/cttTrainingInfoDetail/{TRAINING_ID}"


def _set(target, done, weights, capacity):
    """One set of a session detail's `finishedReps`, with the rope and per-rep lists results never keep."""
    detail = {"weights": weights, "speeds": [0.4] * len(weights), "powers": [55] * len(weights)} if weights else {}
    return {"targetCount": target, "finishedCount": done, "capacity": capacity, "trainingInfoDetail": detail}


# Speediance's session detail for her leg day (sent as `sample_strength_workout(2)`): the bodyweight warm-up isn't
# counted; the squat's weight changes during both sets (the second is a tie); the deadlift's second set is skipped.
SESSION_DETAIL = [
    {"actionLibraryGroupId": 201, "actionLibraryName": "Jumping Jack", "totalCapacity": 0,
     "finishedReps": [_set(20, 0, [], 0)]},
    {"actionLibraryGroupId": 202, "actionLibraryName": "Barbell Back Squat", "totalCapacity": 166,
     "finishedReps": [_set(10, 10, [6, 6, 8, 8, 8, 8, 8, 8, 8, 8], 76),
                      _set(10, 10, [8, 8, 8, 8, 8, 10, 10, 10, 10, 10], 90)]},
    {"actionLibraryGroupId": 203, "actionLibraryName": "Single-Arm Romanian Deadlift", "totalCapacity": 30,
     "finishedReps": [_set(10, 10, [3] * 10, 30), _set(10, 0, [], 0)]},
    "not an exercise",
]
WHAT_SHE_LIFTED = {
    "minutes": 32,
    "volumeKg": 196,
    "exercises": [
        {"id": 201, "title": "Jumping Jack", "sets": [{"targetReps": 20, "reps": None, "weightKg": 0}]},
        {"id": 202, "title": "Barbell Back Squat", "sets": [
            {"targetReps": 10, "reps": 10, "weightKg": 8}, {"targetReps": 10, "reps": 10, "weightKg": 8}]},
        {"id": 203, "title": "Single-Arm Romanian Deadlift", "sets": [
            {"targetReps": 10, "reps": 10, "weightKg": 3}, {"targetReps": 10, "reps": 0, "weightKg": 0}]},
    ],
}
SECRETS = ("Squat", "Jumping", "Legs", str(TRAINING_ID), TOKEN, "166", "196")  # names, the session id, weights


def _a_sent_leg_day(database, monkeypatch, tmp_path, day=DAY):
    """Her leg day on `day` (2 sets an exercise), sent to the GM2 the night before, and the session speediance-cli
    left in its token cache; her user id."""
    install_fake_tool(monkeypatch, tmp_path)
    monkeypatch.setenv("SPEEDIANCE_TOKEN_CACHE", str(tmp_path / "token.json"))
    save_cli_session(SPEEDIANCE_CREDS, TOKEN, "4242-secret-user-id")
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-16")
    save_shortlist_and_strength_day(database, user_id, plan_id, day, strength_id="day",
                                    steps_json=json.dumps(sample_strength_workout(sets_per_exercise=2)))
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date.fromisoformat(day) - timedelta(days=1),
                           run=FakeSpeedianceCli(stdout="null"))
    return user_id


def _sessions(title):
    """`speediance-cli workouts --json`'s rows: a walk and her session called `title`."""
    return json.dumps([
        {"training_id": 7000, "title": "Morning walk", "date": "2026-12-03", "duration_secs": 900, "volume": 0,
         "kind": "program"},
        {"training_id": TRAINING_ID, "title": title, "date": "2026-12-03", "duration_secs": 1920,
         "volume": 196, "kind": "program"},
    ], ensure_ascii=False)


def _machine(title=f"Cadence · {DAY} · Legs"):
    return FakeSpeedianceCli(stdout=_sessions(title))


def _api(detail=None):
    return FakeSpeedianceApi({DETAIL_PATH: detail or {"code": 0, "data": SESSION_DETAIL}})


@pytest.mark.parametrize("status", ["planned", "completed"], ids=["still planned", "marked done by hand"])
def test_a_finished_sessions_sets_are_saved_once_whether_or_not_she_marked_the_day_done(
    backend_db, monkeypatch, tmp_path, capsys, status
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    database.execute("UPDATE workouts SET status = ? WHERE id = 'day'", (status,))
    machine, api = _machine(), _api()

    lines = save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine, opener=api)
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED
    [row] = database.execute("SELECT status FROM workouts WHERE id = 'day'")
    assert row["status"] == status  # results alone never mark a day done

    # The next night has nothing left to read: no login, no second copy.
    assert save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, run=machine, opener=api) == []
    assert (len(machine.calls), len(api.requests)) == (1, 1)
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED

    printed = "\n".join(lines) + capsys.readouterr().out
    for secret in SECRETS:
        assert secret not in printed  # never a name, session id or weight


def test_a_failed_read_saves_nothing_and_a_later_night_saves_it_while_practice_reads_no_detail(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    broken = _api(urllib.error.HTTPError("https://x", 500, "her details", None, None))

    assert save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, dry_run=True, run=_machine(),
                                 opener=broken) == ["would read 1 strength session(s)"]
    assert broken.requests == []
    assert save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, run=_machine(), opener=broken) == [
        "strength: results saved for 0 session(s)", "strength: results read failed for 1 (SpeedianceReadError)"]
    assert read_strength_results(database, "day") is None

    later = TODAY + timedelta(days=5)  # still within the week's reach
    assert save_strength_results(database, SPEEDIANCE_CREDS, user_id, later, run=_machine(), opener=_api()) == [
        "strength: results saved for 1 session(s)"]
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


@pytest.mark.parametrize("title", [f"Cadence · {DAY} · Legs · v2", f"cadence · {DAY} · legs"],
                         ids=["another version's name", "another case"])
def test_only_a_session_with_the_exact_sent_name_is_read(backend_db, monkeypatch, tmp_path, title):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    api = _api()

    lines = save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, run=_machine(title), opener=api)

    assert (lines, api.requests) == (["strength: results saved for 0 session(s)"], [])


def _run_command(monkeypatch, tmp_path, database, title, argv):
    """`python -m backend.strength_results` on TODAY, the tool listing her session called `title`; the exit code."""
    install_fake_tool(monkeypatch, tmp_path, script=f"cat <<'EOF'\n{_sessions(title)}\nEOF\n")
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", _api())
    monkeypatch.setattr(strength_results, "local_today", lambda *_: TODAY)
    monkeypatch.setattr(strength_results, "get_secrets", dict)
    monkeypatch.setattr(strength_results, "connect", lambda secrets: database)
    monkeypatch.setattr(strength_results, "user_credentials", lambda *_: SPEEDIANCE_CREDS)
    return command_exit_code(strength_results.main, argv)


def test_the_backfill_fills_a_session_older_than_the_nights_week(backend_db, monkeypatch, tmp_path, capsys):
    database = backend_db[0]
    day = "2026-11-20"
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path, day=day)
    assert save_strength_results(database, SPEEDIANCE_CREDS, user_id, TODAY, opener=_api()) == []  # out of reach

    code = _run_command(monkeypatch, tmp_path, database, f"Cadence · {day} · Legs", ["--backfill"])

    assert (code, capsys.readouterr().out) == (0, "strength: results saved for 1 session(s)\n")
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


def test_the_check_prints_field_names_counts_and_weight_ratios_only(backend_db, monkeypatch, tmp_path, capsys):
    database = backend_db[0]
    _a_sent_leg_day(database, monkeypatch, tmp_path)

    code = _run_command(monkeypatch, tmp_path, database, f"Cadence · {DAY} · Legs", ["--check", "--date", DAY])

    out = capsys.readouterr().out
    assert code == 0
    assert "list row fields: date, duration_secs, kind, title, training_id, volume\n" in out
    assert "trainingInfoDetail fields: powers, speeds, weights\n" in out
    assert "exercises read: 3, sent: 4, ids matching a sent one: 3\n" in out
    assert "exercise 2: sets sent 2, read 2\n" in out
    assert "sets with fewer reps than the target: 2\nsets with 0 reps and no weights: 2\n" in out
    assert "read weight against sent: ≈ same 3\n" in out
    for secret in SECRETS:
        assert secret not in out
    assert read_strength_results(database, "day") is None  # a check saves nothing
