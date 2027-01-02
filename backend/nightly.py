"""Nightly run: all coaching logic lives here. No AWS knowledge (handler.py wraps it for Lambda).

Reads the current plan's weekly split (stopping on a week with no rest day), then compares
today's (Melbourne) planned workouts with the activities COROS recorded today and the calendar
links it made between them, saves each workout's result (done with its actuals, start time and per-km
splits, or missed) and each unplanned run as a done one-off workout (a failed lap read saves the run
without splits), and each walk or hike from the watch as a done one-off of type `walk` (never paired with a
planned run, no splits), saves a done benchmark's 5-minute distance (`save_benchmark_results`: strict lap match, nothing
saved on a mismatch or a failed read, never printed), saves the last 7 days' COROS recovery signals (one row a day, a rerun overwrites; a failed
read is noted by its error type, the days saved before are used and the night carries on), summarises them in plain
code (`summarise_recovery`, never printed), summarises her logged period starts the same way (`summarise_cycle`,
never printed), then makes the night's plain-code changes on an active plan (`apply_nightly_plan_changes`: eases,
the first week back from a break, a hold after an unplanned run, today's missed or skipped run; no reason printed).
On a Sunday it then asks the planner for the weekly review (`needs_planner`) and saves its checked changes (not
again once the coach changed the plan that night); the planner sees today's miss or skip, a skip with its reason.
Every night then syncs the COROS calendar for tomorrow plus 6 days: on the night a pause ends after resuming the
plan, and on a paused night by taking the paused plan's runs off the watch (the app's server pauses and resumes
without a COROS login, so this is where the watch catches up). A paused night never asks the planner, nor does the
night a return date resumes the plan. A failed planner call still syncs the unchanged week, then fails the night (`PlannerError`) so the failure email says why (`nightly_failure_reasons`). After the sync (even a failed
one; skipped after an error reading COROS, asking the planner or saving its change, which then fails the
night) it sends tomorrow's planned strength workout to the GM2 once (`push_strength_workouts`, recorded in
`strength_pushes`); a failed send, or tomorrow's strength day without exercises or with one off her shortlist,
fails the night after the sync (`StrengthPushError`), ranked below a sync or planner failure. Before that, a sent
strength day (today or yesterday) is marked done when the GM2 has a session with its exact name
(`mark_done_from_machine`; a failed read never fails the night), and what she lifted in each sent session of the
last 7 days without results yet is saved, done or still planned (`save_strength_results`: a failed read is retried
the next night, never fails it). Just before the send (after any earlier failure too), upcoming unsent strength days
get their next weights from what she lifted (`apply_strength_progression`: a failure prints its type and never fails
the night, so tomorrow's workout goes with its old weights). Last, after the send (even a failed or crashed one),
it removes sent GM2 workouts of the last 14 days that no longer belong (`remove_stale_gym_workouts`: skipped, moved
or replaced days and older versions, never one she did; a failure only names them for removal by hand, never fails
the night; no Speediance contact with nothing to remove). A run that reaches COROS after the 22:00
check is saved missed, then done the next night (`late_results`: yesterday's missed runs only, checked before
today's results are saved; its copy moved to today is dropped).

A practice run (`--practice`) reads and decides the same way, then prints what a real run would save,
resume, ask, change on COROS and send to the GM2 ("would …" lines, the GM2 through the tool's dry run) and writes
nothing. It never asks the planner.

The daytime results check (`--results-only`, `run_results_check`, hourly on the schedule) is this job's first step
alone: it marks today's finished runs and yesterday's late ones done. It never marks one missed, changes the plan,
asks the coach or writes to COROS or the GM2: closing off the day stays with 22:00.

Run from the repo root:  python -m backend.nightly [--practice | --results-only]
"""

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from backend import coach_limits
from backend.benchmark_results import save_benchmark_results
from backend.calendar_sync import sync_calendar
from backend.cli_errors import CliStage, cli_failures, resolve_user_id, stored_coros_credentials
from backend.coros_client import MELBOURNE, CorosSession, CorosWriteError
from backend.db import Database, TursoError, backend_name, connect
from backend.gym_workout_removals import remove_stale_gym_workouts
from backend.late_results import find_late_results, read_missed_workouts, save_late_results
from backend.menstrual_cycle import read_period_starts, summarise_cycle
from backend.nightly_failure_reasons import FailureReport, Reason, reason_for
from backend.nightly_plan_changes import apply_nightly_plan_changes
from backend.plan_adjustment import (
    MONTHLY_LIMIT_REASON, PAUSED_MEANWHILE_REASON, SAVE_CONFLICT_REASON, adjust_tonight, planner_skip_reason,
)
from backend.plan_pause import nightly_check_done, read_pause_state, resume_due, resume_if_due
from backend.planned_workouts import finish_past_plan, read_day_comparison_workouts, read_skipped_workouts
from backend.recovery_signals import (
    dated_days, read_daily_signals, recovery_window_start, save_daily_signals, summarise_recovery,
)
from backend.secrets import get_secrets
from backend.strength_achievements import save_new_achievements
from backend.strength_progression import apply_strength_progression, try_strength_progression
from backend.strength_pushes import StrengthPushError, mark_done_from_machine, push_strength_workouts
from backend.strength_results import save_strength_results
from backend.watch_effort_ratings import save_watch_ratings
from backend.weekly_split import WeeklySplit, WeeklySplitError, read_weekly_split
from backend.workout_comparison import DayComparison, compare_day_with_coros
from backend.workout_results import save_day_results


