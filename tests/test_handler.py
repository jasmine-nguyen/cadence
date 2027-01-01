"""The Lambda entry point (`backend/handler.py`): one invocation is one nightly run.

Seam: `handler(event, context)`. Only the system boundaries are faked: Parameter Store
(`fake_parameter_store`), the database (`backend_db`) and the nightly comparison itself.
"""

import base64
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timezone

import pytest

from backend import app_api, db, nightly, secrets
from backend.app_api import Response
from backend.db import TursoError
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support import fake_parameter_store
from tests.support.core_rows import new_id, plan_row, push_tokens, register_push_tokens, user_row, workout_row
from tests.support.account_logins import KEY_SECRETS, SECRET_WITH_OLD_LOGINS as SECRET, STORED_SPEEDIANCE
from tests.support.account_logins import STORED_COROS, STORED_LOGIN_KEYS
from tests.support.account_logins import store_login, store_logins_from
from tests.support.fake_coros_api import COROS_CREDS, melbourne_day
from tests.support.login_claims import login_claims
from tests.support.frozen_clock import frozen_datetime
from tests.support.plan_goals import ONBOARDING_BODY

PLAN_GENERATE = "/plan" + "/generate"
CHECK_IN = "/check" + "-in"


def _install_fake_lambda(monkeypatch, fail_for=lambda payload: False) -> list[dict]:
    """Fake `boto3.client("lambda")` (Parameter Store stays faked as before): returns the list each `invoke`'s
    keyword arguments are appended to. An invoke whose payload `fail_for` accepts raises after being recorded."""
    invokes = []

    class FakeLambda:
        def invoke(self, **kwargs):
            invokes.append(kwargs)
            if fail_for(json.loads(kwargs["Payload"])):
                raise RuntimeError("TooManyRequestsException")

    _route_boto3_client(monkeypatch, "lambda", FakeLambda())
    return invokes


def _route_boto3_client(monkeypatch, service: str, fake) -> None:
    """Make `boto3.client(service)` return `fake`; every other service keeps its earlier fake (Parameter Store)."""
    fake_boto3 = sys.modules["boto3"]
    earlier = fake_boto3.client
    monkeypatch.setattr(fake_boto3, "client", lambda name, *a, **k: fake if name == service else earlier(name))


