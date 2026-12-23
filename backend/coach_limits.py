"""Usage limits on paid coach jobs for people who aren't exempt, recorded in `coach_usage` (migration 0033).

Each job a person starts from the app (a plan build; a check-in, pace change or strength fill) claims a place in the
same batch that starts it (`claim_statement`), and the claim's own write checks the limits, so two starts at once
can't both take the last place: a reached limit rolls the whole batch back. `limit_refusal` then says which limit and
the Melbourne day it lifts. People on the secret's `CADENCE_INVITED_EMAILS` are exempt: never read, counted or
refused. Days and months are counted in Melbourne time. Never logs or returns an email.
"""

import sqlite3
import uuid
from datetime import date, datetime, time, timedelta

from backend.db import Database, TursoSqlError
from backend.plan_generation_runs import utc_stamp  # every created_at's format, so stamps compare as text
from backend.user_time_zone import user_zone

PLAN_BUILDS_PER_PERSON = 2  # plan builds a person may start in any ROLLING_DAYS
OTHER_JOBS_PER_PERSON = 4  # check-ins, pace changes and strength fills, together, in any ROLLING_DAYS
ROLLING_DAYS = 30  # counted by Melbourne date: today and the 29 days before
MONTHLY_CAP = 30  # coach jobs of everyone not exempt, together, in a Melbourne calendar month
OTHER_JOB_KINDS = ("check_in", "pace_change", "strength_fill")

_MELBOURNE = user_zone(None)
# kind -> (the kinds counted with it, the personal limit, its refusal code); a Sunday review has only the cap.
_PERSONAL_LIMITS = {
    "plan_build": (("plan_build",), PLAN_BUILDS_PER_PERSON, "plan_build_limit"),
    **{kind: (OTHER_JOB_KINDS, OTHER_JOBS_PER_PERSON, "coach_job_limit") for kind in OTHER_JOB_KINDS},
    "sunday_review": None,
}
_JOB_TABLES = ("plan_generation_runs", "check_ins", "pace_changes")


class LimitReached(Exception):
    """A start refused by a usage limit (nothing saved): `code` is plan_build_limit, coach_job_limit or
    monthly_limit, `available_from` the Melbourne day (YYYY-MM-DD) it lifts."""

    def __init__(self, refusal: dict):
        super().__init__(refusal["code"])
        self.code = refusal["code"]
        self.available_from = refusal["availableFrom"]


def parse_exempt_emails(raw: str | None) -> frozenset[str]:
    """The secret's comma-separated list of people exempt from the limits, lowercased, blanks dropped (empty or
    missing: nobody)."""
    return frozenset(email for part in (raw or "").split(",") if (email := part.strip().lower()))


def is_exempt(email: str, exempt_emails: frozenset[str]) -> bool:
    return bool(email) and email.lower() in exempt_emails


def usage_month(now: datetime) -> str:
    """The Melbourne calendar month (YYYY-MM) at `now`."""
    return now.astimezone(_MELBOURNE).strftime("%Y-%m")


def _window_start(now: datetime) -> str:
    """The first moment a job counts towards a personal limit at `now`: Melbourne midnight, ROLLING_DAYS - 1 days
    before today."""
    first_day = now.astimezone(_MELBOURNE).date() - timedelta(days=ROLLING_DAYS - 1)
    return utc_stamp(datetime.combine(first_day, time.min, tzinfo=_MELBOURNE))


def _melbourne_date(stamp: str) -> date:
    return datetime.fromisoformat(stamp).astimezone(_MELBOURNE).date()


def _in_list(values) -> str:
    return ", ".join("?" * len(values))