def needs_planner(today: date) -> bool:
    """True on Sundays only (the weekly review): the nightly check's one Claude call (ADR-009). Everything else (a
    missed, skipped, partial or unplanned run, poor recovery, her cycle, a long break's return) is plain code
    (`nightly_plan_changes`)."""
    return today.weekday() == 6


class CorosSyncError(Exception):
    """The nightly calendar sync failed. Its message names only the original error's type."""


class PlannerError(Exception):
    """The nightly planner call failed. Its message names only the failure status."""


@dataclass
class NightlyResult:
    comparison: DayComparison
    needs_planner: bool
    weekly_split: WeeklySplit | None
    # Saved plan changes: tonight's plain-code ones (eases, a hold, a missed-run move) plus the Sunday coach's; None
    # when nothing saved.
    changes: int | None = None
    practice: bool = False  # a practice run: nothing saved, COROS unchanged

    def summary(self) -> str:
        """Counts and the planner decision only: no titles, minutes or health data (it goes to the logs)."""
        statuses = [o.status for o in self.comparison.outcomes]
        counts = ", ".join(f"{statuses.count(s)} {s}" for s in ("full", "partial", "missed"))
        planner = "planner needed" if self.needs_planner else "planner not needed"
        changes = "" if self.changes is None else f", {self.changes} changes"
        return f"{counts}{_added_walk_count(self.comparison)}, {len(self.comparison.extras)} extra; {planner}{changes}"


def _added_walk_count(comparison: DayComparison) -> str:
    return f", {len(comparison.added_walks)} added walk(s)" if comparison.added_walks else ""


PRACTICE_BANNER = "PRACTICE RUN: nothing is saved and COROS isn't changed"


def _minutes(value) -> str:
    return "?" if value is None else f"{value:g}"