def test_each_invocation_re_reads_the_secret_and_a_failed_run_emails_why(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    store_logins_from(database, COROS_CREDS, user_id)
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    runs = []

    def fake_run_nightly(database, creds, uid, today, **kwargs):
        runs.append(uid)
        return nightly.NightlyResult(DayComparison([], []), False, None)

    monkeypatch.setattr(nightly, "run_nightly", fake_run_nightly)

    leftover_password = "old-secret-pw-not-in-coros"
    calls = fake_parameter_store.install_parameters(monkeypatch, [
        SECRET,
        SECRET,
        # The logins key's parameter was removed: the next run must see that (and stop), not a cached copy.
        {"COROS_EMAIL": COROS_CREDS["COROS_EMAIL"], "TURSO_AUTH_TOKEN": leftover_password},
    ])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert handler({"source": "schedule"}, None) == {"status": "ok"}
    assert len(calls) == 2
    assert runs == [user_id, user_id]

    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", ALERT_TOPIC)
    publishes = _install_fake_sns(monkeypatch)
    assert handler({}, None) == {"status": "failed"}  # the failure email went out

    out, err = capsys.readouterr()
    assert len(calls) == 3
    assert err.strip().splitlines() == [
        "error: run_nightly: secret key missing: COROS_PASSWORD, COROS_REGION, CADENCE_CREDS_KEY", "nightly run: failed"]
    [publish] = publishes
    assert publish["Message"].startswith("Cadence nightly check failed for the only user: could not read secret")
    shown = out + err + publish["Subject"] + publish["Message"]
    for value in (COROS_CREDS["COROS_EMAIL"], COROS_CREDS["COROS_PASSWORD"], leftover_password):
        assert value not in shown


def test_a_successful_run_logs_one_ok_line_with_counts_and_the_planner_decision(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    store_logins_from(database, COROS_CREDS, user_id)
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    comparison = DayComparison(
        [
            WorkoutOutcome("w1", "Tempo sandwich", "full", "a1", 40, 41, None),
            WorkoutOutcome("w2", "Hill repeats", "partial", "a2", 50, 22, None),
            WorkoutOutcome("w3", "Long slow run", "missed", None, 75, None, None),
        ],
        [{"date": "2026-11-22", "sport_name": "Walk", "minutes": 17, "distance_km": 1.4, "avg_hr": 101,
          "max_hr": 120, "training_load": 9, "name": "Evening walk", "activity_id": "a9", "sport_type": 900}],
    )
    monkeypatch.setattr(
        nightly, "run_nightly",
        lambda database, creds, uid, today, **kwargs: nightly.NightlyResult(comparison, True, None),
    )
    fake_parameter_store.install_parameters(monkeypatch, [SECRET])

    from backend.handler import handler

    assert handler({"source": "schedule"}, None) == {"status": "ok"}

    out, err = capsys.readouterr()
    last_line = out.strip().splitlines()[-1]
    assert last_line == "nightly run: ok · 1 full, 1 partial, 1 missed, 1 extra; planner needed"
    for leaked in ("Tempo sandwich", "Hill repeats", "Long slow run", "Walk", "41", "22", "75", "17"):
        assert leaked not in last_line


def _install_fake_sns(monkeypatch, fail=False) -> list[dict]:
    """Fake `boto3.client("sns")` (Parameter Store stays faked as before): returns the list each `publish`'s keyword
    arguments are appended to. With `fail`, a publish raises after being recorded."""
    publishes = []

    class FakeSns:
        def publish(self, **kwargs):
            publishes.append(kwargs)
            if fail:
                raise RuntimeError("AuthorizationErrorException")
            return {"MessageId": "m-1"}

    _route_boto3_client(monkeypatch, "sns", FakeSns())
    return publishes


ALERT_TOPIC = "arn:aws:sns:ap-southeast-2:123456789012:cadence-nightly-alerts"


def test_a_failed_night_emails_why_once_and_only_an_unsent_email_or_a_practice_run_fails_the_invocation(
    monkeypatch, capsys
):
    # e.g. the secret has no value yet after `terraform apply`: the email says why, naming her by the short id only.
    fake_parameter_store.install_parameters(monkeypatch, error=RuntimeError("ResourceNotFoundException"))
    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", ALERT_TOPIC)
    publishes = _install_fake_sns(monkeypatch)
    event = {"source": "schedule", "user_id": "ab12cd34-5678-person"}

    from backend.handler import handler

    assert handler(event, None) == {"status": "failed"}  # one email: the alarm doesn't fire as well

    [publish] = publishes
    assert publish["TopicArn"] == ALERT_TOPIC
    assert publish["Subject"] == "Cadence nightly check failed [ab12cd34]"
    assert publish["Message"].startswith("Cadence nightly check failed for user ab12cd34: could not read secret")
    out, err = capsys.readouterr()
    assert err.strip().splitlines() == ["error: run_nightly: could not read secret", "nightly run [ab12cd34]: failed"]
    assert out.strip().splitlines()[-1] == "nightly run [ab12cd34]: alert sent"
    for leaked in ("ResourceNotFoundException", "ab12cd34-5678-person"):
        assert leaked not in publish["Subject"] + publish["Message"] + out + err

    # The email can't go out (refused, or no topic set): the fixed error makes the alarm email instead.
    for broken in ("publish refused", "no topic"):
        if broken == "no topic":
            monkeypatch.delenv("CADENCE_SNS_ALERT_TOPIC_ARN")
            publishes = _install_fake_sns(monkeypatch)
        else:
            publishes = _install_fake_sns(monkeypatch, fail=True)
        with pytest.raises(RuntimeError, match="^nightly run failed$"):
            handler(event, None)
        assert capsys.readouterr().out.strip().splitlines()[-1].startswith("nightly run [ab12cd34]: alert not sent (")

    # A practice run is manual: she sees why on screen, so it emails nothing and still fails as before.
    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", ALERT_TOPIC)
    publishes = _install_fake_sns(monkeypatch)
    with pytest.raises(RuntimeError, match="^nightly run failed$"):
        handler({"practice_run": True}, None)
    assert publishes == []


@pytest.mark.parametrize("recorded, says", [
    ("strength send", "rerun after 22:00 and before midnight Melbourne time tonight"),
    ("nothing", "Cadence nightly check failed for user ab12cd34: unexpected error."),
], ids=["a strength send that can still go tonight", "a failure with no reason recorded"])
def test_the_failure_email_uses_the_nights_own_date_for_the_rerun_note_and_never_goes_without_a_reason(
    monkeypatch, capsys, recorded, says
):
    from backend.coros_client import MELBOURNE
    from backend.nightly_failure_reasons import Reason

    def failing_main(argv=None, report=None):
        if recorded == "strength send":  # as run_nightly records it, on the night it ran for
            report.night = datetime.now(MELBOURNE).date()
            report.add(Reason.STRENGTH_SEND_RERUNNABLE)
        raise SystemExit(2)  # e.g. argparse, before any reason

    monkeypatch.setattr(nightly, "main", failing_main)
    fake_parameter_store.install_parameters(monkeypatch)  # the fake boto3 the SNS fake routes through
    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", ALERT_TOPIC)
    publishes = _install_fake_sns(monkeypatch)

    from backend.handler import handler

    assert handler({"source": "schedule", "user_id": "ab12cd34-5678-person"}, None) == {"status": "failed"}
    [publish] = publishes
    assert says in publish["Message"]


def test_a_clean_exit_without_a_result_logs_a_bare_ok_line(monkeypatch, capsys):
    # [A4] main() exiting 0 gives no result to summarise; the run still reads as ok.
    def exit_cleanly(argv=None, report=None):
        raise SystemExit(0)

    monkeypatch.setattr(nightly, "main", exit_cleanly)

    from backend.handler import handler

    assert handler({}, None) == {"status": "ok"}
    assert capsys.readouterr().out.strip().splitlines()[-1] == "nightly run: ok"


@pytest.mark.parametrize(
    "event, argv, label",
    [
        ({"practice_run": True}, ["--practice"], "nightly practice run"),
        ({"source": "schedule", "practice_run": True}, [], "nightly run"),  # the 10pm schedule can't turn it on
        ({"source": "schedule"}, [], "nightly run"),
        ({}, [], "nightly run"),
        ({"practice_run": "yes"}, [], "nightly run"),  # only a real true turns it on
        (None, [], "nightly run"),  # [A6] a non-dict event runs for real instead of crashing
        ({"source": "schedule", "speediance_login_check": True}, [], "nightly run"),  # the schedule never just logs in
        ({"speediance_login_check": "yes"}, [], "nightly run"),
        ({"user_id": "ab12cd34-5678-person", "practice_run": True},
         ["--user-id", "ab12cd34-5678-person", "--practice"], "nightly practice run [ab12cd34]"),
        # the starter's event can't turn on a practice night even when it names the person
        ({"source": "schedule", "user_id": "ab12cd34-5678-person", "practice_run": True},
         ["--user-id", "ab12cd34-5678-person"], "nightly run [ab12cd34]"),
        ({"user_id": ""}, [], "nightly run"),  # an empty or non-text id is the only user's night
        ({"user_id": 12345678}, [], "nightly run"),
        ({"user_id": ["ab12cd34"]}, [], "nightly run"),
    ],
    ids=["manual practice", "schedule with the flag", "schedule", "manual run", "flag not true", "no event",
         "schedule with the login check", "login check not true", "manual practice for a person",
         "schedule can't practise for a person", "empty id", "number id", "list id"],
)
def test_only_a_manual_practice_event_runs_a_practice_night_and_its_log_line_says_so(
    monkeypatch, capsys, event, argv, label
):
    seen = []

    def fake_main(argv=None, report=None):
        seen.append(argv)
        return nightly.NightlyResult(DayComparison([], []), False, None)

    monkeypatch.setattr(nightly, "main", fake_main)

    from backend.handler import handler

    assert handler(event, None) == {"status": "ok"}

    assert seen == [argv]  # always an explicit argv, never Lambda's sys.argv
    out = capsys.readouterr().out
    assert out.strip().splitlines()[-1] == f"{label}: ok · 0 full, 0 partial, 0 missed, 0 extra; planner not needed"
    assert "ab12cd34-5678-person" not in out  # only the 8-character code names a person


def test_a_failed_practice_run_still_fails_the_invocation_and_logs_it_as_a_practice_run(monkeypatch, capsys):
    # [A7] The alarm emails (a practice run sends no failure email), and the log says it was only a practice run.
    def failing_main(argv=None, report=None):
        raise SystemExit(1)

    monkeypatch.setattr(nightly, "main", failing_main)

    from backend.handler import handler

    with pytest.raises(RuntimeError, match="^nightly run failed$"):
        handler({"practice_run": True}, None)

    assert capsys.readouterr().err.strip().splitlines()[-1] == "nightly practice run: failed"


def test_each_scheduled_night_runs_for_its_own_person_with_their_logins_and_a_missing_login_fails_only_theirs(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    db.apply_migrations(database)
    first, second, unconnected = new_id(), new_id(), new_id()
    database.batch([user_row(uid) for uid in (first, second, unconnected)])
    store_logins_from(database, STORED_LOGIN_KEYS, first)
    store_logins_from(database, COROS_CREDS, second)
    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS])
    runs = []

    def fake_run_nightly(database, creds, uid, today, **kwargs):
        runs.append((uid, creds["COROS_EMAIL"]))
        return nightly.NightlyResult(DayComparison([], []), False, None)

    monkeypatch.setattr(nightly, "run_nightly", fake_run_nightly)

    from backend.handler import handler

    shown = ""
    for uid in (first, second):
        assert handler({"source": "schedule", "user_id": uid}, None) == {"status": "ok"}
        out, err = capsys.readouterr()
        shown += out + err
        assert out.strip().splitlines()[-1] == (
            f"nightly run [{uid[:8]}]: ok · 0 full, 0 partial, 0 missed, 0 extra; planner not needed")
    assert runs == [(first, STORED_LOGIN_KEYS["COROS_EMAIL"]), (second, COROS_CREDS["COROS_EMAIL"])]

    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", "arn:aws:sns:ap-southeast-2:123456789012:cadence-alerts")
    publishes = _install_fake_sns(monkeypatch)
    assert handler({"source": "schedule", "user_id": unconnected}, None) == {"status": "failed"}

    out, err = capsys.readouterr()
    [publish] = publishes
    assert publish["Message"].startswith(f"Cadence nightly check failed for user {unconnected[:8]}: no COROS login stored.")
    shown += out + err + publish["Subject"] + publish["Message"]
    assert err.strip().splitlines()[-2:] == [
        "error: run_nightly: COROS credentials missing", f"nightly run [{unconnected[:8]}]: failed"]
    assert len(runs) == 2  # the unconnected person's night never started
    for leaked in (first, second, unconnected, STORED_LOGIN_KEYS["COROS_EMAIL"], COROS_CREDS["COROS_EMAIL"],
                   f"{first}@example.test"):
        assert leaked not in shown  # only the 8-character code names a person


def test_the_nightly_starter_starts_one_async_night_per_person_with_a_live_plan_or_coros_login_and_fails_after_all(
    backend_db, monkeypatch, capsys
):
    from backend.handler import nightly_starter_handler
    from tests.support.account_logins import STORED_COROS

    database = backend_db[0]
    db.apply_migrations(database)
    active, paused, login_only, finished = new_id(), new_id(), new_id(), new_id()
    database.batch([user_row(uid) for uid in (active, paused, login_only, finished)] + [
        plan_row(new_id(), active),
        plan_row(new_id(), paused, status="paused"),
        plan_row(new_id(), finished, status="finished"),
    ])
    store_login(database, login_only, "coros", STORED_COROS)
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS])
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    calls = _install_fake_lambda(monkeypatch, fail_for=lambda payload: payload["user_id"] == paused)
    monkeypatch.setenv("CADENCE_NIGHTLY_FUNCTION", "cadence-nightly")
    monkeypatch.setattr(nightly, "main", lambda argv=None: pytest.fail("the starter never runs a night itself"))

    with pytest.raises(RuntimeError, match="^nightly starter failed$"):
        nightly_starter_handler({"source": "schedule"}, None)

    invokes = [(c["FunctionName"], c["InvocationType"], json.loads(c["Payload"])) for c in calls]
    assert invokes == [("cadence-nightly", "Event", {"source": "schedule", "user_id": uid})
                       for uid in sorted((active, paused, login_only))]  # one failed start doesn't stop the rest
    out, err = capsys.readouterr()
    for uid in (active, login_only):
        assert f"nightly starter: started [{uid[:8]}]" in out.splitlines()
    for leaked in (active, paused, login_only, STORED_COROS["email"], "TooManyRequestsException"):
        assert leaked not in out + err


