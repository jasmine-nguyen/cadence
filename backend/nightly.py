"""Nightly run: all coaching logic lives here. No AWS knowledge (handler.py wraps it for Lambda).

Reads the current plan's weekly split (stopping on a week with no rest day), then compares
today's (Melbourne) planned workouts with the activities COROS recorded today and the calendar
links it made between them, saves each workout's result (done with its actuals, or missed) and
each unplanned run as a done one-off workout, and decides whether the planner is needed. Nothing is written to COROS, except on the night a pause
ends: it resumes the plan and syncs the calendar. Today only: a run finished
after the 22:00 check stays missed unless the check is rerun for that day.

Run from the repo root:  python -m backend.nightly
"""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from backend.cli_errors import fail
from backend.calendar_sync import sync_calendar
from backend.coros_client import MELBOURNE, CorosSession, CorosWriteError
from backend.db import Database, TursoError, backend_name, connect, only_user_id
from backend.plan_pause import read_pause_state, resume_if_due
from backend.planned_workouts import read_day_workouts
from backend.secrets import SecretsError, get_secrets
from backend.weekly_split import WeeklySplit, WeeklySplitError, read_weekly_split
from backend.workout_comparison import DayComparison, compare_day, needs_planner
from backend.workout_results import save_day_results


class CorosSyncError(Exception):
    """The calendar sync after an automatic resume failed. Holds only the original error's type name."""


@dataclass
class NightlyResult:
    comparison: DayComparison
    needs_planner: bool
    weekly_split: WeeklySplit | None

    def summary(self) -> str:
        """Counts and the planner decision only: no titles, minutes or health data (it goes to the logs)."""
        statuses = [o.status for o in self.comparison.outcomes]
        counts = ", ".join(f"{statuses.count(s)} {s}" for s in ("completed", "partial", "missed"))
        planner = "planner needed" if self.needs_planner else "planner not needed"
        return f"{counts}, {len(self.comparison.extras)} extra; {planner}"


def _minutes(value) -> str:
    return "?" if value is None else f"{value:g}"


def run_nightly(database: Database, creds: dict, user_id: str, today: date) -> NightlyResult:
    """Compare today's plan with today's COROS activities and save each workout's result.

    Prints the weekly split, one line per outcome and extra, then the saved counts. Rerunning on the
    same day is safe: it writes the same values, and only ever turns missed into done.
    """
    split = read_weekly_split(database, user_id)
    if split is None:
        print("weekly split: no active plan")
    else:
        print(f"weekly split: {split.run_days} run, {split.strength_days} strength, {split.rest_days} rest")
    pause = read_pause_state(database, user_id, today)
    planned = read_day_workouts(database, user_id, today.isoformat())
    coros = CorosSession(creds)  # one sign-in for both reads
    comparison = compare_day(planned, coros.list_activities(today), coros.list_linked_activity_ids(today))
    for o in comparison.outcomes:
        print(f"{o.status} {o.title} ({_minutes(o.planned_min)} → {_minutes(o.actual_min)} min)")
    for a in comparison.extras:
        print(f"extra {a['sport_name']} {_minutes(a['minutes'])} min")
    save_day_results(database, user_id, comparison, today)
    missed = sum(o.status == "missed" for o in comparison.outcomes)
    runs = len(comparison.unplanned_runs)
    print(f"saved: {len(comparison.outcomes) - missed} done, {missed} missed, {runs} unplanned run(s)")

    result = NightlyResult(comparison, not pause.paused and needs_planner(comparison, today), split)
    if pause.paused:
        print(f"run_nightly: plan paused since {pause.paused_on or 'an unknown date'}, no planner call")
        resumed = resume_if_due(database, user_id, today, pause)
        if resumed:
            print(f"run_nightly: plan resumed from {resumed.first_day}: {resumed.moved} runs moved {resumed.shift_days} days later")
            if resumed.past_target:
                print("warning: the plan now ends after its target date")
            try:
                sync_calendar(database, creds, user_id, today)
            except CorosWriteError:
                raise
            except Exception as error:  # coros-mcp login or list errors: name the stage, keep their text out
                raise CorosSyncError(type(error).__name__) from error
        return result
    if not result.needs_planner:
        print("run_nightly: everything matches, no planner call")
        return result
    print("run_nightly: planner needed")
    # The adjustment card calls the planner here.
    return result


def main() -> NightlyResult:
    try:
        secrets = get_secrets()
    except SecretsError:
        fail("run_nightly: could not read secret")
    if not (secrets.get("COROS_EMAIL") and secrets.get("COROS_PASSWORD")):
        fail("run_nightly: COROS credentials missing")
    stage = "database"
    try:
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = only_user_id(database)
        if user_id is None:
            fail("run_nightly: expected exactly one user")
        stage = "COROS read"
        return run_nightly(database, secrets, user_id, datetime.now(MELBOURNE).date())
    except (TursoError, sqlite3.Error):
        fail("run_nightly: database request failed")
    except WeeklySplitError as error:  # only numbers, no secrets
        fail(f"run_nightly: {error}")
    except CorosWriteError:
        fail("run_nightly: COROS write failed")
    except CorosSyncError as error:  # only the original error's type name
        fail(f"run_nightly: COROS sync failed ({error})")
    except Exception as error:  # coros-mcp and network errors: their text may hold credentials
        fail(f"run_nightly: {stage} failed ({type(error).__name__})")


if __name__ == "__main__":
    main()
