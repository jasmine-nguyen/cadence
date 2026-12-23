"""Usage limits on paid coach jobs for people who aren't exempt, recorded in `coach_usage` (migration 0033).

Each job a person starts from the app (a plan build; a check-in, pace change or strength fill) claims a place in the
same batch that starts it (`claim_statement`), and the claim's own write checks the limits, so two starts at once
can't both take the last place: a reached limit rolls the whole batch back. `limit_refusal` then says which limit and
the Melbourne day it lifts. People on the secret's `CADENCE_INVITED_EMAILS` are exempt: never read, counted or
refused. Days and months are counted in Melbourne time. Never logs or returns an email.
"""

import sqlite3
import uuid
from datetime import date, datetime, timedelta

from backend.db import Database, TursoSqlError
from backend.user_time_zone import local_midnight, local_today, utc_stamp  # zone None: Melbourne

PLAN_BUILDS_PER_PERSON = 2  # plan builds a person may start in any ROLLING_DAYS
OTHER_JOBS_PER_PERSON = 4  # check-ins, pace changes and strength fills, together, in any ROLLING_DAYS
ROLLING_DAYS = 30  # counted by Melbourne date: today and the 29 days before
MONTHLY_CAP = 30  # coach jobs of everyone not exempt, together, in a Melbourne calendar month
OTHER_JOB_KINDS = ("check_in", "pace_change", "strength_fill")

# kind -> (the kinds counted with it, the personal limit, its refusal code); a Sunday review has only the cap.
_PERSONAL_LIMITS = {
    "plan_build": (("plan_build",), PLAN_BUILDS_PER_PERSON, "plan_build_limit"),
    **{kind: (OTHER_JOB_KINDS, OTHER_JOBS_PER_PERSON, "coach_job_limit") for kind in OTHER_JOB_KINDS},
    "sunday_review": None,
}


class LimitReached(Exception):
    """A start refused by a usage limit (nothing saved); `refusal` is `limit_refusal`'s, for the app's reply."""

    def __init__(self, refusal: dict):
        super().__init__(refusal["code"])
        self.refusal = refusal


def exempt_emails(secrets: dict) -> frozenset[str]:
    """The people exempt from the limits: the secret's comma-separated `CADENCE_INVITED_EMAILS`, lowercased, blanks
    dropped (empty or missing: nobody)."""
    listed = secrets.get("CADENCE_INVITED_EMAILS") or ""
    return frozenset(email for part in listed.split(",") if (email := part.strip().lower()))


def is_exempt(email: str, exempt: frozenset[str]) -> bool:
    return email.lower() in exempt


def month_start(now: datetime) -> str:
    """The first moment of the Melbourne calendar month at `now`: jobs from then on count towards the shared cap."""
    return utc_stamp(local_midnight(None, local_today(None, now).replace(day=1)))


def _window_start(now: datetime) -> str:
    """The first moment a job counts towards a personal limit at `now`: Melbourne midnight, ROLLING_DAYS - 1 days
    before today."""
    return utc_stamp(local_midnight(None, local_today(None, now) - timedelta(days=ROLLING_DAYS - 1)))


def _counted_where(user_id: str, kinds: tuple[str, ...], now: datetime) -> tuple[str, tuple]:
    """The WHERE (with its args) for her jobs that count towards a personal limit at `now`."""
    marks = ", ".join("?" * len(kinds))
    return f"user_id = ? AND kind IN ({marks}) AND created_at >= ?", (user_id, *kinds, _window_start(now))


def _holds_night_sql(user_id: str, night: str) -> tuple[str, tuple]:
    """A SELECT (with its args) that finds a row when she already took `night`'s Sunday review place."""
    return "SELECT 1 FROM coach_usage WHERE user_id = ? AND kind = 'sunday_review' AND night = ?", (user_id, night)


