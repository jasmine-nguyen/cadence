"""Shared setup for the coach jobs the plan-build Lambda runs for her (check-ins and pace changes)."""

from datetime import date, datetime, timezone

from tests.support.account_logins import SECRET_WITH_OLD_LOGINS

COACH_JOB_SECRET = dict(SECRET_WITH_OLD_LOGINS, CLAUDE_API_KEY="sk-test-not-real")
# Wednesday 25 Nov, plan week 2 of a plan starting Mon 16 Nov; 12:00 in Melbourne.
WEDNESDAY = date(2026, 11, 25)
WEDNESDAY_NOON = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)


def job_status(database, table: str, job_id: str) -> str:
    """A check-in's or pace change's status (`table`: check_ins or pace_changes)."""
    assert table in ("check_ins", "pace_changes")
    return database.execute(f"SELECT status FROM {table} WHERE id = ?", (job_id,))[0]["status"]
