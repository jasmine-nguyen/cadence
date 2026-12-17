"""Nightly run: all coaching logic lives here. No AWS knowledge (handler.py wraps it for Lambda).

Reads the current plan's weekly split (stopping on a week with no rest day), then compares
today's (Melbourne) planned workouts with the activities COROS recorded today and the calendar
links it made between them, saves each workout's result (done with its actuals, start time and per-km
splits, or missed) and each unplanned run as a done one-off workout (a failed lap read saves the run
without splits), saves a done benchmark's 5-minute distance (`save_benchmark_results`: strict lap match, nothing
saved on a mismatch or a failed read, never printed), saves the last 7 days' COROS recovery signals (one row a day, a rerun overwrites; a failed
read is noted by its error type, the days saved before are used and the night carries on), summarises them in plain
code (`summarise_recovery`, never printed), summarises her logged period starts the same way (`summarise_cycle`,
never printed), and decides whether the planner is needed (a Sunday, a plan run done only partly, an unplanned run,
poor recovery with a hard session, benchmark or long run in the next 3 days, late luteal or her period's first days
with a hard session or benchmark in the next 3 days), or a night
before her first run back from a resume after 14+ days without a run
(`read_return_from_break`). On a flagged night with an active plan it
asks the planner and saves its checked changes (not again once it changed the plan that night). A missed run, or a
plan run she skipped today, never flags the night on its own: on an unflagged night with an active plan, plain code
lets it go or moves a key run within its plan week (`handle_missed_run`; the skip reason is never printed); on a
flagged night the planner sees it (a skip with its reason). Every night then syncs the COROS
calendar for tomorrow plus 6 days: on the night a pause ends after resuming the plan, and on a paused
night by taking the paused plan's runs off the watch (the app's server pauses and resumes without a
COROS login, so this is where the watch catches up). A paused night never asks the planner; the night a return
date resumes the plan asks only after a long break. A failed planner call still
syncs the unchanged week, then fails the night (`PlannerError`) so the alarm emails. After the sync (even a failed
one; skipped after an error reading COROS, asking the planner or saving its change, which then fails the
night) it sends tomorrow's planned strength workout to the GM2 once (`push_strength_workouts`, recorded in
`strength_pushes`); a failed send, or tomorrow's strength day without exercises or with one off her shortlist,
fails the night after the sync (`StrengthPushError`), ranked below a sync or planner failure. Before that, a sent
strength day (today or yesterday) is marked done when the GM2 has a session with its exact name
(`mark_done_from_machine`; a failed read never fails the night). Today only: a run finished after the 22:00 check
stays missed unless the check is rerun for that day.

A practice run (`--practice`) reads and decides the same way, then prints what a real run would save,
resume, ask, change on COROS and send to the GM2 ("would …" lines, the GM2 through the tool's dry run) and writes
nothing. It never asks the planner.

Run from the repo root:  python -m backend.nightly [--practice]
"""

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from backend.benchmark_results import save_benchmark_results
from backend.calendar_sync import sync_calendar
from backend.cli_errors import CliStage, cli_failures, resolve_user_id, stored_coros_credentials
from backend.coros_client import MELBOURNE, CorosSession, CorosWriteError
from backend.db import Database, TursoError, backend_name, connect
from backend.menstrual_cycle import cycle_needs_coach, read_period_starts, summarise_cycle
from backend.missed_run_moves import handle_missed_run
from backend.plan_adjustment import PAUSED_MEANWHILE_REASON, SAVE_CONFLICT_REASON, adjust_tonight, planner_skip_reason
from backend.plan_pause import read_pause_state, read_return_from_break, resume_due, resume_if_due
from backend.planned_workouts import finish_past_plan, read_day_workouts, read_skipped_workouts
from backend.recovery_signals import (
    RECOVERY_WINDOW_DAYS, dated_days, poor_recovery_needs_coach, read_daily_signals, save_daily_signals, summarise_recovery,
)
from backend.secrets import get_secrets
from backend.strength_pushes import StrengthPushError, mark_done_from_machine, push_strength_workouts
from backend.weekly_split import WeeklySplit, WeeklySplitError, read_weekly_split
from backend.workout_comparison import DayComparison, compare_day_with_coros, needs_planner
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
    # Saved plan changes (the coach's, or a plain-code missed-run move); None when neither saved.
    changes: int | None = None
    practice: bool = False  # a practice run: nothing saved, COROS unchanged

    def summary(self) -> str:
        """Counts and the planner decision only: no titles, minutes or health data (it goes to the logs)."""
        statuses = [o.status for o in self.comparison.outcomes]
        counts = ", ".join(f"{statuses.count(s)} {s}" for s in ("completed", "partial", "missed"))
        planner = "planner needed" if self.needs_planner else "planner not needed"
        changes = "" if self.changes is None else f", {self.changes} changes"
        return f"{counts}, {len(self.comparison.extras)} extra; {planner}{changes}"