def test_the_nightly_starter_with_nobody_to_run_starts_nothing_and_succeeds(backend_db, monkeypatch, capsys):
    # [A2] an empty night (no plans, no COROS logins) is not a failure: no alarm email
    from backend.handler import nightly_starter_handler

    database = backend_db[0]
    db.apply_migrations(database)
    finished = new_id()
    database.batch([user_row(finished), plan_row(new_id(), finished, status="finished")])
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS])
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_NIGHTLY_FUNCTION", "cadence-nightly")

    assert nightly_starter_handler({"source": "schedule"}, None) == {"status": "ok", "started": 0}
    assert invokes == []


@pytest.mark.parametrize("failure", [
    {"error": RuntimeError("AccessDenied for turso-token-value")},  # the secret read
    {"database": sqlite3.OperationalError("no such table: plans turso-token-value")},
], ids=["secret", "sqlite"])
def test_a_nightly_starter_that_cant_read_who_to_run_starts_nobody_and_fails_with_the_error_type_only(
    monkeypatch, capsys, failure
):
    # [A1] the alarm emails, nothing is started, and the log never quotes the secret, SQL or a response
    from backend.handler import nightly_starter_handler

    if "error" in failure:
        fake_parameter_store.install_parameters(monkeypatch, error=failure["error"])
    else:
        fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS])

        def broken_connect(secrets, *args, **kwargs):
            raise failure["database"]

        monkeypatch.setattr(db, "connect", broken_connect)
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_NIGHTLY_FUNCTION", "cadence-nightly")

    with pytest.raises(RuntimeError, match="^nightly starter failed$") as raised:
        nightly_starter_handler({"source": "schedule"}, None)

    assert raised.value.__cause__ is None
    assert invokes == []
    out, err = capsys.readouterr()
    assert err.strip().splitlines()[-1].startswith("nightly starter: failed (")
    assert "turso-token-value" not in out + err


