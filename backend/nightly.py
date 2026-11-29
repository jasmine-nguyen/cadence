"""Nightly run: all coaching logic lives here. No AWS knowledge (handler.py wraps it for Lambda).

Reads the current plan's weekly split (stopping on a week with no rest day), then compares
today's (Melbourne) planned workouts with the activities COROS recorded today and the calendar
links it made between them, saves each workout's result (done with its actuals, start time and per-km
splits, or missed) and each unplanned run as a done one-off workout (a failed lap read saves the run
without splits), and decides whether the planner is needed. On a flagged night with an active plan it
asks the planner and saves its checked changes (once a night). Every night
that isn't paused (including the night a pause ends, after resuming the plan) then syncs the COROS
calendar for tomorrow plus 6 days; a paused night writes nothing to COROS. A failed planner call still
syncs the unchanged week, then fails the night (`PlannerError`) so the alarm emails. Today only: a run finished
after the 22:00 check stays missed unless the check is rerun for that day.

Run from the repo root:  python -m backend.nightly
"""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from backend.calendar_sync import sync_calendar
from backend.cli_errors import CliError, CliStage, cli_failures, resolve_user_id
from backend.coros_client import MELBOURNE, CorosSession, CorosWriteError
from backend.db import Database, TursoError, backend_name, connect
from backend.plan_adjustment import adjust_tonight
from backend.plan_pause import read_pause_state, resume_if_due
from backend.planned_workouts import read_day_workouts
from backend.secrets import get_secrets
from backend.weekly_split import WeeklySplit, WeeklySplitError, read_weekly_split
from backend.workout_comparison import DayComparison, compare_day, needs_planner
from backend.workout_results import save_day_results


class CorosSyncError(Exception):
    """The nightly calendar sync failed. Its message names only the original error's type."""


class PlannerError(Exception):
    """The nightly planner call failed. Its message names only the failure status."""


@dataclass
class NightlyResult:
    comparison: DayComparison
    needs_planner: bool
    weekly_split: WeeklySplit | None
    changes: int | None = None  # saved plan changes; None when the planner wasn't asked

    def summary(self) -> str:
        """Counts and the planner decision only: no titles, minutes or health data (it goes to the logs)."""
        statuses = [o.status for o in self.comparison.outcomes]
        counts = ", ".join(f"{statuses.count(s)} {s}" for s in ("completed", "partial", "missed"))
        planner = "planner needed" if self.needs_planner else "planner not needed"
        changes = "" if self.changes is None else f", {self.changes} changes"
        return f"{counts}, {len(self.comparison.extras)} extra; {planner}{changes}"


def _minutes(value) -> str:
    return "?" if value is None else f"{value:g}"


def run_nightly(database: Database, creds: dict, user_id: str, today: date, client=None,
                stage: CliStage | None = None) -> NightlyResult:
    """Compare today's plan with today's COROS activities and save each workout's result.

    Prints the weekly split, one line per outcome and extra, then the saved counts. Rerunning on the
    same day is safe: it writes the same values, and only ever turns missed into done, and the planner
    is asked at most once a night. `client` is the Claude client (tests); `stage` names main's error stage.
    """
    split = read_weekly_split(database, user_id)
    if split is None:
        print("weekly split: no active plan")
    else:
        print(f"weekly split: {split.describe()}")
    pause = read_pause_state(database, user_id)
    planned = read_day_workouts(database, user_id, today.isoformat())
    coros = CorosSession(creds)  # one sign-in for both reads
    comparison = compare_day(planned, coros.list_activities(today), coros.list_linked_activity_ids(today))
    for o in comparison.outcomes:
        print(f"{o.status} {o.title} ({_minutes(o.planned_min)} → {_minutes(o.actual_min)} min)")
    for a in comparison.extras:
        print(f"extra {a['sport_name']} {_minutes(a['minutes'])} min")
    save_day_results(database, user_id, comparison, today, _read_splits(coros, comparison))
    missed = sum(o.status == "missed" for o in comparison.outcomes)
    runs = len(comparison.unplanned_runs)
    print(f"saved: {len(comparison.outcomes) - missed} done, {missed} missed, {runs} unplanned run(s)")

    result = NightlyResult(comparison, not pause.paused and needs_planner(comparison, today), split)
    if pause.paused:
        print(f"run_nightly: plan paused since {pause.paused_on or 'an unknown date'}, no planner call")
        resumed = resume_if_due(database, user_id, today, pause)
        if not resumed:
            return result  # a paused plan's runs stay off COROS: no sync
        print(f"run_nightly: plan resumed from {resumed.first_day}: {resumed.moved} runs moved {resumed.shift_days} days later")
        if resumed.past_target:
            print("warning: the plan now ends after its target date")
    elif not result.needs_planner:
        print("run_nightly: everything matches, no planner call")
    planner_failure = None
    if result.needs_planner:
        print("run_nightly: planner needed")
        if stage is not None:
            stage.name = "planner"
        planner_failure = _adjust_tonight(database, creds, user_id, today, comparison, coros, client, result)
    _sync_calendar(database, creds, user_id, today, coros)  # after the adjustment: the watch gets the new week
    if planner_failure:
        raise PlannerError(f"planner failed (status={planner_failure})")
    return result


def _adjust_tonight(database: Database, creds: dict, user_id: str, today: date, comparison: DayComparison,
                    coros: CorosSession, client, result: NightlyResult) -> str | None:
    """Ask the planner and print what it changed (no reasons). Returns the failure status, or None."""
    outcome = adjust_tonight(database, creds, user_id, today, comparison, coros, client)
    if not outcome.ok:
        return outcome.status
    if outcome.skipped_reason:
        print(f"run_nightly: {outcome.skipped_reason}, no planner call")
        return None
    result.changes = len(outcome.changes)
    if not outcome.changes:
        print("run_nightly: no change")
    for change in outcome.changes:
        print(f"adjusted: {change['action']} {change['kind']} {change.get('from_date') or '-'} → {change['date']}")
    return None


def _read_splits(coros: CorosSession, comparison: DayComparison) -> dict[str, list[dict]]:
    """Per-km splits for each done and unplanned run: activity id → splits. A failed read is left out."""
    runs = [o.activity for o in comparison.outcomes if o.activity] + list(comparison.unplanned_runs)
    splits = {}
    for activity in runs:
        try:
            activity_id = str(activity["activity_id"])
            splits[activity_id] = coros.list_activity_splits(activity_id, activity["sport_type"])
        except Exception:  # never fails the night; COROS text and split data stay out of the logs
            print("splits: not available for one run")
    return splits


def _sync_calendar(database: Database, creds: dict, user_id: str, today: date, coros: CorosSession) -> None:
    try:
        sync_calendar(database, creds, user_id, today, coros=coros)
    except (CorosWriteError, TursoError, sqlite3.Error):  # main reports these with their own fixed messages
        raise
    except Exception as error:  # coros-mcp login or list errors: name the stage, keep their text out
        raise CorosSyncError(f"COROS sync failed ({type(error).__name__})") from error


def main() -> NightlyResult:
    with cli_failures((WeeklySplitError, CorosSyncError, PlannerError), prefix="run_nightly: ") as stage:  # none holds secrets
        secrets = get_secrets()
        if not (secrets.get("COROS_EMAIL") and secrets.get("COROS_PASSWORD")):
            raise CliError("COROS credentials missing")
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, None, hint=None)  # no --user-id flag on the nightly run
        stage.name = "COROS read"
        return run_nightly(database, secrets, user_id, datetime.now(MELBOURNE).date(), stage=stage)


if __name__ == "__main__":
    main()