PRACTICE_BANNER = "PRACTICE RUN: nothing is saved and COROS isn't changed"


def _minutes(value) -> str:
    return "?" if value is None else f"{value:g}"


def run_nightly(database: Database, creds: dict, user_id: str, today: date, client=None,
                stage: CliStage | None = None, practice: bool = False) -> NightlyResult:
    """Compare today's plan with today's COROS activities and save each workout's result.

    Prints the weekly split, one line per outcome and extra, then the saved counts. Rerunning on the
    same day is safe: it writes the same values, and only ever turns missed into done, and the planner
    isn't asked again once it changed the plan that night. `client` is the Claude client (tests); `stage` names main's error stage.
    `practice`: print "would …" lines instead of saving, resuming, asking the planner or writing to COROS.
    """
    split = read_weekly_split(database, user_id)
    if split is None:
        print("weekly split: no active plan")
    else:
        print(f"weekly split: {split.describe()}")
    pause = read_pause_state(database, user_id)
    planned = read_day_workouts(database, user_id, today.isoformat())
    skipped = read_skipped_workouts(database, user_id, today.isoformat(), today.isoformat())  # reasons never printed
    planner_failure = None
    first_failure = None  # a COROS read, planner or save error: raised after the GM2 push
    try:
        coros = CorosSession(creds)  # one sign-in for both reads
        comparison = compare_day_with_coros(coros, planned, today)
        for o in comparison.outcomes:
            print(f"{o.status} {o.title} ({_minutes(o.planned_min)} → {_minutes(o.actual_min)} min)")
        for a in comparison.extras:
            print(f"extra {a['sport_name']} {_minutes(a['minutes'])} min")
        if not practice:
            save_day_results(database, user_id, comparison, today, _read_splits(coros, comparison))
        for line in mark_done_from_machine(database, creds, user_id, today, dry_run=practice):
            print(line)  # counts only; reads the GM2 only after a sent workout for today or yesterday
        missed = sum(o.status == "missed" for o in comparison.outcomes)
        runs = len(comparison.unplanned_runs)
        saved = "would save" if practice else "saved"
        skips = f", {len(skipped)} skipped" if skipped else ""
        print(f"{saved}: {len(comparison.outcomes) - missed} done, {missed} missed{skips}, {runs} unplanned run(s)")
        if finish_past_plan(database, user_id, today, dry_run=practice):  # after today's results: none left planned
            print(f"run_nightly: {'would mark' if practice else 'marked'} the plan finished (past its target date)")
        for status in save_benchmark_results(database, coros, user_id, planned, comparison, dry_run=practice):
            print(f"benchmark: {status}")  # never the distance: health data
        daily_signals = _read_daily_signals(coros, today)
        if daily_signals is not None and practice:
            print(f"would save daily signals for {len(dated_days(daily_signals))} days")
        elif daily_signals is not None:
            save_daily_signals(database, user_id, daily_signals, datetime.now(MELBOURNE))
        if daily_signals is None:  # tonight's read failed: judge the days saved on earlier nights
            daily_signals = read_daily_signals(database, user_id,
                                               today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today)
        recovery = summarise_recovery(daily_signals, today)  # never printed: health data
        cycle = summarise_cycle(read_period_starts(database, user_id), today)  # never printed: health data

        flagged = needs_planner(comparison, today,
                                poor_recovery=poor_recovery_needs_coach(database, user_id, today, recovery),
                                period_ease=cycle_needs_coach(database, user_id, today, cycle))
        result = NightlyResult(comparison, not pause.paused and flagged, split, practice=practice)
        resumed = None
        if pause.paused:
            print(f"run_nightly: plan paused since {pause.paused_on or 'an unknown date'}")
            if practice and resume_due(today, pause):
                print(f"would resume the plan from {today + timedelta(days=1)}")
                print("calendar preview skipped: the runs would move first")
                return result
            resumed = None if practice else resume_if_due(database, user_id, today, pause)
            if resumed:
                print(f"run_nightly: plan resumed from {resumed.first_day}: {resumed.moved} runs moved"
                      f" {resumed.shift_days} days later")
                if resumed.past_target:
                    print("warning: the plan now ends after its target date")
            # Not resumed: the sync below takes the paused plan's runs off the watch (an app pause has no COROS login).
        back = None if pause.paused and not resumed else read_return_from_break(database, user_id, today)
        # A resume night asks only after a long break: `flagged` was decided while the plan was paused.
        result.needs_planner = back is not None if pause.paused else flagged or back is not None
        if back is not None:
            print("run_nightly: back after a long break, planner needed")
        elif pause.paused:
            print("run_nightly: no planner call")
        elif not result.needs_planner:
            _apply_missed_run_rule(database, user_id, today, comparison, skipped, recovery, cycle, result,
                                   practice)
        if result.needs_planner and practice:
            _preview_planner(database, user_id)
        elif result.needs_planner:
            print("run_nightly: planner needed")
            if stage is not None:
                stage.name = "planner"
            planner_failure = _adjust_tonight(database, creds, user_id, today, comparison, client, result)
    except Exception as error:  # the GM2 still gets tomorrow's workout
        if practice:
            raise
        first_failure = error
    sync_failure = None
    if first_failure is None:  # after a failed read or save there's no checked week to sync
        try:
            _sync_calendar(database, creds, user_id, today, coros, practice)  # after the adjustment: the new week
        except (CorosSyncError, CorosWriteError) as error:  # the GM2 still gets tomorrow's workout
            sync_failure = error
    failure = first_failure or sync_failure  # the first to fail is the one reported
    failed_stage = stage.name if stage is not None else None
    if stage is not None:
        stage.name = "strength push"
    try:
        push_failure = _push_strength(database, creds, user_id, today, practice)
    except Exception as error:
        if failure is None:
            raise
        print(f"run_nightly: strength push failed ({type(error).__name__})")  # its text may hold her details
    if failure is not None:  # the watch first: it's what she runs from
        if stage is not None:
            stage.name = failed_stage  # main names the step that failed, not the push
        raise failure
    if planner_failure:
        raise PlannerError(f"planner failed (status={planner_failure})")
    if push_failure:
        raise push_failure
    return result


