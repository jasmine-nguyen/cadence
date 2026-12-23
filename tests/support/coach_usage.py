"""Usage-limit setup shared by the coach jobs' start tests: places already taken in `coach_usage`, and a read of them."""

from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest

from backend import coach_limits
from tests.support.core_rows import new_id, new_user


def take_places(database, user_id: str, kinds, now: datetime) -> list[str]:
    """Claim one place per kind for her, one day apart, ending the day before `now` (all within the 30 days). Returns
    the places' ids."""
    ids = [new_id() for _ in kinds]
    database.batch([coach_limits.claim_statement(usage_id, user_id, kind, now - timedelta(days=days_back))
                    for days_back, (usage_id, kind) in enumerate(zip(ids, kinds), start=1)])
    return ids


@contextmanager
def refused_at_limit(code: str, available_from: str):
    """The start inside is refused by the usage limit `code`, which lifts on `available_from`."""
    with pytest.raises(coach_limits.LimitReached) as refused:
        yield
    assert (refused.value.refusal["code"], refused.value.refusal["availableFrom"]) == (code, available_from)


def usage_kinds(database, user_id: str) -> list[tuple[str, str]]:
    """Her claimed places as (kind, id), oldest first; a job's place has the job's id."""
    return [(row["kind"], row["id"]) for row in database.execute(
        "SELECT kind, id FROM coach_usage WHERE user_id = ? ORDER BY created_at", (user_id,))]


def fill_the_month(database, now: datetime) -> None:
    """Someone else (a new person, not exempt) takes every place left under the shared monthly cap at `now`."""
    someone_else = new_user(database)
    [taken] = database.execute("SELECT COUNT(*) AS n FROM coach_usage WHERE created_at >= ?",
                               (coach_limits.month_start(now),))
    database.batch([coach_limits.claim_statement(new_id(), someone_else, "sunday_review", now)
                    for _ in range(coach_limits.MONTHLY_CAP - taken["n"])])