def test_the_hourly_event_starts_and_runs_each_persons_results_check_and_its_failures_only_log(
    backend_db, monkeypatch, capsys
):
    # An outage would otherwise email every hour; the 22:00 night reports it once.
    from backend.handler import handler, nightly_starter_handler

    database = backend_db[0]
    db.apply_migrations(database)
    first, second = sorted((new_id(), new_id()))
    database.batch([user_row(first), user_row(second), plan_row(new_id(), first), plan_row(new_id(), second)])
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS] * 2)
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    calls = _install_fake_lambda(monkeypatch, fail_for=lambda payload: payload["user_id"] == first)
    monkeypatch.setenv("CADENCE_NIGHTLY_FUNCTION", "cadence-nightly")
    hourly = {"source": "schedule", "results_only": True}

    assert nightly_starter_handler(hourly, None) == {"status": "failed", "started": 1}
    events = [json.loads(call["Payload"]) for call in calls]
    assert events == [dict(hourly, user_id=first), dict(hourly, user_id=second)]

    def broken_connect(secrets, *args, **kwargs):
        raise sqlite3.OperationalError("no such table")

    monkeypatch.setattr(db, "connect", broken_connect)
    assert nightly_starter_handler(hourly, None) == {"status": "failed", "started": 0}

    seen = []
    monkeypatch.setattr(nightly, "main", lambda argv=None, report=None: seen.append(argv))
    assert handler(events[1], None) == {"status": "ok"}
    assert seen == [["--user-id", second, "--results-only"]]
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"results check [{second[:8]}]: ok"

    def failing_main(argv=None, report=None):
        raise SystemExit(1)

    monkeypatch.setattr(nightly, "main", failing_main)
    publishes = _install_fake_sns(monkeypatch)
    assert handler(events[1], None) == {"status": "failed"}
    assert publishes == []
    assert capsys.readouterr().err.strip().splitlines()[-1] == f"results check [{second[:8]}]: failed"


def test_a_speediance_login_check_naming_a_person_uses_only_their_login_and_without_a_name_two_people_fail(
    backend_db, monkeypatch, capsys
):
    # [A4] with two people the event picks whose GM2 login is tried; without user_id nothing is tried
    from backend import speediance_client
    from backend.handler import handler

    database = backend_db[0]
    db.apply_migrations(database)
    jas, partner = new_id(), new_id()
    database.batch([user_row(jas), user_row(partner)])
    jas_gm2 = {"email": "jas.gm2@example.com", "password": "Jas-Gym-Pass!", "region": "EU"}
    store_login(database, jas, "speediance", jas_gm2)
    store_login(database, partner, "speediance", STORED_SPEEDIANCE)
    monkeypatch.setattr(db, "connect", lambda secrets: database)
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS] * 2)
    logins = []
    monkeypatch.setattr(speediance_client, "check_login", lambda given: logins.append(given["SPEEDIANCE_EMAIL"]) or 0)
    monkeypatch.setattr(nightly, "main", lambda argv=None: pytest.fail("the nightly check must not run"))

    assert handler({"speediance_login_check": True, "user_id": partner}, None) == {"status": "ok"}
    assert logins == [STORED_SPEEDIANCE["email"]]
    out, err = capsys.readouterr()
    assert out.splitlines()[-2:] == [f"speediance login check [{partner[:8]}]", "speediance login check: ok"]

    with pytest.raises(RuntimeError, match="^speediance login check failed$"):
        handler({"speediance_login_check": True}, None)
    assert logins == [STORED_SPEEDIANCE["email"]]  # no guess at whose login to try
    out, err = capsys.readouterr()
    assert err.strip().splitlines()[-1] == (
        "speediance login check: failed (expected exactly one user; add user_id to the event)")
    for leaked in (jas, partner, jas_gm2["email"], jas_gm2["password"], STORED_SPEEDIANCE["email"]):
        assert leaked not in out + err


@pytest.mark.parametrize(
    "outcome, last_line",
    [
        (0, "speediance login check: ok"),
        (2, "speediance login check: failed (exit 2)"),
        ("timeout", "speediance login check: failed (speediance-cli login timed out)"),
    ],
    ids=["ok", "auth refused", "timed out"],
)
def test_a_manual_speediance_login_check_only_logs_in_and_reports_with_fixed_text(
    backend_db, monkeypatch, capsys, outcome, last_line
):
    from backend import speediance_client
    from backend.handler import handler

    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    store_login(database, user_id, "speediance", STORED_SPEEDIANCE)
    monkeypatch.setattr(db, "connect", lambda secrets: database)
    old_login = {"SPEEDIANCE_EMAIL": "jas@example.com", "SPEEDIANCE_PASSWORD": "gm2-password"}
    fake_parameter_store.install_parameters(monkeypatch, [dict(old_login, **KEY_SECRETS)])
    logins = []

    def fake_check_login(given):
        logins.append(given)
        if outcome == "timeout":
            raise speediance_client.SpeedianceCliError("speediance-cli login timed out")
        return outcome

    monkeypatch.setattr(speediance_client, "check_login", fake_check_login)
    monkeypatch.setattr(nightly, "main", lambda argv=None: pytest.fail("the nightly check must not run"))

    if outcome == 0:
        assert handler({"speediance_login_check": True}, None) == {"status": "ok"}
    else:
        with pytest.raises(RuntimeError, match="^speediance login check failed$"):
            handler({"speediance_login_check": True}, None)

    # her stored login, never the secret's old one
    assert [(c["SPEEDIANCE_EMAIL"], c["SPEEDIANCE_PASSWORD"], c["SPEEDIANCE_REGION"]) for c in logins] == [
        (STORED_SPEEDIANCE["email"], STORED_SPEEDIANCE["password"], STORED_SPEEDIANCE["region"])]
    out, err = capsys.readouterr()
    assert (out + err).strip().splitlines()[-1] == last_line
    assert STORED_SPEEDIANCE["password"] not in out + err


def test_a_speediance_login_check_for_a_person_with_no_gym_login_stored_fails_without_running_the_tool(
    backend_db, monkeypatch, capsys
):
    # Speediance is optional (runs-only plans): with only a COROS login stored, the check says so plainly
    from backend import speediance_client
    from backend.handler import handler

    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    store_login(database, user_id, "coros", STORED_COROS)
    monkeypatch.setattr(db, "connect", lambda secrets: database)
    fake_parameter_store.install_parameters(monkeypatch, [KEY_SECRETS])
    monkeypatch.setattr(speediance_client, "check_login", lambda creds: pytest.fail("no login, no tool run"))
    monkeypatch.setattr(nightly, "main", lambda argv=None: pytest.fail("the nightly check must not run"))

    with pytest.raises(RuntimeError, match="^speediance login check failed$"):
        handler({"speediance_login_check": True}, None)
    out, err = capsys.readouterr()
    assert err.strip().splitlines()[-1] == "speediance login check: failed (no Speediance login stored)"


def test_a_speediance_login_check_whose_secret_cant_be_read_fails_with_fixed_text(monkeypatch, capsys):
    # [A2] the secret read fails before the tool runs: fixed text, no login, no night
    from backend import speediance_client
    from backend.handler import handler

    fake_parameter_store.install_parameters(monkeypatch, error=RuntimeError("AccessDenied for gm2-password"))
    monkeypatch.setattr(speediance_client, "check_login", lambda creds: pytest.fail("no secret, no login"))
    monkeypatch.setattr(nightly, "main", lambda argv=None: pytest.fail("the nightly check must not run"))

    with pytest.raises(RuntimeError, match="^speediance login check failed$") as raised:
        handler({"speediance_login_check": True}, None)

    assert raised.value.__cause__ is None
    out, err = capsys.readouterr()
    assert err.strip().splitlines()[-1].startswith("speediance login check: failed (")
    assert "gm2-password" not in out + err