def claim_statement(user_id: str, kind: str, now: datetime, *, job_table: str | None = None,
                    job_id: str | None = None, when_sql: str | None = None, when_args: tuple = (),
                    night: str | None = None) -> tuple[str, tuple[str, tuple]]:
    """(the claim's id, its INSERT) for a start's batch. It writes nothing when `job_table` has no row `job_id`
    (the job's own insert lost its one-running conflict), when `when_sql` is false, or when this job (or her Sunday
    review on `night`) already has its claim; a job's claim takes the job's id, so `release_claim(job_id)` frees it.
    When a limit is reached it writes `allowed` NULL, which fails the batch: nothing in it is saved."""
    if kind not in _PERSONAL_LIMITS:
        raise ValueError("unknown coach job kind")
    usage_id = job_id or str(uuid.uuid4())
    month = usage_month(now)
    allowed_sql, allowed_args = "(SELECT COUNT(*) FROM coach_usage WHERE month = ?) < ?", [month, MONTHLY_CAP]
    if personal := _PERSONAL_LIMITS[kind]:
        kinds, limit, _ = personal
        allowed_sql += (f" AND (SELECT COUNT(*) FROM coach_usage WHERE user_id = ? AND kind IN ({_in_list(kinds)})"
                        " AND created_at >= ?) < ?")
        allowed_args += [user_id, *kinds, _window_start(now), limit]
    source, where, where_args = "", ["1"], []
    if job_table is not None:
        if job_table not in _JOB_TABLES:  # the table name goes into the SQL: only fixed names
            raise ValueError("not a coach job table")
        source = f" FROM {job_table}"
        where.append(f"{job_table}.id = ?")
        where_args.append(job_id)
    if job_id is not None:
        where.append("NOT EXISTS (SELECT 1 FROM coach_usage WHERE id = ? OR job_id = ?)")
        where_args += [job_id, job_id]
    if night is not None:
        where.append("NOT EXISTS (SELECT 1 FROM coach_usage WHERE user_id = ? AND kind = 'sunday_review'"
                     " AND night = ?)")
        where_args += [user_id, night]
    if when_sql is not None:
        where.append(f"({when_sql})")
        where_args += list(when_args)
    # The WHERE is always there: SQLite would read ON CONFLICT after a bare SELECT ... FROM as a join.
    sql = ("INSERT INTO coach_usage (id, user_id, kind, job_id, month, night, allowed, created_at)"
           f" SELECT ?, ?, ?, ?, ?, ?, CASE WHEN {allowed_sql} THEN 1 END, ?{source} WHERE {' AND '.join(where)}"
           " ON CONFLICT DO NOTHING")
    args = (usage_id, user_id, kind, job_id, month, night, *allowed_args, utc_stamp(now), *where_args)
    return usage_id, (sql, args)


def limit_refusal(database: Database, user_id: str, kind: str, now: datetime) -> dict | None:
    """{code, availableFrom} when a limit stops her starting a `kind` job at `now`, else None. Read-only. Her own
    limit is checked first; when the monthly cap is reached too, the one that lifts later is given (her own on a
    tie). Says nothing about other people's use beyond the month's cap being reached."""
    month = usage_month(now)
    statements = [("SELECT COUNT(*) AS used FROM coach_usage WHERE month = ?", (month,))]
    personal = _PERSONAL_LIMITS[kind]
    if personal:
        kinds, _, _ = personal
        statements.append((f"SELECT created_at FROM coach_usage WHERE user_id = ? AND kind IN ({_in_list(kinds)})"
                           " AND created_at >= ? ORDER BY created_at", (user_id, *kinds, _window_start(now))))
    results = database.read_many(statements)
    refusals = []
    if personal:
        _, limit, code = personal
        counted = results[1]
        if len(counted) >= limit:  # a place frees when the job that brings her under the limit leaves the window
            lifts = _melbourne_date(counted[len(counted) - limit]["created_at"]) + timedelta(days=ROLLING_DAYS)
            refusals.append((lifts, code))
    if results[0][0]["used"] >= MONTHLY_CAP:
        this_month = now.astimezone(_MELBOURNE).date().replace(day=1)
        refusals.append(((this_month + timedelta(days=32)).replace(day=1), "monthly_limit"))
    if not refusals:
        return None
    lifts, code = max(refusals, key=lambda refusal: refusal[0])  # the first of equals: her own limit
    return {"code": code, "availableFrom": lifts.isoformat()}


def save_with_claim(database: Database, statements: list[tuple[str, tuple]], user_id: str, kind: str,
                    now: datetime) -> list[dict]:
    """Run a start's batch holding its claim; raises LimitReached (nothing saved) when a limit stopped it, and
    re-raises any other constraint failure."""
    try:
        return database.batch(statements)
    except (sqlite3.IntegrityError, TursoSqlError):
        if refusal := limit_refusal(database, user_id, kind, now):
            raise LimitReached(refusal) from None
        raise


def save_job_start(database: Database, insert: tuple[str, tuple], job_table: str, job_id: str, user_id: str,
                   kind: str, now: datetime, *, limits_exempt: bool) -> bool:
    """Save a coach job's running row (`insert`, ON CONFLICT DO NOTHING on its one-running index) in one batch with
    her claim unless she's exempt; True when the row was saved, False when a running one held the index (no claim
    either). Raises LimitReached, nothing saved, when a limit stops it."""
    if job_table not in _JOB_TABLES:  # the table name goes into the SQL: only fixed names
        raise ValueError("not a coach job table")
    statements = [insert]
    if not limits_exempt:
        statements.append(claim_statement(user_id, kind, now, job_table=job_table, job_id=job_id)[1])
    statements.append((f"SELECT id FROM {job_table} WHERE id = ?", (job_id,)))
    if limits_exempt:
        return bool(database.batch(statements))
    return bool(save_with_claim(database, statements, user_id, kind, now))


def release_claim(database: Database, usage_id: str) -> None:
    """Give a claimed place back: only for a job whose Lambda never started (Claude was never called)."""
    database.execute("DELETE FROM coach_usage WHERE id = ?", (usage_id,))