def _apply_missed_run_rule(database: Database, user_id: str, today: date, comparison: DayComparison,
                           skipped: list[dict], recovery: dict | None, cycle: dict | None, result: NightlyResult,
                           practice: bool) -> None:
    """Today's missed or skipped plan run on an unflagged night, in plain code (`handle_missed_run`), and its one
    line: never the skip reason, recovery or cycle, so a let-go line doesn't say why."""
    outcome = handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle,
                                datetime.now(MELBOURNE), dry_run=practice)
    if outcome.action == "changed_meanwhile":
        print("run_nightly: the plan changed meanwhile (another change saved first); nothing saved")
        return
    status, to_date = outcome.status, outcome.to_date
    real, practice_line = {
        "none": ("everything matches", "everything matches"),
        "already_adjusted": ("already adjusted tonight", "already adjusted tonight"),
        "let_go": (f"{status} run let go", f"would let the {status} run go"),
        "no_day": (f"{status} key run has no day left this week, let go",
                   f"{status} key run has no day left this week, would let it go"),
        "moved": (f"{status} key run moved {today} → {to_date}",
                  f"{status} key run would move {today} → {to_date}"),
    }[outcome.action]
    print(f"run_nightly: {practice_line if practice else real}, no planner call")
    if outcome.action == "moved" and not practice:
        result.changes = 1


def _push_strength(database: Database, creds: dict, user_id: str, today: date,
                   practice: bool) -> StrengthPushError | None:
    """Send tomorrow's strength workout to the GM2 and print its lines; the failure, raised after the sync."""
    try:
        lines = push_strength_workouts(database, creds, user_id, today, dry_run=practice)
    except StrengthPushError as error:
        print(f"run_nightly: {error}")
        return error
    for line in lines:
        print(line)
    return None