API_EMAIL = "jas@example.test"
ID_TOKEN = "eyJ-secret-id-token-value"


def _api_event(claims, method="GET", path="/me", body=None):
    """An API Gateway HTTP API (payload 2.0) event, as the JWT authorizer passes it on."""
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "headers": {"authorization": f"Bearer {ID_TOKEN}", "content-type": "application/json"},
        "requestContext": {"http": {"method": method, "path": path}},
        "isBase64Encoded": False,
    }
    if claims is not None:
        event["requestContext"]["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    if body is not None:
        event["body"] = body
    return event


class _BrokenDatabase:
    def __init__(self, error):
        self._error = error

    def execute(self, sql, params=()):
        raise self._error


def _allowed_claims():
    return login_claims(new_id(), API_EMAIL)


def _install_api_secret(monkeypatch, secret):
    """Parameter Store holding the Turso pair every Lambda lists (the database itself is faked) plus `secret`."""
    stored = {**fake_parameter_store.TURSO_PARAMETERS, **secret}
    fake_parameter_store.install_parameters(monkeypatch, stored)
    return stored


def test_api_handler_turns_an_http_api_event_into_a_json_response_and_never_shows_the_token(
    backend_db, monkeypatch, capsys
):
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    sub = claims["sub"]

    ok = api_handler(_api_event(claims), None)
    assert ok["statusCode"] == 200
    assert ok["headers"]["content-type"].startswith("application/json")
    profile = json.loads(ok["body"])
    assert (profile["id"], profile["email"]) == (sub, API_EMAIL)

    no_login = api_handler(_api_event(None), None)
    assert no_login["statusCode"] == 401

    bad_body = api_handler(_api_event(claims, method="POST", body="{not json"), None)
    assert bad_body["statusCode"] == 400

    broken = _BrokenDatabase(sqlite3.OperationalError("disk I/O error"))
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: broken)
    down = api_handler(_api_event(claims), None)
    assert down["statusCode"] == 503
    assert json.loads(down["body"]) == {"error": "server unavailable"}

    out, err = capsys.readouterr()
    shown = out + err + json.dumps([ok, no_login, bad_body, down])
    assert ID_TOKEN not in shown
    assert "disk I/O error" not in shown


def test_api_handler_gives_503_with_a_fixed_body_when_the_secret_or_turso_fails(monkeypatch):
    # [A2] Same failure set as the nightly job; the cause's text never reaches the app.
    from backend.handler import api_handler

    def secret_unreadable():
        fake_parameter_store.install_parameters(monkeypatch, error=RuntimeError("AccessDenied"))

    def turso_down():
        _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
        down = _BrokenDatabase(TursoError("turso-detail-not-for-the-app"))
        monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: down)

    for arrange in (secret_unreadable, turso_down):
        secrets.clear_cache()
        arrange()
        response = api_handler(_api_event(_allowed_claims()), None)
        assert response["statusCode"] == 503, arrange.__name__
        assert json.loads(response["body"]) == {"error": "server unavailable"}, arrange.__name__


def test_api_handler_logs_the_error_type_and_rereads_the_secret_after_an_outage(
    backend_db, monkeypatch, capsys
):
    # A rotated Turso token: a warm instance must not keep serving 503 from its cached secret.
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    calls = fake_parameter_store.install_parameters(
        monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL}
    )
    claims = _allowed_claims()

    broken = _BrokenDatabase(TursoError("turso-detail-not-for-the-app"))
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: broken)
    down = api_handler(_api_event(claims), None)
    assert down["statusCode"] == 503
    assert json.loads(down["body"]) == {"error": "server unavailable"}

    out, err = capsys.readouterr()
    assert "TursoError" in err
    assert "turso-detail-not-for-the-app" not in out + err
    assert len(calls) == 1

    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    assert api_handler(_api_event(claims), None)["statusCode"] == 200
    assert len(calls) == 2  # the outage dropped the cached secret, so it was read again

    assert api_handler(_api_event(claims), None)["statusCode"] == 200
    assert len(calls) == 2  # a successful request keeps using the cached secret


def test_api_handler_decodes_a_base64_body_and_refuses_bad_base64(backend_db, monkeypatch):
    # [A3] API Gateway base64-encodes some bodies; the route must get the parsed JSON.
    from backend.handler import api_handler

    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: backend_db[0])
    seen = []

    def post_echo(database, request):
        seen.append(request.body)
        return Response(200, {})

    monkeypatch.setitem(app_api.ROUTES, "POST /echo", post_echo)

    encoded = _api_event(_allowed_claims(), method="POST", path="/echo", body=base64.b64encode(b'{"felt": "good"}').decode())
    encoded["isBase64Encoded"] = True
    assert api_handler(encoded, None)["statusCode"] == 200
    assert seen == [{"felt": "good"}]

    garbled = _api_event(_allowed_claims(), method="POST", path="/echo", body="%%%not-base64")
    garbled["isBase64Encoded"] = True
    assert api_handler(garbled, None)["statusCode"] == 400
    assert seen == [{"felt": "good"}]


def test_api_handler_serves_any_verified_login_even_when_the_secret_has_no_exempt_list(backend_db, monkeypatch):
    # Open sign-up: a missing or partial exempt list never blocks anyone (it only lifts the usage limits).
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"TURSO_DATABASE_URL": ""})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)

    stranger = login_claims(new_id(), "stranger@example.test")
    assert api_handler(_api_event(stranger), None)["statusCode"] == 200
    assert {"id": stranger["sub"]} in database.execute("SELECT id FROM users")

    unverified = login_claims(new_id(), "unverified@example.test", "false")
    assert api_handler(_api_event(unverified), None)["statusCode"] == 403
    assert database.execute("SELECT id FROM users") == [{"id": stranger["sub"]}]


def _sign_up_event(email):
    """A Cognito pre-sign-up event (`PreSignUp_SignUp`), as the user pool sends it."""
    return {
        "version": "1",
        "triggerSource": "PreSignUp_SignUp",
        "region": "ap-southeast-2",
        "userPoolId": "ap-southeast-2_Example",
        "userName": new_id(),
        "callerContext": {"awsSdkVersion": "aws-sdk-unknown", "clientId": "example-client"},
        "request": {"userAttributes": {"email": email}, "validationData": None},
        "response": {"autoConfirmUser": False, "autoVerifyEmail": False, "autoVerifyPhone": False},
    }


