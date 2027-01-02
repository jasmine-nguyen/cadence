"""What she lifted on the Gym Monster 2 in a Cadence strength session (`backend/strength_results.py`).

Seams: `save_strength_results(database, creds, user_id, today, dry_run, run)`,
`read_strength_results(database, workout_id)` and the command (`main`). Only the system boundaries are faked:
speediance-cli (a stand-in for subprocess.run, or a script at the tool's path), Speediance's own API (the opener),
the date and Turso (`backend_db`).
"""

import copy
import json
import urllib.error
import urllib.parse
from datetime import date, timedelta

import pytest

from backend import speediance_api, strength_results
from backend.strength_pushes import push_strength_workouts
from backend.strength_results import best_set, read_strength_results, save_strength_results
from tests.support.commands import command_exit_code
from tests.support.core_rows import seed_user_with_plan, strength_push_rows, strength_workout_row
from tests.support.fake_speediance_api import FakeSpeedianceApi, save_cli_session
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli, install_fake_tool, signed_out_tool
from tests.support.strength_replies import save_shortlist_and_strength_day, sample_strength_workout

TODAY = date(2026, 12, 5)
DAY = "2026-12-04"  # yesterday's leg day, sent to the GM2 the night before
TRAINING_ID = 7001
TOKEN = "session-token-1"


def _detail_of(training_id):
    return f"app/trainingInfo/cttTrainingInfoDetail/{training_id}"


DETAIL_PATH = _detail_of(TRAINING_ID)


def _set(target, done, weights, capacity, max_heart_rate=0):
    """One set of a session detail's `finishedReps`, with the rope and per-rep lists results never keep; a top heart
    rate of 0 is the machine's "no reading"."""
    detail = {"weights": weights, "speeds": [0.4] * len(weights), "powers": [55] * len(weights)} if weights else {}
    return {"targetCount": target, "finishedCount": done, "capacity": capacity, "maxHeartRate": max_heart_rate,
            "trainingInfoDetail": detail}


EXTRA_FIELDS = ("maxHeartRate", "forceControlScore", "bilateralBalanceScore", "amplitudeStableScore")


def _with_extras(detail, change):
    """The detail with `change(row, field)` made to each heart rate and form score it holds."""
    detail = copy.deepcopy(detail)
    for exercise in detail:
        if isinstance(exercise, dict):
            for row in [exercise, *exercise.get("finishedReps", [])]:
                for field in EXTRA_FIELDS:
                    if field in row:
                        change(row, field)
    return detail


def _without_extras(detail):
    """The detail with no heart rates or form scores (how a session saved before they were kept reads)."""
    return _with_extras(detail, lambda row, field: row.pop(field))


def _zeroed_extras(detail):
    """The detail with every heart rate and form score 0 (the machine's "not recorded")."""
    return _with_extras(detail, lambda row, field: row.update({field: 0}))