def run_nightly(database: Database, creds: dict, user_id: str, today: date, client=None,
                stage: CliStage | None = None, practice: bool = False,
                report: FailureReport | None = None, *, limits_exempt: bool) -> NightlyResult:
    """Compare today's plan with today's COROS activities and save each workout's result.

    Prints the weekly split, one line per outcome and extra, then the saved counts. Rerunning on the
    same day is safe: it writes the same values, and only ever turns missed into done, and the planner
    isn't asked again once it changed the plan that night. `client` is the Claude client (tests); `stage` names main's error stage.
    `practice`: print "would …" lines instead of saving, resuming, asking the planner or writing to COROS.
    `report` collects every failure's fixed reason as it's caught, for the failure email (what's raised is unchanged).
    `limits_exempt` False: the Sunday review counts towards the shared monthly cap (`coach_limits`); with the cap full
    the night runs as a weekday night (the missed-run rule, the sync, the push), never a failure.
    """
    stage = stage or CliStage(name="COROS read")
    report = report or FailureReport()
    report.night = today
    split = read_weekly_split(database, user_id)
    if split is None:
        print("weekly split: no active plan")
    else:
        print(f"weekly split: {split.describe()}")
    pause = read_pause_state(database, user_id)
    planned = read_day_comparison_workouts(database, user_id, today.isoformat())  # runs and her added walks
    skipped = read_skipped_workouts(database, user_id, today.isoformat(), today.isoformat())  # reasons never printed
    planner_failure = None
    first_failure = None  # a COROS read, planner or save error: raised after the GM2 push
    try:
        coros = CorosSession(creds)  # one sign-in for both reads
        comparison = compare_day_with_coros(coros, planned, today)
        dropped = _save_late_results(database, coros, user_id, today, comparison, practice)
        # Yesterday's run turned up: its copy moved to today is no longer planned, so it's neither missed nor made up.
        comparison.outcomes = [o for o in comparison.outcomes if o.workout_id not in dropped]
        skipped = [row for row in skipped if row["id"] not in dropped]
        for o in comparison.outcomes + comparison.added_walks:
            print(f"{o.status} {o.title} ({_minutes(o.planned_min)} → {_minutes(o.actual_min)} min)")
        for a in comparison.extras:
            print(f"extra {a['sport_name']} {_minutes(a['minutes'])} min")
        if not practice:
            save_day_results(database, user_id, comparison, today, _read_splits(coros, comparison))
        # Before the coach and the ease card read ratings. Counts only; never fails the night.
        for line in save_watch_ratings(database, coros, user_id, today, dry_run=practice,
                                       activities=_done_activities(comparison)):
            print(line)
        for line in mark_done_from_machine(database, creds, user_id, today, dry_run=practice):
            print(line)  # counts only; reads the GM2 only after a sent workout for today or yesterday
        # Before tomorrow's GM2 send, so the next session can use them. Counts only; never fails the night.
        strength = save_strength_results(database, creds, user_id, today, dry_run=practice)
        for line in strength.lines:
            print(line)
        # Even with no session saved tonight: a hand-marked day can reach a milestone or a streak. Never raises.
        for line in save_new_achievements(database, user_id, today, strength.workout_ids, dry_run=practice):
            print(line)  # a count only
        missed = sum(o.status == "missed" for o in comparison.outcomes)
        runs, walks = len(comparison.unplanned_runs), len(comparison.walks)
        saved = "would save" if practice else "saved"
        skips = f", {len(skipped)} skipped" if skipped else ""
        print(f"{saved}: {len(comparison.outcomes) - missed} done, {missed} missed{skips}{_added_walk_count(comparison)},"
              f" {runs} unplanned run(s), {walks} walk(s)")
        if finish_past_plan(database, user_id, today, dry_run=practice):  # after today's results: none left planned
            print(f"run_nightly: {'would mark' if practice else 'marked'} the plan finished (past its target date)")
        _save_benchmarks(database, coros, user_id, planned, comparison, practice)
        daily_signals = _read_daily_signals(coros, today)
        if daily_signals is not None and practice:
            print(f"would save daily signals for {len(dated_days(daily_signals))} days")
        elif daily_signals is not None:
            save_daily_signals(database, user_id, daily_signals, datetime.now(MELBOURNE))
        if daily_signals is None:  # tonight's read failed: judge the days saved on earlier nights
            daily_signals = read_daily_signals(database, user_id, recovery_window_start(today), today)
        recovery = summarise_recovery(daily_signals, today)  # never printed: health data
        cycle = summarise_cycle(read_period_starts(database, user_id), today)  # never printed: health data

        result = NightlyResult(comparison, not pause.paused and needs_planner(today), split, practice=practice)
        if result.needs_planner and not limits_exempt and coach_limits.limit_refusal(
                database, user_id, "sunday_review", datetime.now(MELBOURNE), night=today.isoformat()):
            # Read-only: the place is taken just before the coach is asked.
            print(f"run_nightly: {MONTHLY_LIMIT_REASON}")
            result.needs_planner = False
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
                if line := resumed.leg_days_line():
                    print(f"run_nightly: {line}")
                if resumed.past_target:
                    print("warning: the plan now ends after its target date")
            # Not resumed: the sync below takes the paused plan's runs off the watch (an app pause has no COROS login).
            print("run_nightly: no planner call")  # a resume night never asks: it was paused when the night began
        eased_until = None
        if not pause.paused or resumed:  # plain code first, saved before the coach reads the week
            # Today's missed or skipped run: plain code's on a night without the coach, else the coach's.
            plain = apply_nightly_plan_changes(database, user_id, today, comparison, skipped, recovery, cycle,
                                               datetime.now(MELBOURNE), dry_run=practice,
                                               missed_run=not pause.paused and not result.needs_planner)
            for line in plain.lines:
                print(line)
            result.changes, eased_until = plain.changes, plain.eased_until
        if result.needs_planner and practice:
            _preview_planner(database, user_id)
        elif result.needs_planner:
            print("run_nightly: planner needed")
            stage.name = "planner"
            planner_failure = _adjust_tonight(database, creds, user_id, today, comparison, client, result,
                                              eased_until, limits_exempt)
            if planner_failure:
                report.add(Reason.PLANNER, f"status={planner_failure}")  # a fixed code from the planner
    except Exception as error:  # the GM2 still gets tomorrow's workout
        if practice:
            raise
        first_failure = error
        report.add(*reason_for(error, stage.name))
    sync_failure = None
    if first_failure is None:  # after a failed read or save there's no checked week to sync
        try:
            _sync_calendar(database, creds, user_id, today, coros, practice)  # after the adjustment: the new week
        except (CorosSyncError, CorosWriteError) as error:  # the GM2 still gets tomorrow's workout
            sync_failure = error
            report.add(*reason_for(error, "COROS sync"))
    failure = first_failure or sync_failure  # the first to fail is the one reported
    failed_stage = stage.name
    _set_next_strength_weights(database, user_id, today, practice)  # before tomorrow's send, after any failure too
    stage.name = "strength push"
    try:
        push_failure = _push_strength(database, creds, user_id, today, practice)
    except Exception as error:
        if failure is None:
            raise
        print(f"run_nightly: strength push failed ({type(error).__name__})")  # its text may hold her details
        push_failure = error
    finally:  # after the send (tonight's new version makes the old one stale), even one that crashed
        _remove_stale_gym_workouts(database, creds, user_id, today, practice)
    if push_failure:
        report.add(*reason_for(push_failure, "strength push"))
    if failure is not None:  # the watch first: it's what she runs from
        stage.name = failed_stage  # main names the step that failed, not the push
        raise failure
    if planner_failure:
        raise PlannerError(f"planner failed (status={planner_failure})")
    if push_failure:
        raise push_failure
    return result