def test_sign_up_passes_every_email_through_unchanged_without_reading_the_secret(monkeypatch, capsys):
    # Open sign-up: the emailed code proves the email, so the trigger refuses no one and never needs the secret
    # (it can't be read here); odd events pass too. It logs the outcome only.
    from backend.handler import pre_sign_up_handler

    secrets.clear_cache()
    calls = fake_parameter_store.install_parameters(monkeypatch, error=RuntimeError("AccessDenied secret-detail"))
    no_email = _sign_up_event(API_EMAIL)
    del no_email["request"]["userAttributes"]["email"]
    events = [_sign_up_event("Stranger@Example.test"), _sign_up_event(API_EMAIL), _sign_up_event(""), no_email]
    for event in events:
        unchanged = json.loads(json.dumps(event))
        assert pre_sign_up_handler(event, None) == unchanged
    assert calls == []

    out, err = capsys.readouterr()
    assert out.count("sign-up: allowed") == len(events)
    for private in ("Stranger@Example.test", "stranger@example.test", API_EMAIL):
        assert private not in out + err


def test_loading_the_lambda_entry_points_does_not_load_the_nightly_job():
    # [A5] The API's cold start skips COROS and Claude: only `handler` imports the nightly job.
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys, backend.handler; print({'backend.nightly', 'backend.coros_client'} & set(sys.modules))"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "set()"


def test_api_handler_saves_a_login_only_after_a_real_sign_in_and_maps_each_failure(backend_db, monkeypatch):
    from backend import coros_client, speediance_client
    from backend.account_logins import user_credentials
    from backend.handler import api_handler
    from tests.support.account_logins import STORED_COROS

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL, **KEY_SECRETS})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    speediance_checks = []

    def coros_check(outcome):
        def check(email, password, region, timeout_s):
            assert (email, password, region) == (STORED_COROS["email"], STORED_COROS["password"],
                                                 STORED_COROS["region"])
            assert timeout_s < 29  # fits the API Lambda's time limit
            if outcome:
                raise coros_client.CorosLoginError(outcome)
        return check

    def speediance_check(outcome):
        def check(creds, timeout, fresh_token_cache):
            speediance_checks.append((creds["SPEEDIANCE_EMAIL"], fresh_token_cache))
            assert timeout < 29
            if outcome == "timeout":
                raise speediance_client.SpeedianceTimeoutError("speediance-cli login timed out")
            if outcome == "not found":  # [A6] the tool missing from the zip
                raise speediance_client.SpeedianceCliError("speediance-cli not found", exit_code=127)
            return outcome
        return check

    cases = [
        # (service, fake checker, status, reply error)
        ("coros", coros_check("refused"), 422, "login refused"),
        ("coros", coros_check("timeout"), 422, "login timed out"),
        ("speediance", speediance_check(2), 422, "login refused"),
        ("speediance", speediance_check(1), 422, "service unavailable"),
        ("speediance", speediance_check("timeout"), 422, "login timed out"),
        ("speediance", speediance_check("not found"), 422, "service unavailable"),
        ("coros", coros_check(None), 200, None),
        ("speediance", speediance_check(0), 200, None),
    ]
    for service, check, status, error in cases:
        client = coros_client if service == "coros" else speediance_client
        monkeypatch.setattr(client, "check_login", check)
        login = STORED_COROS if service == "coros" else STORED_SPEEDIANCE
        response = api_handler(_api_event(claims, "PUT", f"/me/accounts/{service}", json.dumps(login)), None)
        assert response["statusCode"] == status, (service, error)
        if error:
            assert json.loads(response["body"]) == {"error": error}

    # Speediance was always tried with an empty token cache, so a cached token never hid a wrong password.
    assert speediance_checks == [(STORED_SPEEDIANCE["email"], True)] * 5
    # Saved with the secret's logins key.
    creds = user_credentials(database, KEY_SECRETS, claims["sub"])
    assert (creds["COROS_EMAIL"], creds["SPEEDIANCE_EMAIL"]) == (STORED_COROS["email"], STORED_SPEEDIANCE["email"])


def test_api_handler_refuses_a_login_save_with_503_before_signing_in_when_the_logins_key_is_missing(
    backend_db, monkeypatch, capsys
):
    from backend import coros_client
    from backend.handler import api_handler
    from tests.support.account_logins import STORED_COROS

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})  # no CADENCE_CREDS_KEY
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    signed_in = []
    monkeypatch.setattr(coros_client, "check_login", lambda *args, **kwargs: signed_in.append(True))

    response = api_handler(_api_event(claims, "PUT", "/me/accounts/coros", json.dumps(STORED_COROS)), None)

    assert (response["statusCode"], json.loads(response["body"])) == (503, {"error": "server unavailable"})
    assert signed_in == []
    assert not database.execute("SELECT 1 FROM account_logins")
    assert STORED_COROS["email"] not in capsys.readouterr().err


def test_api_handler_starts_the_plan_build_lambda_without_waiting_and_sends_only_the_run_id(backend_db, monkeypatch):
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_PLAN_GENERATION_FUNCTION", "cadence-plan-generation")
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    store_logins_from(database, STORED_LOGIN_KEYS)  # a build needs both accounts connected

    started = api_handler(_api_event(claims, "POST", PLAN_GENERATE, json.dumps(ONBOARDING_BODY)), None)

    assert started["statusCode"] == 202
    run_id = json.loads(started["body"])["id"]
    assert invokes == [{"FunctionName": "cadence-plan-generation", "InvocationType": "Event",
                        "Payload": json.dumps({"run_id": run_id})}]


def test_the_plan_build_lambda_runs_the_given_build_for_today_in_melbourne_and_ignores_an_event_without_one(
        backend_db, monkeypatch, capsys):
    from backend import plan_generation
    from backend.handler import plan_generation_handler

    database = backend_db[0]
    stored = _install_api_secret(monkeypatch, {"CLAUDE_API_KEY": "sk-test-not-real"})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    builds = []
    monkeypatch.setattr(plan_generation, "run_generation",
                        lambda database_, creds, run_id, today: builds.append((database_, creds, run_id, today)))
    instant = datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)  # already 1 Dec in Melbourne
    monkeypatch.setattr("backend.handler.datetime", frozen_datetime(instant))

    for ignored in (None, {}, {"run_id": 7}, {"run_id": ""}):
        plan_generation_handler(ignored, None)
    assert builds == []

    plan_generation_handler({"run_id": "run-1"}, None)

    assert builds == [(database, stored, "run-1", date(2026, 12, 1))]
    assert "sk-test" not in "".join(capsys.readouterr())


