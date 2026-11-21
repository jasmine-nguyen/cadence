"""The Lambda entry point (`backend/handler.py`): one invocation is one nightly run.

Seam: `handler(event, context)`. Only the system boundaries are faked: Secrets Manager
(`fake_secrets_manager`), the database (`backend_db`) and the nightly comparison itself.
"""

import json

import pytest

from backend import db, nightly
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support import fake_secrets_manager
from tests.support.core_rows import new_id, user_row
from tests.support.fake_coros_api import COROS_CREDS


def test_each_invocation_re_reads_the_secret_and_a_failed_run_raises_a_fixed_error(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    runs = []

    def fake_run_nightly(database, creds, uid, today):
        runs.append(uid)
        return nightly.NightlyResult(DayComparison([], []), False, None)

    monkeypatch.setattr(nightly, "run_nightly", fake_run_nightly)

    leftover_password = "old-secret-pw-not-in-coros"
    calls = fake_secrets_manager.install(monkeypatch, response=[
        {"SecretString": json.dumps(COROS_CREDS)},
        {"SecretString": json.dumps(COROS_CREDS)},
        # The password was removed from the secret: the next run must see that, not a cached copy.
        {"SecretString": json.dumps({"COROS_EMAIL": COROS_CREDS["COROS_EMAIL"], "TURSO_AUTH_TOKEN": leftover_password})},
    ])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert len(calls) == 2
    assert runs == [user_id, user_id]

    with pytest.raises(RuntimeError) as error_info:
        handler({}, None)

    out, err = capsys.readouterr()
    assert len(calls) == 3
    assert str(error_info.value) == "nightly run failed"
    assert err.strip().splitlines() == ["error: run_nightly: COROS credentials missing", "nightly run: failed"]
    shown = out + err + str(error_info.value)
    for value in (COROS_CREDS["COROS_EMAIL"], COROS_CREDS["COROS_PASSWORD"], leftover_password):
        assert value not in shown


def test_a_successful_run_logs_one_ok_line_with_counts_and_the_planner_decision(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    database.batch([user_row(new_id())])
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    comparison = DayComparison(
        [
            WorkoutOutcome("w1", "Tempo sandwich", "completed", "a1", 40, 41, None),
            WorkoutOutcome("w2", "Hill repeats", "partial", "a2", 50, 22, None),
            WorkoutOutcome("w3", "Long slow run", "missed", None, 75, None, None),
        ],
        [{"date": "2026-11-22", "sport_name": "Walk", "minutes": 17, "distance_km": 1.4, "avg_hr": 101,
          "max_hr": 120, "training_load": 9, "name": "Evening walk", "activity_id": "a9", "sport_type": 900}],
    )
    monkeypatch.setattr(
        nightly, "run_nightly",
        lambda database, creds, uid, today: nightly.NightlyResult(comparison, True, None),
    )
    fake_secrets_manager.install(monkeypatch, response=[{"SecretString": json.dumps(COROS_CREDS)}])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}

    out, err = capsys.readouterr()
    last_line = out.strip().splitlines()[-1]
    assert last_line == "nightly run: ok · 1 completed, 1 partial, 1 missed, 1 extra; planner needed"
    for leaked in ("Tempo sandwich", "Hill repeats", "Long slow run", "Walk", "41", "22", "75", "17"):
        assert leaked not in last_line


def test_a_secret_that_cannot_be_read_still_logs_the_failed_line_and_raises_the_fixed_error(monkeypatch, capsys):
    # [A3] e.g. the secret has no value yet after `terraform apply`: the log must still say the run failed.
    fake_secrets_manager.install(monkeypatch, error=RuntimeError("ResourceNotFoundException"))

    from backend.handler import handler

    with pytest.raises(RuntimeError, match="^nightly run failed$"):
        handler({}, None)

    err = capsys.readouterr().err
    assert err.strip().splitlines() == ["error: run_nightly: could not read secret", "nightly run: failed"]
    assert "ResourceNotFoundException" not in err


def test_a_clean_exit_without_a_result_logs_a_bare_ok_line(monkeypatch, capsys):
    # [A4] main() exiting 0 gives no result to summarise; the run still reads as ok.
    def exit_cleanly():
        raise SystemExit(0)

    monkeypatch.setattr(nightly, "main", exit_cleanly)

    from backend.handler import handler

    assert handler({}, None) == {"status": "ok"}
    assert capsys.readouterr().out.strip().splitlines()[-1] == "nightly run: ok"