def _set_next_strength_weights(database: Database, user_id: str, today: date, practice: bool) -> None:
    """Upcoming unsent strength days' next weights from what she lifted (`apply_strength_progression`). A real night's
    failure never fails the night: tomorrow's workout goes with its old weights. A practice run raises it."""
    if practice:
        lines = apply_strength_progression(database, user_id, today, dry_run=True)
    else:
        lines = try_strength_progression(database, user_id, today, "run_nightly")
    for line in lines:
        print(line)  # counts only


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


def _remove_stale_gym_workouts(database: Database, creds: dict, user_id: str, today: date, practice: bool) -> None:
    """Remove her sent workouts that no longer belong from the GM2 and print its lines; never fails the night."""
    try:
        lines = remove_stale_gym_workouts(database, creds, user_id, today, dry_run=practice)
    except Exception as error:  # it never raises; this is the backstop. Its text may hold her details
        lines = [f"run_nightly: gym workout removal failed ({type(error).__name__})"]
    for line in lines:
        print(line)


def _preview_planner(database: Database, user_id: str) -> None:
    """A practice run's planner line: the same skip rules as a real run, and never a call."""
    skip = planner_skip_reason(database, user_id)
    if skip:
        print(f"run_nightly: {skip}, no planner call")
    else:
        print("would ask the planner (not asked in a practice run); the calendar preview below is the week before"
              " any change")