def test_a_check_in_starts_on_the_plan_build_lambda_with_only_its_id_and_that_lambda_runs_it(backend_db, monkeypatch):
    from backend import check_in
    from backend import handler as handler_module
    from backend.handler import api_handler, plan_generation_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_PLAN_GENERATION_FUNCTION", "cadence-plan-generation")
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    plan_id = new_id()
    database.batch([plan_row(plan_id, claims["sub"])] + [
        workout_row(claims["sub"], plan_id, day=melbourne_day(offset), status="missed") for offset in (-2, -1)])

    started = api_handler(_api_event(claims, "POST", CHECK_IN, json.dumps({"reason": "busy"})), None)

    assert started["statusCode"] == 202
    check_in_id = json.loads(started["body"])["id"]
    assert invokes == [{"FunctionName": "cadence-plan-generation", "InvocationType": "Event",
                        "Payload": json.dumps({"check_in_id": check_in_id})}]

    runs = []
    monkeypatch.setattr(check_in, "run_check_in", lambda database_, creds, id_, today, start_strength_fill: runs.append(
        (id_, today, start_strength_fill)))
    plan_generation_handler(json.loads(invokes[0]["Payload"]), None)
    # It can start the exercise-writing job for strength days a goal-date move adds, on its own run.
    assert runs == [(check_in_id, date.fromisoformat(melbourne_day(0)), handler_module._start_strength_fill)]


def test_a_pace_change_starts_on_the_plan_build_lambda_with_only_its_id_and_that_lambda_runs_it(
        backend_db, monkeypatch):
    from backend import pace_change
    from backend import handler as handler_module
    from backend.handler import api_handler, plan_generation_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_PLAN_GENERATION_FUNCTION", "cadence-plan-generation")
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    plan_id = new_id()
    database.batch([plan_row(plan_id, claims["sub"]), workout_row(claims["sub"], plan_id, day=melbourne_day(8))])

    started = api_handler(_api_event(claims, "POST", "/plan/pace",
                                     json.dumps({"progression": "habit", "maxRunMin": 40})), None)

    assert started["statusCode"] == 202
    pace_change_id = json.loads(started["body"])["id"]
    assert invokes == [{"FunctionName": "cadence-plan-generation", "InvocationType": "Event",
                        "Payload": json.dumps({"pace_change_id": pace_change_id})}]
    runs = []
    monkeypatch.setattr(pace_change, "run_pace_change", lambda database_, creds, id_, today, start_strength_fill:
                        runs.append((id_, today, start_strength_fill)))
    plan_generation_handler(json.loads(invokes[0]["Payload"]), None)
    assert runs == [(pace_change_id, date.fromisoformat(melbourne_day(0)), handler_module._start_strength_fill)]


def test_new_strength_days_start_their_exercises_on_the_plan_build_lambda_with_only_the_plan_id(
        backend_db, monkeypatch):
    from backend import plan_generation
    from backend.handler import api_handler, plan_generation_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": API_EMAIL})
    invokes = _install_fake_lambda(monkeypatch)
    monkeypatch.setenv("CADENCE_PLAN_GENERATION_FUNCTION", "cadence-plan-generation")
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    claims = _allowed_claims()
    assert api_handler(_api_event(claims), None)["statusCode"] == 200  # her profile row
    plan_id = new_id()
    database.batch([plan_row(plan_id, claims["sub"], start_date=melbourne_day(0), weeks_total=4)])
    store_login(database, claims["sub"], "speediance", STORED_SPEEDIANCE)  # she has a Gym Monster

    changed = api_handler(_api_event(claims, "POST", "/plan/strength-days", json.dumps({"strengthDays": 1})), None)

    assert changed["statusCode"] == 200
    assert invokes == [{"FunctionName": "cadence-plan-generation", "InvocationType": "Event",
                        "Payload": json.dumps({"strength_fill_plan_id": plan_id})}]
    fills = []
    monkeypatch.setattr(plan_generation, "fill_strength_days",
                        lambda database_, creds, id_, today: fills.append((id_, today)))
    plan_generation_handler(json.loads(invokes[0]["Payload"]), None)
    assert fills == [(plan_id, date.fromisoformat(melbourne_day(0)))]


def _seed_due_reminder(database, token):
    """A person with an easy run on 2026-12-03 and an 18:00 reminder on, to `token`; returns their user id."""
    from tests.support.core_rows import seed_user_with_plan

    user_id, _ = seed_user_with_plan(database, {"day": "2026-12-03", "title": "Easy run", "planned_duration_seconds": 1800})
    database.execute("UPDATE users SET reminder_on = 1, reminder_time = '18:00' WHERE id = ?", (user_id,))
    register_push_tokens(database, user_id, token)
    return user_id


def _install_reminder_tick(monkeypatch, database, replies, secret=None, authorizations=None):
    """The reminder Lambda's world at 18:05 Melbourne on 2026-12-03: the secret, `database` and a fake Expo.
    `replies` is a list (each push takes the next; an Exception is raised) or a function of the pushed payload.
    Returns the (url, payload) list of pushes; each push's Authorization header is added to `authorizations`."""
    import io

    from backend import daily_reminder

    _install_api_secret(monkeypatch, secret or {})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    monkeypatch.setattr(daily_reminder, "datetime", frozen_datetime(datetime(2026, 12, 3, 7, 5, tzinfo=timezone.utc)))
    posted = []

    class FakeExpo:  # Expo's push service: the outside boundary
        def open(self, request, timeout):
            payload = json.loads(request.data)
            posted.append((request.full_url, payload))
            if authorizations is not None:
                authorizations.append(request.get_header("Authorization"))
            reply = replies(payload) if callable(replies) else replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(daily_reminder, "_opener", FakeExpo())
    return posted


