import sqlite3
from datetime import date, datetime, timezone

import pytest

from backend.account_logins import AccountLoginsError
from backend.cli_errors import CliError
from backend.coros_client import MELBOURNE, CorosWriteError
from backend.db import TursoError
from backend.nightly import CorosSyncError, PlannerError
from backend.nightly_failure_reasons import FailureReport, Reason, alarm_message, reason_for
from backend.secrets import SecretsError
from backend.strength_pushes import StrengthPushError
from backend.weekly_split import WeeklySplitError

SECRET_TEXT = "password=hunter2"


def _sync_error():
    try:
        raise CorosSyncError("COROS sync failed (TimeoutError)") from TimeoutError(SECRET_TEXT)
    except CorosSyncError as error:
        return error


@pytest.mark.parametrize("error, stage, expected", [
    (SecretsError(SECRET_TEXT), "database", (Reason.SECRET, None)),
    (TursoError(SECRET_TEXT), "COROS read", (Reason.DATABASE, "TursoError")),
    (sqlite3.OperationalError(SECRET_TEXT), "database", (Reason.DATABASE, "OperationalError")),
    (CorosWriteError(SECRET_TEXT), "COROS read", (Reason.COROS_WRITE, None)),
    (_sync_error(), "COROS read", (Reason.COROS_SYNC, "TimeoutError")),
    (PlannerError("planner failed (status=invalid)"), "planner", (Reason.PLANNER, None)),
    (WeeklySplitError(SECRET_TEXT), "COROS read", (Reason.WEEKLY_SPLIT, None)),
    (StrengthPushError("x", "no_exercises", rerunnable=True, nothing_created=True), "strength push",
     (Reason.STRENGTH_NO_EXERCISES, None)),
    (StrengthPushError("x", "off_shortlist", nothing_created=True), "strength push",
     (Reason.STRENGTH_OFF_SHORTLIST, None)),
    (StrengthPushError("x", rerunnable=True, nothing_created=True), "strength push",
     (Reason.STRENGTH_SEND_RERUNNABLE, None)),
    (StrengthPushError("x", nothing_created=True), "strength push", (Reason.STRENGTH_SEND_NEEDS_FIX, None)),
    (StrengthPushError("x"), "strength push", (Reason.STRENGTH_SEND_UNSURE, None)),
    (CliError("COROS credentials missing"), "database", (Reason.COROS_LOGIN_MISSING, None)),
    (CliError("expected exactly one user"), "database", (Reason.NO_SINGLE_USER, None)),
    (AccountLoginsError("logins key missing"), "database", (Reason.UNEXPECTED, "AccountLoginsError")),
    (RuntimeError(SECRET_TEXT), "COROS read", (Reason.STOPPED_BEFORE_SYNC, "RuntimeError")),
    (RuntimeError(SECRET_TEXT), "planner", (Reason.UNEXPECTED, "planner · RuntimeError")),
])
def test_each_error_maps_to_a_fixed_reason_and_never_its_text(error, stage, expected):
    assert reason_for(error, stage) == expected


def test_a_reason_seen_again_is_recorded_once_in_its_first_place():
    report = FailureReport()
    report.add(Reason.PLANNER, "status=invalid")
    report.add(Reason.STRENGTH_SEND_RERUNNABLE)
    report.add(Reason.PLANNER)  # the same failure raised on to main

    assert report.reasons == [(Reason.PLANNER, "status=invalid"), (Reason.STRENGTH_SEND_RERUNNABLE, None)]


NIGHT = date(2026, 12, 6)
LOGS = "Logs: aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 1h"
RERUN = ("Tomorrow's strength workout can still go: rerun after 22:00 and before midnight Melbourne time tonight"
         " (steps: backend/README.md, 'Failed strength send: rerun that evening').")
TOO_LATE = "Too late to rerun for that strength workout: it won't reach the GM2 on its own."


@pytest.mark.parametrize("short_id, reasons, now, subject, body", [
    ("ab12cd34", [(Reason.COROS_SYNC, "TimeoutError")], datetime(2026, 12, 6, 22, 30, tzinfo=MELBOURNE),
     "Cadence nightly check failed [ab12cd34]",
     "Cadence nightly check failed for user ab12cd34: COROS sync failed (watch not updated) (TimeoutError).\n\n"
     + LOGS),
    ("ab12cd34", [(Reason.PLANNER, "status=invalid"), (Reason.STRENGTH_SEND_RERUNNABLE, None)],
     datetime(2026, 12, 6, 22, 30, tzinfo=MELBOURNE),
     "Cadence nightly check failed [ab12cd34]",
     "Cadence nightly check failed for user ab12cd34: the Sunday coach failed (plan unchanged; the watch has the"
     " unchanged week) (status=invalid). strength send failed, nothing reached the GM2: reconnect Speediance in the"
     " app first (backend/README.md, 'Failed strength send: rerun that evening', step 2).\n\n" + RERUN + "\n\n" + LOGS),
    ("ab12cd34", [(Reason.STRENGTH_SEND_RERUNNABLE, None)], datetime(2026, 12, 7, 0, 30, tzinfo=MELBOURNE),
     "Cadence nightly check failed [ab12cd34]",
     "Cadence nightly check failed for user ab12cd34: strength send failed, nothing reached the GM2: reconnect"
     " Speediance in the app first (backend/README.md, 'Failed strength send: rerun that evening', step 2).\n\n"
     + TOO_LATE + "\n\n" + LOGS),
    (None, [(Reason.STRENGTH_NO_EXERCISES, None)], datetime(2026, 12, 6, 11, 30, tzinfo=timezone.utc),  # Lambda's UTC clock: 22:30 Melbourne
     "Cadence nightly check failed",
     "Cadence nightly check failed for the only user: tomorrow's strength day has no exercises: fill them with"
     " `python -m backend.plan_generation --strength-only`.\n\n" + RERUN + "\n\n" + LOGS),
], ids=["one reason", "several in order, rerun tonight", "past midnight: too late", "unknown user, fill then rerun"])
def test_the_failure_email_lists_every_reason_and_says_when_a_strength_send_can_still_go(
    short_id, reasons, now, subject, body
):
    assert alarm_message(short_id, reasons, NIGHT, now) == (subject, body)
    assert len(subject) < 100  # SNS email subjects are capped