def _adjust_tonight(database: Database, creds: dict, user_id: str, today: date, comparison: DayComparison,
                    client, result: NightlyResult, eased_until: date | None, limits_exempt: bool) -> str | None:
    """Ask the planner and print what it changed (no reasons; a cycle change prints as `ease`, so nothing about her
    cycle reaches the logs). Returns the failure status, or None."""
    outcome = adjust_tonight(database, creds, user_id, today, comparison, client, eased_until=eased_until,
                             limits_exempt=limits_exempt)
    if outcome.coach_call is not None:  # who answered and its tokens only, never the night's data
        print(f"run_nightly: {outcome.coach_call}")
    if not outcome.ok:  # printed now: a sync or push failure raised later would hide it
        print(f"run_nightly: planner failed (status={outcome.status})")
        return outcome.status
    if outcome.skipped_reason in (SAVE_CONFLICT_REASON, PAUSED_MEANWHILE_REASON):  # the coach was asked
        print(f"run_nightly: {outcome.skipped_reason}; nothing saved")
        return None
    if outcome.skipped_reason:
        print(f"run_nightly: {outcome.skipped_reason}, no planner call")
        return None
    result.changes = (result.changes or 0) + len(outcome.changes)
    if not outcome.changes:
        print("run_nightly: no change")
    for change in outcome.changes:
        kind = "ease" if change["kind"] == "period" else change["kind"]  # health data: the cycle never reaches logs
        print(f"adjusted: {change['action']} {kind} {change.get('from_date') or '-'} → {change['date']}")
    return None


def _save_late_results(database: Database, coros: CorosSession, user_id: str, today: date,
                       comparison: DayComparison, practice: bool) -> list[str]:
    """Save yesterday's missed runs COROS has only now (`late_results`). Returns the ids of their copies moved to
    today, dropped. A failed COROS read is printed by its type only and never fails the night."""
    yesterday = today - timedelta(days=1)
    try:
        late = find_late_results(database, coros, user_id, yesterday, today, comparison)
    except (TursoError, sqlite3.Error):  # main reports these with their own fixed messages
        raise
    except Exception as error:  # COROS text and health data stay out of the logs
        print(f"late results: not available ({type(error).__name__})")
        return []
    line = late.line(practice)
    if line is None:
        return []
    if not practice:
        save_late_results(database, user_id, late, yesterday, _read_splits(coros, late.comparison))
    _save_benchmarks(database, coros, user_id, late.workouts, late.comparison, practice)
    print(line)
    return late.copy_ids


def _save_benchmarks(database: Database, coros: CorosSession, user_id: str, workouts: list[dict],
                     comparison: DayComparison, practice: bool = False) -> None:
    for status in save_benchmark_results(database, coros, user_id, workouts, comparison, dry_run=practice):
        print(f"benchmark: {status}")  # never the distance: health data


def _done_activities(comparison: DayComparison) -> dict[str, dict]:
    """Each done and unplanned run's activity, by activity id."""
    runs = [o.activity for o in comparison.outcomes if o.activity] + list(comparison.unplanned_runs)
    return {str(activity["activity_id"]): activity for activity in runs}


def _read_splits(coros: CorosSession, comparison: DayComparison) -> dict[str, list[dict]]:
    """Per-km splits for each done and unplanned run: activity id → splits. A failed read is left out."""
    splits = {}
    for activity in _done_activities(comparison).values():
        run_splits = read_run_splits(coros, activity)
        if run_splits is not None:
            splits[str(activity["activity_id"])] = run_splits
    return splits


