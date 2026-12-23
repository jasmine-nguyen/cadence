"""Usage-limit setup shared by the coach jobs' start tests: places already taken in `coach_usage`, and a read of them."""

from datetime import datetime, timedelta

from backend import coach_limits


def take_places(database, user_id: str, kinds, now: datetime) -> None:
    """Claim one place per kind for her, one day apart, ending the day before `now` (all within the 30 days)."""
    for days_back, kind in enumerate(kinds, start=1):
        database.batch([coach_limits.claim_statement(user_id, kind, now - timedelta(days=days_back))[1]])


def usage_kinds(database, user_id: str) -> list[tuple[str, str | None]]:
    """Her claimed places as (kind, job_id), oldest first."""
    return [(row["kind"], row["job_id"]) for row in database.execute(
        "SELECT kind, job_id FROM coach_usage WHERE user_id = ? ORDER BY created_at", (user_id,))]


def fill_the_month(database, now: datetime) -> None:
    """Someone else (a new person, not exempt) takes every place left under the shared monthly cap at `now`."""
    from tests.support.core_rows import new_id, user_row

    someone_else = new_id()
    database.execute(*user_row(someone_else))
    [taken] = database.execute("SELECT COUNT(*) AS n FROM coach_usage WHERE month = ?",
                               (coach_limits.usage_month(now),))
    for _ in range(coach_limits.MONTHLY_CAP - taken["n"]):
        database.batch([coach_limits.claim_statement(someone_else, "sunday_review", now)[1]])