# Speediance's session detail for her leg day (sent as `sample_strength_workout(2)`): the bodyweight warm-up isn't
# counted; the squat's weight changes during both sets (the second is a tie); the deadlift's second set is skipped.
# The warm-up has no heart rate (0) and no form scores; the deadlift has no balance score (as on a rope exercise).
SESSION_DETAIL = [
    {"actionLibraryGroupId": 201, "actionLibraryName": "Jumping Jack", "totalCapacity": 0,
     "finishedReps": [_set(20, 0, [], 0)]},
    {"actionLibraryGroupId": 202, "actionLibraryName": "Barbell Back Squat", "totalCapacity": 166,
     "forceControlScore": 4, "bilateralBalanceScore": 5, "amplitudeStableScore": 3,
     "finishedReps": [_set(10, 10, [6, 6, 8, 8, 8, 8, 8, 8, 8, 8], 76, max_heart_rate=141.6),
                      _set(10, 10, [8, 8, 8, 8, 8, 10, 10, 10, 10, 10], 90, max_heart_rate=150.2)]},
    {"actionLibraryGroupId": 203, "actionLibraryName": "Single-Arm Romanian Deadlift", "totalCapacity": 30,
     "forceControlScore": 4, "amplitudeStableScore": 5,
     "finishedReps": [_set(10, 10, [3] * 10, 30, max_heart_rate=128.4), _set(10, 0, [], 0)]},
    "not an exercise",
]
DETAIL_REPLY = {"code": 0, "data": SESSION_DETAIL}
WHAT_SHE_LIFTED = {
    "minutes": 32,
    "volumeKg": 196,
    "calories": 210,
    "exercises": [
        {"id": 201, "title": "Jumping Jack", "scores": None,
         "sets": [{"targetReps": 20, "reps": None, "weightKg": 0, "maxHeartRate": None}]},
        {"id": 202, "title": "Barbell Back Squat", "scores": {"control": 4, "balance": 5, "steadiness": 3}, "sets": [
            {"targetReps": 10, "reps": 10, "weightKg": 8, "maxHeartRate": 142},
            {"targetReps": 10, "reps": 10, "weightKg": 8, "maxHeartRate": 150}]},
        {"id": 203, "title": "Single-Arm Romanian Deadlift",
         "scores": {"control": 4, "balance": None, "steadiness": 5}, "sets": [
            {"targetReps": 10, "reps": 10, "weightKg": 3, "maxHeartRate": 128},
            {"targetReps": 10, "reps": 0, "weightKg": 0, "maxHeartRate": None}]},
    ],
}
# Names, the session id, weights, heart rates and calories.
SECRETS = ("Squat", "Jumping", "Legs", str(TRAINING_ID), TOKEN, "166", "196", "141", "142", "150", "128", "210")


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


def _session_row(training_id, title, seconds, volume=0, calories=0):
    """One of `speediance-cli workouts --json`'s rows; its date is the machine's UTC one, a day behind."""
    return {"training_id": training_id, "title": title, "date": "2026-12-03", "duration_secs": seconds,
            "volume": volume, "calories": calories, "kind": "program"}


def _sessions(title, calories=210):
    """The tool's rows: a walk and her session called `title`."""
    return [_session_row(7000, "Morning walk", 900),
            _session_row(TRAINING_ID, title, 1920, volume=196, calories=calories)]


def _machine_listing(*rows):
    return FakeSpeedianceCli(stdout=json.dumps(rows, ensure_ascii=False))


def _machine(title=f"Cadence · {DAY} · Legs", calories=210):
    return _machine_listing(*_sessions(title, calories))


def _api(detail=None):
    return FakeSpeedianceApi({DETAIL_PATH: detail or DETAIL_REPLY})


def _save(monkeypatch, database, user_id, today, api, **kwargs):
    """One night's save, Speediance's own API answered by `api`."""
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", api)
    return save_strength_results(database, SPEEDIANCE_CREDS, user_id, today, **kwargs)


