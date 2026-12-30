"""Why a nightly check failed, in plain words for the failure email: a fixed list of reasons, never error text.

`run_nightly` and `main` record each failure into a `FailureReport`; `handler.handler` turns it into the email
(`alarm_message`). A reason's detail is only a stage name, a planner status code or an error's type name: never
health data, logins, emails, the coach's reply or an outside error's text.
"""

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum

from backend.account_logins import AccountLoginsError
from backend.cli_errors import CliError, CorosLoginMissingError, NoSingleUserError
from backend.coros_client import MELBOURNE, CorosWriteError
from backend.db import TursoError
from backend.plan_pause import NIGHTLY_CHECK_HOUR
from backend.secrets import SecretsError
from backend.strength_pushes import NOTHING_CREATED_EXITS, RERUN_FIXES_EXITS, StrengthPushError
from backend.weekly_split import WeeklySplitError

LOGS_COMMAND = "aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 1h"


class Reason(Enum):
    SECRET = "could not read secret"  # the log's `error:` line says which (e.g. `secret key missing: <KEY>`)
    DATABASE = "database request failed"
    COROS_LOGIN_MISSING = "no COROS login stored"
    NO_SINGLE_USER = "no user named and more than one person"
    WEEKLY_SPLIT = "the plan's weekly split couldn't be read"
    STOPPED_BEFORE_SYNC = "the night stopped before the watch sync (watch not updated)"
    PLANNER = "the Sunday coach failed (plan unchanged; the watch has the unchanged week)"
    COROS_SYNC = "COROS sync failed (watch not updated)"
    COROS_WRITE = "a COROS write failed (watch may be part-updated)"
    STRENGTH_SEND_RERUNNABLE = ("strength send failed, nothing reached the GM2: reconnect Speediance in the app first"
                                " (backend/README.md, 'Failed strength send: rerun that evening', step 2)")
    STRENGTH_SEND_NEEDS_FIX = ("strength send failed, nothing reached the GM2, and a rerun would fail the same way:"
                               " it needs a code fix; do the day's workout from Today")
    STRENGTH_SEND_UNSURE = ("strength send failed and may have reached the GM2: check the Speediance app first"
                            " (backend/README.md, 'Nightly push to the GM2')")
    STRENGTH_NO_EXERCISES = ("tomorrow's strength day has no exercises: fill them with"
                             " `python -m backend.plan_generation --strength-only`")
    STRENGTH_OFF_SHORTLIST = ("tomorrow's strength workout uses an exercise off her shortlist: a code fix, not a rerun;"
                              " do the day's workout from Today")
    UNEXPECTED = "unexpected error"


RERUNNABLE = {Reason.STRENGTH_SEND_RERUNNABLE, Reason.STRENGTH_NO_EXERCISES}  # a rerun that evening can send it


@dataclass
class FailureReport:
    """Every reason a night failed, in the order they happened. `night` is the day the check ran for."""
    user_id: str | None = None
    night: date | None = None
    reasons: list[tuple[Reason, str | None]] = field(default_factory=list)

    def add(self, reason: Reason, detail: str | None = None) -> None:
        """Record a reason once: the same failure seen again (raised on to `main`) is skipped."""
        if all(reason is not seen for seen, _ in self.reasons):
            self.reasons.append((reason, detail))


def reason_for(error: Exception, stage_name: str | None) -> tuple[Reason, str | None]:
    """The fixed reason for an error, and a detail that's only a type or stage name."""
    from backend.nightly import CorosSyncError, PlannerError  # nightly imports this module

    if isinstance(error, SecretsError):
        return Reason.SECRET, None
    if isinstance(error, (TursoError, sqlite3.Error)):
        return Reason.DATABASE, type(error).__name__
    if isinstance(error, CorosWriteError):
        return Reason.COROS_WRITE, None
    if isinstance(error, CorosSyncError):
        return Reason.COROS_SYNC, type(error.__cause__).__name__ if error.__cause__ else None
    if isinstance(error, PlannerError):
        return Reason.PLANNER, None
    if isinstance(error, WeeklySplitError):
        return Reason.WEEKLY_SPLIT, None
    if isinstance(error, StrengthPushError):
        if error.kind == "no_exercises":
            return Reason.STRENGTH_NO_EXERCISES, None
        if error.kind == "off_shortlist":
            return Reason.STRENGTH_OFF_SHORTLIST, None
        if error.exit_code in RERUN_FIXES_EXITS:
            return Reason.STRENGTH_SEND_RERUNNABLE, None
        if error.exit_code in NOTHING_CREATED_EXITS:
            return Reason.STRENGTH_SEND_NEEDS_FIX, None
        return Reason.STRENGTH_SEND_UNSURE, None
    if isinstance(error, CorosLoginMissingError):
        return Reason.COROS_LOGIN_MISSING, None
    if isinstance(error, NoSingleUserError):
        return Reason.NO_SINGLE_USER, None
    if isinstance(error, (CliError, AccountLoginsError)):
        return Reason.UNEXPECTED, type(error).__name__
    if stage_name == "COROS read":
        return Reason.STOPPED_BEFORE_SYNC, type(error).__name__
    return Reason.UNEXPECTED, f"{stage_name} · {type(error).__name__}" if stage_name else type(error).__name__


def alarm_message(short_id: str | None, reasons: list[tuple[Reason, str | None]], night: date | None,
                  now: datetime) -> tuple[str, str]:
    """The failure email's subject and body. A strength send that can still go says until when, on the night only."""
    who, subject = "the only user", "Cadence nightly check failed"
    if short_id:
        who, subject = f"user {short_id}", f"{subject} [{short_id}]"
    parts = [reason.value + (f" ({detail})" if detail else "") for reason, detail in reasons]
    lines = [f"Cadence nightly check failed for {who}: {'. '.join(parts)}."]
    if any(reason in RERUNNABLE for reason, _ in reasons):
        if night is not None and now.astimezone(MELBOURNE).date() == night:
            lines.append(f"Tomorrow's strength workout can still go: rerun after {NIGHTLY_CHECK_HOUR}:00 and before"
                         " midnight Melbourne time tonight (steps: backend/README.md, 'Failed strength send: rerun that evening').")
        else:
            lines.append("Too late to rerun for that strength workout: it won't reach the GM2 on its own.")
    lines.append(f"Logs: {LOGS_COMMAND}")
    return subject, "\n\n".join(lines)