def claim_statement(usage_id: str, user_id: str, kind: str, now: datetime, *, when_sql: str | None = None,
                    when_args: tuple = (), night: str | None = None) -> tuple[str, tuple]:
    """The INSERT that claims a place, for a start's batch. It writes nothing when `when_sql` is false or when her
    Sunday review on `night` already has its claim. A job's claim takes the job's id (`usage_id`), so
    `release_claim(job_id)` frees it. When a limit is reached it writes `allowed` NULL, which fails the batch: nothing
    in it is saved."""
    allowed_sql = "(SELECT COUNT(*) FROM coach_usage WHERE created_at >= ?) < ?"
    allowed_args = [month_start(now), MONTHLY_CAP]
    if personal := _PERSONAL_LIMITS[kind]:
        kinds, limit, _ = personal
        counted_sql, counted_args = _counted_where(user_id, kinds, now)
        allowed_sql += f" AND (SELECT COUNT(*) FROM coach_usage WHERE {counted_sql}) < ?"
        allowed_args += [*counted_args, limit]
    where, where_args = ["1"], []
    if night is not None:
        holds_sql, holds_args = _holds_night_sql(user_id, night)
        where.append(f"NOT EXISTS ({holds_sql})")
        where_args += holds_args
    if when_sql is not None:
        where.append(f"({when_sql})")
        where_args += when_args
    sql = ("INSERT INTO coach_usage (id, user_id, kind, night, allowed, created_at)"
           f" SELECT ?, ?, ?, ?, CASE WHEN {allowed_sql} THEN 1 END, ? WHERE {' AND '.join(where)}")
    return sql, (usage_id, user_id, kind, night, *allowed_args, utc_stamp(now), *where_args)


def limit_refusal(database: Database, user_id: str, kind: str, now: datetime, night: str | None = None) -> dict | None:
    """Why a limit stops her starting a `kind` job at `now`, else None: {code, availableFrom}, `code` plan_build_limit,
    coach_job_limit or monthly_limit and `availableFrom` the Melbourne day it lifts, plus {limit, windowDays} for her
    own limits. Read-only. Her own limit is checked first; when the monthly cap is reached too, the one that lifts
    later is given (her own on a tie). A Sunday review she already took `night`'s place for is never refused. Says
    nothing about other people's use beyond the month's cap being reached."""
    statements = [("SELECT COUNT(*) AS used FROM coach_usage WHERE created_at >= ?", (month_start(now),))]
    personal = _PERSONAL_LIMITS[kind]
    if personal:
        kinds, _, _ = personal
        counted_sql, counted_args = _counted_where(user_id, kinds, now)
        statements.append((f"SELECT created_at FROM coach_usage WHERE {counted_sql} ORDER BY created_at", counted_args))
    elif night is not None:
        statements.append(_holds_night_sql(user_id, night))
    [month_use], *rest = database.read_many(statements)
    if night is not None and rest[0]:
        return None  # a rerun: that place is already paid for
    refusals = []
    if personal:
        _, limit, code = personal
        [counted] = rest
        if len(counted) >= limit:  # a place frees when the job that brings her under the limit leaves the window
            freed = datetime.fromisoformat(counted[len(counted) - limit]["created_at"])
            lifts = local_today(None, freed) + timedelta(days=ROLLING_DAYS)
            refusals.append((lifts, {"code": code, "limit": limit, "windowDays": ROLLING_DAYS}))
    if month_use["used"] >= MONTHLY_CAP:
        this_month = local_today(None, now).replace(day=1)
        refusals.append(((this_month + timedelta(days=32)).replace(day=1), {"code": "monthly_limit"}))
    if not refusals:
        return None
    lifts, refusal = max(refusals, key=lambda each: each[0])  # the first of equals: her own limit
    return {**refusal, "availableFrom": lifts.isoformat()}


def save_with_claim(database: Database, statements: list, usage_id: str, user_id: str, kind: str, now: datetime, *,
                    limits_exempt: bool, read: tuple[str, tuple] | None = None, **claim) -> list[dict]:
    """Save `statements` in one batch, with her claim `usage_id` (`claim_statement`'s options in `claim`) after them
    unless she's exempt, and return `read`'s rows. Raises LimitReached (nothing saved) when a limit
    stopped it, and re-raises any other failure."""
    reads = [read] if read else []
    if limits_exempt:
        return database.batch([*statements, *reads])
    try:
        return database.batch([*statements, claim_statement(usage_id, user_id, kind, now, **claim), *reads])
    except (sqlite3.IntegrityError, TursoSqlError):
        if refusal := limit_refusal(database, user_id, kind, now):
            raise LimitReached(refusal) from None
        raise


def take_sunday_review(database: Database, user_id: str, today: date, now: datetime) -> bool:
    """Take tonight's Sunday review place under the monthly cap (kept if she already has it); False when it's full."""
    try:
        save_with_claim(database, [], str(uuid.uuid4()), user_id, "sunday_review", now, limits_exempt=False,
                        night=today.isoformat())
    except LimitReached:
        return False
    return True


def release_claim(database: Database, usage_id: str) -> None:
    """Give a claimed place back: only for a job whose Lambda never started (Claude was never called).
    Someone exempt has no place, so nothing changes."""
    database.execute("DELETE FROM coach_usage WHERE id = ?", (usage_id,))