@pytest.mark.parametrize("status", ["planned", "completed"], ids=["still planned", "marked done by hand"])
def test_a_finished_sessions_sets_are_saved_once_whether_or_not_she_marked_the_day_done(
    backend_db, monkeypatch, tmp_path, capsys, status
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    database.execute("UPDATE workouts SET status = ? WHERE id = 'day'", (status,))
    machine, api = _machine(), _api()

    lines, saved_ids = _save(monkeypatch, database, user_id, TODAY, run=machine, api=api)
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED
    assert saved_ids == ["day"]  # the night's achievements step looks only at these
    [row] = database.execute("SELECT status FROM workouts WHERE id = 'day'")
    assert row["status"] == status  # results alone never mark a day done

    # The next night has nothing left to read: no login, no second copy.
    assert _save(monkeypatch, database, user_id, TODAY, run=machine, api=api).lines == []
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

    assert _save(monkeypatch, database, user_id, TODAY, dry_run=True, run=_machine(),
                 api=broken).lines == ["would read 1 strength session(s)"]
    assert broken.requests == []
    assert _save(monkeypatch, database, user_id, TODAY, run=_machine(), api=broken).lines == [
        "strength: results saved for 0 session(s)", "strength: results read failed for 1 (SpeedianceReadError)"]
    assert read_strength_results(database, "day") is None

    later = TODAY + timedelta(days=5)  # still within the week's reach
    assert _save(monkeypatch, database, user_id, later, run=_machine(), api=_api()).lines == [
        "strength: results saved for 1 session(s)"]
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


@pytest.mark.parametrize("title", [f"Cadence · {DAY} · Legs · v2", f"cadence · {DAY} · legs"],
                         ids=["another version's name", "another case"])
def test_only_a_session_with_the_exact_sent_name_is_read(backend_db, monkeypatch, tmp_path, title):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    api = _api()

    lines = _save(monkeypatch, database, user_id, TODAY, run=_machine(title), api=api).lines

    assert (lines, api.requests) == (["strength: results saved for 0 session(s)"], [])


def _run_command(monkeypatch, tmp_path, database, title, argv, api=None):
    """`python -m backend.strength_results` on TODAY, the tool listing her session called `title`, Speediance's own
    API answered by `api` (default: her session's detail); the exit code."""
    listing = json.dumps(_sessions(title), ensure_ascii=False)
    install_fake_tool(monkeypatch, tmp_path, script=f"cat <<'EOF'\n{listing}\nEOF\n")
    monkeypatch.setattr(speediance_api, "NO_REDIRECT_OPENER", api or _api())
    monkeypatch.setattr(strength_results, "local_today", lambda *_: TODAY)
    monkeypatch.setattr(strength_results, "get_secrets", dict)
    monkeypatch.setattr(strength_results, "connect", lambda secrets: database)
    monkeypatch.setattr(strength_results, "user_credentials", lambda *_: SPEEDIANCE_CREDS)
    return command_exit_code(strength_results.main, argv)


def test_the_backfill_fills_a_session_older_than_the_nights_week(backend_db, monkeypatch, tmp_path, capsys):
    database = backend_db[0]
    day = "2026-11-20"
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path, day=day)
    assert _save(monkeypatch, database, user_id, TODAY, api=_api()).lines == []  # out of reach

    code = _run_command(monkeypatch, tmp_path, database, f"Cadence · {day} · Legs", ["--backfill"])

    assert (code, capsys.readouterr().out) == (0, "strength: results saved for 1 session(s)\n")
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