def test_the_reminder_lambda_sends_through_expo_once_and_on_failure_logs_fixed_lines_and_forgets_a_dead_phone(
    backend_db, monkeypatch, capsys
):
    import urllib.error

    from backend.handler import reminder_handler

    database = backend_db[0]
    token = "ExponentPushToken[abcDEF123_-xyz]"
    user_id = _seed_due_reminder(database, token)
    replies = []
    posted = _install_reminder_tick(monkeypatch, database, replies)

    replies.append({"data": {"status": "ok", "id": "ticket-1"}})
    assert reminder_handler({"source": "schedule"}, None) == {"status": "sent"}
    assert reminder_handler({"source": "schedule"}, None) == {"status": "not due"}
    assert posted == [("https://exp.host/--/api/v2/push/send", {
        "to": token, "title": "Easy run · 30 min", "body": "Tap for why today", "sound": "default",
        "data": {"screen": "today"}})]
    assert capsys.readouterr().out.splitlines() == ["reminder: sent 1", "reminder: not due"]

    failures = [
        # (Expo's reply, the reason logged, whether the token is forgotten)
        ({"data": {"status": "error", "details": {"error": "DeviceNotRegistered"}}},
         "DeviceNotRegistered: Expo push: device not registered", True),
        ({"errors": [{"code": "DeviceNotRegistered", "message": f"{token} is not registered"}]},
         "DeviceNotRegistered: Expo push: device not registered", True),
        ({"data": {"status": "error", "message": f"{token} rate limited",
                   "details": {"error": "MessageRateExceeded"}}},
         "PushError: Expo push failed: HTTP 200, MessageRateExceeded", False),
        (urllib.error.URLError("down"), "PushError: Expo push unreachable", False),
    ]
    for reply, logged, forgotten in failures:
        database.execute("UPDATE users SET reminder_sent_on = NULL WHERE id = ?", (user_id,))
        register_push_tokens(database, user_id, token)
        replies.append(reply)
        with pytest.raises(RuntimeError) as error_info:
            reminder_handler({"source": "schedule"}, None)
        out, err = capsys.readouterr()
        assert (out, err.splitlines(), str(error_info.value)) == ("", [f"reminder: failed [{user_id[:8]}] ({logged})"],
                                                                   "reminder failed"), logged
        [row] = database.execute("SELECT reminder_sent_on FROM users WHERE id = ?", (user_id,))
        assert (push_tokens(database, user_id), row["reminder_sent_on"]) == ([] if forgotten else [token],
                                                                             "2026-12-03"), logged


@pytest.mark.parametrize("secret, header", [
    ({"EXPO_ACCESS_TOKEN": "expo-secret\n"}, "Bearer expo-secret"),  # pasted with a line end
    ({}, None),
])
def test_the_reminder_sends_the_secrets_expo_access_token_and_never_logs_it(
    backend_db, monkeypatch, capsys, secret, header
):
    from backend.handler import reminder_handler

    _seed_due_reminder(backend_db[0], "ExponentPushToken[phone]")
    authorizations = []
    _install_reminder_tick(monkeypatch, backend_db[0], [{"errors": [{"code": "UNAUTHORIZED"}]}],
                           secret=secret, authorizations=authorizations)

    with pytest.raises(RuntimeError, match="^reminder failed$"):
        reminder_handler({"source": "schedule"}, None)

    out, err = capsys.readouterr()
    assert authorizations == [header]
    assert "UNAUTHORIZED" in err and "expo-secret" not in out + err


def test_a_reminder_tick_with_one_push_sent_and_one_failed_logs_both_by_short_id_and_fails_after(
    backend_db, monkeypatch, capsys
):
    # [A3] the sent count still prints, the failure names only the short id, and the tick fails for the alarm.
    from backend.handler import reminder_handler

    database = backend_db[0]
    tokens = {name: f"ExponentPushToken[{name}]" for name in ("ok", "dead")}
    dead_user = _seed_due_reminder(database, tokens["dead"])
    _seed_due_reminder(database, tokens["ok"])
    posted = _install_reminder_tick(  # the "dead" phone is no longer registered
        monkeypatch, database,
        lambda payload: {"data": {"status": "error", "details": {"error": "DeviceNotRegistered"}}
                         if payload["to"] == tokens["dead"] else {"status": "ok", "id": "ticket"}})

    with pytest.raises(RuntimeError, match="^reminder failed$"):
        reminder_handler({"source": "schedule"}, None)

    out, err = capsys.readouterr()
    assert sorted(payload["to"] for _, payload in posted) == sorted(tokens.values())
    assert (out.splitlines(), err.splitlines()) == (
        ["reminder: sent 1"],
        [f"reminder: failed [{dead_user[:8]}] (DeviceNotRegistered: Expo push: device not registered)"])


def test_api_handler_lifts_the_limits_only_for_the_secrets_exempt_list_in_any_case(backend_db, monkeypatch):
    # The secret's CADENCE_INVITED_EMAILS reaches the server as the exempt list; anyone else is held to limits.
    from backend import app_api, coach_limits
    from backend.handler import api_handler

    database = backend_db[0]
    db.apply_migrations(database)
    _install_api_secret(monkeypatch, {"CADENCE_INVITED_EMAILS": " JAS@Example.test , partner@example.test"})
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    seen = []
    real = app_api.handle_request

    def recording(*args, **kwargs):
        seen.append(kwargs["exempt_emails"])
        return real(*args, **kwargs)

    monkeypatch.setattr(app_api, "handle_request", recording)
    for email, exempt in [(API_EMAIL, True), ("stranger@example.test", False)]:
        assert api_handler(_api_event(login_claims(new_id(), email)), None)["statusCode"] == 200
        assert coach_limits.is_exempt(email, seen[-1]) is exempt, email


@pytest.mark.parametrize("lambda_name", ["nightly", "nightly_starter", "api", "reminder"])
def test_a_lambda_whose_listed_parameter_is_missing_logs_the_missing_keys_name_and_no_value(
    lambda_name, monkeypatch, capsys
):
    # [A4] Sign-off Q2: a missing key stops the job "with a message naming the missing key", so a typo or a
    # forgotten parameter shows in the Lambda's own log. Only the key's name: no stored value ever shows.
    from backend import handler

    present = fake_parameter_store.TURSO_PARAMETERS
    fake_parameter_store.install_parameters(monkeypatch, present, keys=[*present, "CADENCE_CREDS_KEY"])
    monkeypatch.setenv("CADENCE_SNS_ALERT_TOPIC_ARN", ALERT_TOPIC)
    publishes = _install_fake_sns(monkeypatch)
    monkeypatch.setenv("CADENCE_NIGHTLY_FUNCTION", "cadence-nightly")

    if lambda_name == "nightly":
        assert handler.handler({"source": "schedule", "user_id": new_id()}, None) == {"status": "failed"}
    elif lambda_name == "api":
        assert handler.api_handler(_api_event(_allowed_claims()), None)["statusCode"] == 503
    else:
        run = handler.nightly_starter_handler if lambda_name == "nightly_starter" else handler.reminder_handler
        with pytest.raises(RuntimeError):
            run({"source": "schedule"}, None)

    out, err = capsys.readouterr()
    assert "secret key missing: CADENCE_CREDS_KEY" in err
    shown = out + err + "".join(p["Subject"] + p["Message"] for p in publishes)
    for value in present.values():
        assert value not in shown
