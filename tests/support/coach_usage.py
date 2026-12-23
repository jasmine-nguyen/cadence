"""Usage-limit setup shared by the coach jobs' start tests: places already taken in `coach_usage`, and a read of them."""

from datetime import datetime, timedelta

from backend import coach_limits
from tests.support.core_rows import new_user


def take_places(database, user_id: str, kinds, now: datetime) -> list[str]:
    """Claim one place per kind for her, one day apart, ending the day before `now` (all within the 30 days). Returns
    the places' ids."""
    claims = [coach_limits.claim_statement(user_id, kind, now - timedelta(days=days_back))
              for days_back, kind in enumerate(kinds, start=1)]
    database.batch([statement for _, statement in claims])
    return [usage_id for usage_id, _ in claims]


def usage_kinds(database, user_id: str) -> list[tuple[str, str]]:
    """Her claimed places as (kind, id), oldest first; a job's place has the job's id."""
    return [(row["kind"], row["id"]) for row in database.execute(
        "SELECT kind, id FROM coach_usage WHERE user_id = ? ORDER BY created_at", (user_id,))]


def fill_the_month(database, now: datetime) -> None:
    """Someone else (a new person, not exempt) takes every place left under the shared monthly cap at `now`."""
    someone_else = new_user(database)
    [taken] = database.execute("SELECT COUNT(*) AS n FROM coach_usage WHERE month = ?",
                               (coach_limits.usage_month(now),))
    database.batch([coach_limits.claim_statement(someone_else, "sunday_review", now)[1]
                    for _ in range(coach_limits.MONTHLY_CAP - taken["n"])])