def test_the_backfill_fills_calories_heart_rates_and_scores_once_on_a_session_saved_before_they_were_kept(
    backend_db, monkeypatch, tmp_path, capsys
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    # Saved by a night before calories, heart rates and scores were kept: its sets, with none of them.
    _save(monkeypatch, database, user_id, TODAY, run=_machine(),
          api=_api({"code": 0, "data": _without_extras(SESSION_DETAIL)}))
    database.execute("UPDATE workouts SET strength_calories = NULL, strength_extras_saved_at = NULL WHERE id = 'day'")
    assert _save(monkeypatch, database, user_id, TODAY, run=_machine(), api=_api()).lines == []  # never read again

    title = f"Cadence · {DAY} · Legs"
    code = _run_command(monkeypatch, tmp_path, database, title, ["--backfill"])
    first = capsys.readouterr().out
    assert code == 0
    assert "strength: details filled for 1 session(s)\n" in first
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED

    # A second run fills nothing, even with other numbers on the machine: nothing is added or changed twice.
    other = _api({"code": 0, "data": _zeroed_extras(SESSION_DETAIL)})
    assert _run_command(monkeypatch, tmp_path, database, title, ["--backfill"], api=other) == 0
    second = capsys.readouterr().out
    assert "details filled for 1" not in second
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED
    [count] = database.execute("SELECT COUNT(*) AS n FROM strength_sets WHERE workout_id = 'day'")
    assert count["n"] == 5

    for secret in SECRETS:
        assert secret not in first + second  # counts only: never a heart rate, score or calories


# [A1] A fill-in whose re-read fails or reads nothing marks nothing, so a later backfill still fills the day in, and
# the fill-in never rewrites the sets, reps and weights saved the first time.
def test_a_failed_or_empty_fill_in_leaves_the_day_to_fill_later_and_never_rewrites_its_sets(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    _save(monkeypatch, database, user_id, TODAY, run=_machine(),
          api=_api({"code": 0, "data": _without_extras(SESSION_DETAIL)}))
    database.execute("UPDATE workouts SET strength_calories = NULL, strength_extras_saved_at = NULL WHERE id = 'day'")
    saved_sets = read_strength_results(database, "day")

    refused = _api(urllib.error.HTTPError("https://x", 500, "her details", None, None))
    for api, failed in ((refused, ["strength: results read failed for 1 (SpeedianceReadError)"]),
                        (_api({"code": 0, "data": []}), [])):
        assert _save(monkeypatch, database, user_id, TODAY, run=_machine(), api=api, fill_extras=True).lines == [
            "strength: results saved for 0 session(s)", "strength: details filled for 0 session(s)", *failed]
        assert read_strength_results(database, "day") == saved_sets

    # The machine now reads other weights and reps: only the calories, heart rates and scores are filled in.
    reread = copy.deepcopy(SESSION_DETAIL)
    reread[1]["finishedReps"][0].update(finishedCount=6, trainingInfoDetail={"weights": [20] * 6})
    assert _save(monkeypatch, database, user_id, TODAY, run=_machine(), api=_api({"code": 0, "data": reread}),
                 fill_extras=True).lines == [
        "strength: results saved for 0 session(s)", "strength: details filled for 1 session(s)"]
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


def test_zero_calories_heart_rates_and_scores_are_saved_as_not_recorded(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)

    _save(monkeypatch, database, user_id, TODAY, run=_machine(calories=0),
          api=_api({"code": 0, "data": _zeroed_extras(SESSION_DETAIL)}))

    results = read_strength_results(database, "day")
    assert results["calories"] is None
    assert [exercise["scores"] for exercise in results["exercises"]] == [None, None, None]
    assert {one["maxHeartRate"] for exercise in results["exercises"] for one in exercise["sets"]} == {None}


def test_the_check_prints_field_names_counts_and_weight_ratios_only(backend_db, monkeypatch, tmp_path, capsys):
    database = backend_db[0]
    _a_sent_leg_day(database, monkeypatch, tmp_path)

    code = _run_command(monkeypatch, tmp_path, database, f"Cadence · {DAY} · Legs", ["--check", "--date", DAY])

    out = capsys.readouterr().out
    assert code == 0
    assert "list row fields: calories, date, duration_secs, kind, title, training_id, volume\n" in out
    assert "trainingInfoDetail fields: powers, speeds, weights\n" in out
    assert "exercises read: 3, sent: 4, ids matching a sent one: 3\n" in out
    assert "exercise 2: sets sent 2, read 2\n" in out
    assert "sets with fewer reps than the target: 2\nsets with 0 reps and no weights: 2\n" in out
    assert "read weight against sent: ≈ same 3\n" in out
    for secret in SECRETS:
        assert secret not in out
    assert read_strength_results(database, "day") is None  # a check saves nothing


# [A1] The parser: an exercise without `totalCapacity` counts its sets' volumes; a detail with no exercises (or none
# with an id) reads as no sets and no volume, so the save leaves the day to retry.
@pytest.mark.parametrize("detail, expected_volume, expected_sets", [
    ([{"actionLibraryGroupId": 202, "actionLibraryName": "Squat",
       "finishedReps": [_set(10, 10, [8] * 10, 80), _set(10, 8, [8] * 8, 64)]}], 144, 2),
    ([], None, 0),
    ({"not": "a list"}, None, 0),
], ids=["no totalCapacity", "no exercises", "not a list"])
def test_a_sessions_volume_falls_back_to_its_sets_and_an_empty_detail_reads_as_nothing(
    detail, expected_volume, expected_sets
):
    parsed = strength_results.sets_from_detail(detail, set())
    assert (len(parsed.sets), parsed.volume) == (expected_sets, expected_volume)


# [A2] A detail with nothing readable saves nothing (no length, no volume), and a later night saves it.
def test_a_session_detail_with_no_sets_saves_nothing_and_is_read_again_the_next_night(
    backend_db, monkeypatch, tmp_path
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)

    assert _save(monkeypatch, database, user_id, TODAY, run=_machine(), api=_api({"code": 0, "data": []})).lines == [
        "strength: results saved for 0 session(s)"]
    [row] = database.execute("SELECT actual_duration_seconds, strength_volume_raw FROM workouts WHERE id = 'day'")
    assert (row["actual_duration_seconds"], row["strength_volume_raw"]) == (None, None)

    assert _save(monkeypatch, database, user_id, TODAY + timedelta(days=1), run=_machine(),
                 api=_api()).lines == ["strength: results saved for 1 session(s)"]
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


# [A3] A failed session list (the tool exits non-zero) is one line with the error type, never raises, saves nothing.
def test_a_failed_session_list_is_one_line_and_saves_nothing(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    api = _api()

    lines = _save(monkeypatch, database, user_id, TODAY,
                  run=FakeSpeedianceCli(returncode=1, stdout="tool broke"), api=api).lines

    assert lines == ["strength: results read failed (SpeedianceCliError)"]
    assert (api.requests, read_strength_results(database, "day")) == ([], None)


def test_a_session_hidden_by_an_ended_speediance_sign_in_is_still_saved(backend_db, monkeypatch, tmp_path):
    # Speediance ended the saved sign-in (code 90): the tool lists nothing until it signs in again.
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    api = FakeSpeedianceApi({"app/v4/customTrainingTemplate/appPage": {"code": 90, "data": None},
                             DETAIL_PATH: DETAIL_REPLY})
    machine = signed_out_tool(SPEEDIANCE_CREDS, _sessions(f"Cadence · {DAY} · Legs"))

    assert _save(monkeypatch, database, user_id, TODAY, run=machine, api=api).lines == [
        "strength: results saved for 1 session(s)"]
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED


def _requested(api):
    return [urllib.parse.urlsplit(request.full_url).path.rsplit("/", 1)[1] for request in api.requests]


# [A4] Two sessions with the sent name (she started it twice): the longer one is read. With v1 and v2 of the day
# both on the machine, the newest version's session is read, even when the older one is longer.
def test_the_longest_session_with_the_newest_sent_name_is_read(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    v1 = f"Cadence · {DAY} · Legs"
    machine = _machine_listing(_session_row(7001, v1, 300), _session_row(7002, v1, 1920))
    api = FakeSpeedianceApi({_detail_of(7002): DETAIL_REPLY})
    assert _save(monkeypatch, database, user_id, TODAY, run=machine, api=api).lines == [
        "strength: results saved for 1 session(s)"]
    assert _requested(api) == ["7002"]

    # The same evening a changed workout went to the GM2 as v2.
    database.execute("DELETE FROM strength_sets")
    database.execute("UPDATE workouts SET steps_json = ? WHERE id = 'day'",
                     (json.dumps(sample_strength_workout(sets_per_exercise=3)),))
    push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, date.fromisoformat(DAY) - timedelta(days=1),
                           run=FakeSpeedianceCli(stdout="null"))
    [newest] = database.execute("SELECT name FROM strength_pushes WHERE version = 2 AND status = 'sent'")
    machine = _machine_listing(_session_row(7001, v1, 3000), _session_row(7003, newest["name"], 1500))
    api = FakeSpeedianceApi({_detail_of(7003): DETAIL_REPLY})
    _save(monkeypatch, database, user_id, TODAY, run=machine, api=api)
    assert _requested(api) == ["7003"]


OTHER_DAY = "2026-12-02"  # an earlier sent leg day of that week, read before DAY
OTHER_ID = 7009


def _a_second_sent_day(database, user_id):
    """Her earlier leg day on OTHER_DAY, sent too; speediance-cli listing both sessions."""
    [plan] = database.execute("SELECT plan_id FROM workouts WHERE id = 'day'")
    database.batch([strength_workout_row(user_id, plan["plan_id"], day=OTHER_DAY, strength_id="other",
                                         steps_json=json.dumps(sample_strength_workout(sets_per_exercise=2))),
                    *strength_push_rows(user_id, "other", OTHER_DAY)])
    return _machine_listing(*_sessions(f"Cadence · {DAY} · Legs"),
                            _session_row(OTHER_ID, f"Cadence · {OTHER_DAY} · Legs", 1800))


# [A5] One session's refused detail read leaves the other days' results saved; only the failed one is read again.
def test_one_sessions_failed_read_never_stops_another_days_save(backend_db, monkeypatch, tmp_path):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    machine = _a_second_sent_day(database, user_id)
    refused = urllib.error.HTTPError("https://x", 500, "her details", None, None)
    api = FakeSpeedianceApi({DETAIL_PATH: DETAIL_REPLY, _detail_of(OTHER_ID): refused})

    assert _save(monkeypatch, database, user_id, TODAY, run=machine, api=api) == (
        ["strength: results saved for 1 session(s)", "strength: results read failed for 1 (SpeedianceReadError)"],
        ["day"])
    assert read_strength_results(database, "day") == WHAT_SHE_LIFTED
    assert read_strength_results(database, "other") is None

    later = FakeSpeedianceApi({_detail_of(OTHER_ID): DETAIL_REPLY})
    _save(monkeypatch, database, user_id, TODAY, run=machine, api=later)
    assert _requested(later) == [str(OTHER_ID)]  # only the one still without results
    assert read_strength_results(database, "other") is not None


# The night's time stays bounded: once Speediance stops answering, or the step's budget is nearly used up, the
# sessions left wait for a later night (each detail read gets at most what's left).
@pytest.mark.parametrize("first_read, clock_after_list, lines", [
    (TimeoutError("slow"), 0, ["strength: results saved for 0 session(s)",
                              "strength: results read failed for 1 (SpeedianceUnreachableError)",
                              "strength: results left for a later night: 1"]),
    (DETAIL_REPLY, strength_results.RESULTS_BUDGET_S - strength_results.MIN_READ_S + 1,
     ["strength: results saved for 0 session(s)", "strength: results left for a later night: 2"]),
], ids=["Speediance stops answering", "the budget is used up"])
def test_the_nights_results_step_stops_reading_when_speediance_stops_answering_or_its_time_is_used_up(
    backend_db, monkeypatch, tmp_path, first_read, clock_after_list, lines
):
    database = backend_db[0]
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path)
    machine = _a_second_sent_day(database, user_id)
    api = FakeSpeedianceApi({_detail_of(OTHER_ID): first_read, DETAIL_PATH: DETAIL_REPLY})
    times = iter([0] + [clock_after_list] * 3)

    assert _save(monkeypatch, database, user_id, TODAY, run=machine, api=api, clock=lambda: next(times)).lines == lines
    assert len(api.requests) == (1 if clock_after_list == 0 else 0)
    assert read_strength_results(database, "day") is None  # read again on a later night


# [A6] The night's reach: a day sent 6 days ago is still read, one 7 days ago is left to the backfill; a skipped or
# replaced day is never read.
@pytest.mark.parametrize("days_back, status, read", [
    (6, "planned", True), (7, "planned", False), (1, "skipped", False), (1, "replaced", False),
], ids=["6 days back", "7 days back", "skipped", "replaced"])
def test_the_night_reads_sent_days_of_the_last_week_still_planned_or_done(
    backend_db, monkeypatch, tmp_path, days_back, status, read
):
    database = backend_db[0]
    day = (TODAY - timedelta(days=days_back)).isoformat()
    user_id = _a_sent_leg_day(database, monkeypatch, tmp_path, day=day)
    database.execute("UPDATE workouts SET status = ? WHERE id = 'day'", (status,))

    _save(monkeypatch, database, user_id, TODAY, run=_machine(f"Cadence · {day} · Legs"), api=_api())

    assert (read_strength_results(database, "day") is not None) == read


@pytest.mark.parametrize("sets, expected", [
    ([(10, 20), (8, 30), (12, 30)], (30, 12)),  # the heaviest, then the most reps at it
    ([(0, 40), (None, 35), (6, 25)], (25, 6)),  # 0 reps (not done) and NULL (not counted) are left out
    ([(None, 0), (0, 10)], None),
], ids=["heaviest then reps", "uncounted left out", "none left"])
def test_the_best_set_is_the_heaviest_done_then_the_most_reps_at_it(sets, expected):
    assert best_set([{"reps_done": reps, "weight_raw": weight} for reps, weight in sets]) == expected