def _preview_planner(database: Database, user_id: str) -> None:
    """A practice run's planner line: the same skip rules as a real run, and never a call."""
    skip = planner_skip_reason(database, user_id)
    if skip:
        print(f"run_nightly: {skip}, no planner call")
    else:
        print("would ask the planner (not asked in a practice run); the calendar preview below is the week before"
              " any change")


def _adjust_tonight(database: Database, creds: dict, user_id: str, today: date, comparison: DayComparison,
                    client, result: NightlyResult) -> str | None:
    """Ask the planner and print what it changed (no reasons; a cycle change prints as `ease`, so nothing about her
    cycle reaches the logs). Returns the failure status, or None."""
    outcome = adjust_tonight(database, creds, user_id, today, comparison, client)
    if not outcome.ok:  # printed now: a sync or push failure raised later would hide it
        print(f"run_nightly: planner failed (status={outcome.status})")
        return outcome.status
    if outcome.skipped_reason in (SAVE_CONFLICT_REASON, PAUSED_MEANWHILE_REASON):  # the coach was asked
        print(f"run_nightly: {outcome.skipped_reason}; nothing saved")
        return None
    if outcome.skipped_reason:
        print(f"run_nightly: {outcome.skipped_reason}, no planner call")
        return None
    result.changes = len(outcome.changes)
    if not outcome.changes:
        print("run_nightly: no change")
    for change in outcome.changes:
        kind = "ease" if change["kind"] == "period" else change["kind"]  # health data: the cycle never reaches logs
        print(f"adjusted: {change['action']} {kind} {change.get('from_date') or '-'} → {change['date']}")
    return None


def _read_splits(coros: CorosSession, comparison: DayComparison) -> dict[str, list[dict]]:
    """Per-km splits for each done and unplanned run: activity id → splits. A failed read is left out."""
    runs = [o.activity for o in comparison.outcomes if o.activity] + list(comparison.unplanned_runs)
    splits = {}
    for activity in runs:
        run_splits = read_run_splits(coros, activity)
        if run_splits is not None:
            splits[str(activity["activity_id"])] = run_splits
    return splits


def _read_daily_signals(coros: CorosSession, today: date) -> list[dict] | None:
    """The last `RECOVERY_WINDOW_DAYS` days' recovery signals, or None when the read fails (printed by error type only)."""
    try:
        return coros.list_daily_records(today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today)
    except Exception as error:  # never fails the night; COROS text and health data stay out of the logs
        print(f"daily signals: not available ({type(error).__name__})")
        return None


def read_run_splits(coros: CorosSession, activity: dict) -> list[dict] | None:
    """One run's per-km splits ([] without lap data), or None when the read fails (printed without detail)."""
    try:
        return coros.list_activity_splits(str(activity["activity_id"]), activity["sport_type"])
    except Exception:  # never fails the run; COROS text and split data stay out of the logs
        print("splits: not available for one run")
        return None


def _sync_calendar(database: Database, creds: dict, user_id: str, today: date, coros: CorosSession,
                   dry_run: bool = False) -> None:
    try:
        sync_calendar(database, creds, user_id, today, dry_run, coros=coros)
    except (CorosWriteError, TursoError, sqlite3.Error):  # main reports these with their own fixed messages
        raise
    except Exception as error:  # coros-mcp login or list errors: name the stage, keep their text out
        raise CorosSyncError(f"COROS sync failed ({type(error).__name__})") from error


def main(argv: list[str] | None = None) -> NightlyResult:
    parser = argparse.ArgumentParser(description="The nightly check: save today's results, adjust and sync COROS.")
    parser.add_argument("--practice", action="store_true",
                        help="print what a real run would change; save and write nothing")
    parser.add_argument("--user-id", help="whose night to run (default: the only user)")
    args = parser.parse_args(argv)
    if args.practice:
        print(PRACTICE_BANNER)
    with cli_failures((WeeklySplitError, CorosSyncError, PlannerError, StrengthPushError), prefix="run_nightly: ") as stage:  # none holds secrets
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id, hint=None)
        creds = stored_coros_credentials(database, secrets, user_id)  # her stored logins, never the secret's
        stage.name = "COROS read"
        return run_nightly(database, creds, user_id, datetime.now(MELBOURNE).date(), stage=stage,
                           practice=args.practice)


if __name__ == "__main__":
    main()