def _read_daily_signals(coros: CorosSession, today: date) -> list[dict] | None:
    """The last `RECOVERY_WINDOW_DAYS` days' recovery signals, or None when the read fails (printed by error type only)."""
    try:
        return coros.list_daily_records(recovery_window_start(today), today)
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


def run_results_check(database: Database, secrets: dict, user_id: str, now: datetime, stage: CliStage) -> None:
    """Mark today's planned runs and added walks COROS has now done, and yesterday's missed ones (`late_results`).

    Done only, by the entry's link only: one COROS doesn't have stays as it was, and runs outside a Cadence entry wait
    for 22:00, which compares the day again and saves the same values. Does nothing from 22:00 (`now`, Melbourne): a
    missed run's copy may already be on tomorrow. COROS is read only for a run or walk sent to the watch
    (`coros_name`): without an entry it can't link one. Prints counts only."""
    if nightly_check_done(now):
        print("results check: skipped (from 22:00 the nightly check does this)")
        return
    today = now.date()
    planned = read_day_comparison_workouts(database, user_id, today.isoformat())
    open_ids = {row["id"] for row in planned if row["status"] == "planned" and row["coros_name"]}
    missed = read_missed_workouts(database, user_id, today - timedelta(days=1))
    if not open_ids and not any(row["coros_name"] for row in missed):
        print("results check: nothing to look for")
        return
    creds = stored_coros_credentials(database, secrets, user_id)
    stage.name = "COROS read"
    coros = CorosSession(creds)
    comparison = compare_day_with_coros(coros, planned, today) if open_ids else DayComparison([], [])
    _save_late_results(database, coros, user_id, today, comparison, practice=False)
    found = comparison.only(lambda o: o.activity is not None and o.workout_id in open_ids)
    save_day_results(database, user_id, found, today, _read_splits(coros, found))
    _save_benchmarks(database, coros, user_id, planned, found)
    for line in save_watch_ratings(database, coros, user_id, today, activities=_done_activities(found),
                                   workout_ids={o.workout_id for o in found.outcomes}):
        print(line)  # counts only
    print(f"results check: saved {len(found.outcomes) + len(found.added_walks)} done today")


def main(argv: list[str] | None = None, report: FailureReport | None = None) -> NightlyResult | None:
    """The command; None after a results check (`--results-only`). `report` (the Lambda's) collects every failure's
    fixed reason, including those before the night starts (secret, database, login, user)."""
    parser = argparse.ArgumentParser(description="The nightly check: save today's results, adjust and sync COROS.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--practice", action="store_true",
                      help="print what a real run would change; save and write nothing")
    mode.add_argument("--results-only", action="store_true",
                      help="only mark finished runs done (today's, yesterday's late ones); before 22:00 Melbourne")
    parser.add_argument("--user-id", help="whose night to run (default: the only user)")
    args = parser.parse_args(argv)
    if args.practice:
        print(PRACTICE_BANNER)
    report = report or FailureReport()
    with cli_failures((WeeklySplitError, CorosSyncError, PlannerError, StrengthPushError),
                      prefix="run_nightly: ") as stage:  # none holds secrets
        try:
            secrets = get_secrets()
            database = connect(secrets)
            print(f"database: {backend_name(database)}")
            user_id = report.user_id = resolve_user_id(database, args.user_id, hint=None)
            if args.results_only:
                return run_results_check(database, secrets, user_id, datetime.now(MELBOURNE), stage)
            creds = stored_coros_credentials(database, secrets, user_id)  # her stored logins, never the secret's
            [user] = database.execute("SELECT email FROM users WHERE id = ?", (user_id,))  # never printed
            limits_exempt = coach_limits.is_exempt(user["email"], coach_limits.exempt_emails(secrets))
            stage.name = "COROS read"
            return run_nightly(database, creds, user_id, datetime.now(MELBOURNE).date(), stage=stage,
                               practice=args.practice, report=report, limits_exempt=limits_exempt)
        except Exception as error:  # the email's reason; cli_failures still prints the fixed line and exits
            report.add(*reason_for(error, stage.name))
            raise


if __name__ == "__main__":
    main()
