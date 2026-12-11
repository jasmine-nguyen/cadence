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


def pause_plan(database, plan_id: str) -> None:
    """She pauses the plan on WEDNESDAY (e.g. while the coach answers)."""
    database.execute("UPDATE plans SET status = 'paused', paused_on = ? WHERE id = ?", (WEDNESDAY.isoformat(), plan_id))


def coros_sync_down(monkeypatch) -> None:
    """The worker's COROS sync fails: COROS can't be reached."""
    from backend import calendar_sync

    def coros_down(*args, **kwargs):
        raise ConnectionError("teamapi.coros.com unreachable")

    monkeypatch.setattr(calendar_sync, "sync_calendar", coros_down)


def no_job_seen_running(monkeypatch, module) -> None:
    """`module`'s start (check_in or pace_change) reads no coach job as running, as when two starts read at the same
    moment: only the one-running index can then refuse the second."""
    real = module.read_coach_state

    def nothing_running(*args, **kwargs):
        state = real(*args, **kwargs)
        return dict(state, jobs={code: False for code in state["jobs"]})

    monkeypatch.setattr(module, "read_coach_state", nothing_running)
