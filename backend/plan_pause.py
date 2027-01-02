"""Pause a plan (a holiday) and resume it later, with the remaining runs moved later by the days paused.

Pause sets the plan to 'paused' from today (Melbourne). Its runs stop being live, so the calendar
sync takes them off COROS from tomorrow and the nightly check never asks the planner. Resume moves
every planned run dated on or after the pause day by (resume day - the later of the pause day and the plan's
start) days, so days paused before the plan starts don't count (none left: nothing moves): the old rows
become 'replaced' and new rows carry a 'pause' adjustment (no AI). Weekdays shift with them. A mid-week start paused
before its first day moves its first day the same way (and week 1's Monday with it), in the same save. Then
the plan is active again and the sync puts the runs back on COROS. The command re-syncs COROS straight away.

The app's server pauses and resumes too, with no COROS password: the 22:00 nightly check updates the
watch after an app pause or resume. An app resume from 22:00 Melbourne starts the day after tomorrow
(`resume_first_day`), because tonight's watch update has already run.

Pause can take a return date (`--back`, the first day back): it's stored as `paused_until` (the
last day off), and the nightly check resumes the plan from that day the same way (`resume_if_due`).

After a resume that follows `LONG_BREAK_DAYS`+ days without a run, `read_return_from_break` flags the nights before
the first run back (once per resume: `mark_break_eased`), so the nightly check eases the first week back in plain
code (`backend/nightly_plan_changes.py`).

Run from the repo root:  python -m backend.plan_pause pause [--back YYYY-MM-DD] | resume [--from YYYY-MM-DD] [--user-id ID]
"""

import argparse
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from backend.db import Database, TursoSqlError, backend_name, connect
from backend.plan_overview import plan_week_and_count
from backend.planned_workouts import (
    guarded_adjustment_insert, replace_workout_update, shift_planned_workouts_statements, shift_rows_statement,
)
from backend.planned_workouts import RUNS_TABLE, first_day_sql, is_short_week_1, read_active_plan
from backend.plan_validation import NON_RUN_SESSION_TYPES, leg_days_newly_broken, strength_rule_item
from backend.secrets import get_secrets
from backend.strength_days import (
    STRENGTH_SQL, STRENGTH_TITLES, UPPER_CORE_SQL, copy_plan_workout_set_sql, newest_focus_workout_sql, unsent_sql,
)
from backend.user_time_zone import user_zone, utc_stamp
from backend.weekly_split import plan_monday

# The nightly Scheduler's zone (Melbourne, the users table's default); not coros_client's: the app server mustn't
# load COROS code.
_MELBOURNE = user_zone(None)
NIGHTLY_CHECK_HOUR = 22  # the nightly Scheduler's Melbourne hour (infra/main); change both together
# A plan build (or a strength-days change) started now may finish its GM2 workouts after tonight's 22:00 nightly check.
BUILD_ALLOWANCE = timedelta(hours=1)
LONG_BREAK_DAYS = 14  # days without a run, up to the first run back, that make the coach ease it


class PlanPauseError(ValueError):
    """A pause or resume that can't happen. Messages hold only dates and counts."""


class PlanAlreadyResumed(PlanPauseError):
    """Another resume (the app's or the nightly check's) saved first, so this one saved nothing."""

    def __init__(self) -> None:
        super().__init__("plan already resumed: nothing saved")


@dataclass
class PauseState:
    paused: bool
    paused_on: str | None  # None when not paused, or paused by hand without a date
    paused_until: str | None  # the last day off; None when paused until resumed by hand


@dataclass
class LeftOff:
    week: int  # counted from the plan's start date, so earlier pauses count too
    weeks_total: int  # the plan's weeks as Plan counts them: past its planned length once a resume moved runs
    done: int


@dataclass
class PauseSummary:
    paused_on: str
    left_off: LeftOff
    back_on: str | None  # first day back, when a return date was given


@dataclass
class ResumeSummary:
    first_day: str
    shift_days: int
    moved: int
    past_target: bool  # the last moved run is after the plan's target date
    left_off: LeftOff
    plan_start: str  # the plan's first day
    # Unsent leg days a moved run now breaks the leg-day rule with (ISO dates): made upper body and core, taken off
    # (no upper-body-and-core workout to copy), or left as they are (already sent to the GM2).
    legs_to_upper_core: tuple[str, ...] = ()
    legs_removed: tuple[str, ...] = ()
    legs_sent_kept: tuple[str, ...] = ()

    def leg_days_line(self) -> str | None:
        """One line naming the leg days the resume changed or couldn't, or None."""
        parts = [f"{label} {', '.join(days)}" for label, days in (
            ("made upper body and core:", self.legs_to_upper_core), ("taken off:", self.legs_removed),
            ("already sent to the GM2, left as they are:", self.legs_sent_kept)) if days]
        return f"leg days next to a moved run: {'; '.join(parts)}" if parts else None


def read_pause_state(database: Database, user_id: str) -> PauseState:
    """Whether the user's plan is paused. A paused plan stays paused until it's resumed, whatever `paused_until` says."""
    rows = database.execute(
        "SELECT paused_on, paused_until FROM plans WHERE user_id = ? AND status = 'paused'", (user_id,)
    )
    return PauseState(True, rows[0]["paused_on"], rows[0]["paused_until"]) if rows else PauseState(False, None, None)


PLAN_COLUMNS = f"id, start_date, weeks_total, target_date, paused_on, {first_day_sql()}"  # what a pause reads


def _plan(database: Database, user_id: str, status: str) -> dict:
    rows = database.execute(
        f"SELECT {PLAN_COLUMNS} FROM plans WHERE user_id = ? AND status = ?",
        (user_id, status),
    )
    if not rows:  # at most one: the one_active_plan index
        raise PlanPauseError(f"no {status} plan")
    return rows[0]


def _left_off(database: Database, plan: dict, day: date) -> LeftOff:
    week, weeks = plan_week_and_count(database, plan["id"], plan["start_date"], plan["weeks_total"], day)
    [row] = database.execute(f"SELECT COUNT(*) AS done FROM {RUNS_TABLE} WHERE plan_id = ? AND status = 'completed'",
                             (plan["id"],))
    return LeftOff(week, weeks, row["done"])


def pause_plan(database: Database, user_id: str, today: date, back_on: date | None = None) -> PauseSummary:
    """Pause the active plan from today, until `back_on` (first day back) or until resumed by hand.

    Today's planned run (done or not) moves with the rest on resume. One guarded statement, so all or nothing: if the
    plan stopped being active after it was read (a racing resume or pause won), nothing is saved and it raises.
    """
    if back_on is not None and back_on <= today:
        raise PlanPauseError("come back from tomorrow or later")
    plan = _plan(database, user_id, "active")
    paused_until = (back_on - timedelta(days=1)).isoformat() if back_on else None
    if not database.execute(
        "UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ? AND status = 'active'"
        " RETURNING id",
        (today.isoformat(), paused_until, plan["id"]),
    ):
        raise PlanPauseError("plan no longer active: nothing saved")
    return PauseSummary(today.isoformat(), _left_off(database, plan, today), back_on.isoformat() if back_on else None)


def _leg_rows_statement(user_id: str, plan_id: str, paused_on: str, first_day: date) -> tuple[str, tuple]:
    """The read `_leg_day_statements` needs for a resume from `first_day`: her runs from the pause on, the plan's strength
    days from the day before first_day, and whether the plan has an upper-body-and-core workout to copy."""
    reach_from = (first_day - timedelta(days=1)).isoformat()
    return (
        "SELECT 'run' AS kind, id, scheduled_date, COALESCE(session_type, type) AS session_type, title, status,"
        f" NULL AS steps_json, 0 AS sent, NULL AS has_upper_copy FROM {RUNS_TABLE} WHERE user_id = ?"
        " AND status IN ('planned', 'completed') AND scheduled_date >= ?"
        " UNION ALL SELECT 'strength', id, scheduled_date, session_type, title, status, steps_json,"
        f" NOT {unsent_sql('workouts')}, NULL"
        f" FROM workouts WHERE {STRENGTH_SQL} AND user_id = ? AND plan_id = ? AND status IN ('planned', 'completed')"
        " AND scheduled_date >= ?"
        " UNION ALL SELECT 'upper_copy', NULL, NULL, NULL, NULL, NULL, NULL, 0,"
        f" {newest_focus_workout_sql('?', UPPER_CORE_SQL)} IS NOT NULL",
        (user_id, min(paused_on, reach_from), user_id, plan_id, reach_from, plan_id))


def _leg_day_statements(rows: list[dict], moved: dict[str, str],
                        first_day: date) -> tuple[list[tuple[str, tuple]], dict[str, tuple[str, ...]]]:
    """For a resume that moves runs (`moved`: run id → its new ISO day) while strength days stay, with
    `_leg_rows_statement`'s `rows`: the statements that make each planned leg day from first_day on that the moved runs
    newly break the leg-day rule with (`plan_validation.leg_days_newly_broken`: a problem it didn't have before the
    shift, even on a day that already broke the rule) upper body and core, copying the plan's newest live
    upper-body-and-core workout (and clearing why the old weights were set), or take it off (`replaced`) with none to
    copy; no coach call. A day already sent to the GM2 stays. Earliest first, until none is left. Returns (statements, the
    dates by `ResumeSummary` field)."""
    reach_from = (first_day - timedelta(days=1)).isoformat()

    def run_items(new_days: dict[str, str]) -> list[dict]:
        return [{"date": day, "session_type": row["session_type"]} for row in rows if row["kind"] == "run"
                and (day := new_days.get(row["id"], row["scheduled_date"])) >= reach_from]

    strength, changeable = [], {}
    for row in rows:
        if row["kind"] == "strength":
            item = {**strength_rule_item(row["scheduled_date"], row["title"], row["steps_json"]),
                    "fixed": bool(row["sent"])}
            strength.append(item)
            if row["status"] == "planned" and row["scheduled_date"] >= first_day.isoformat():
                changeable[row["scheduled_date"]] = (row, item)
    before = run_items({}) + strength  # problems already there aren't the resume's doing: left as they are
    items = run_items(moved) + strength
    [has_upper_copy] = [row["has_upper_copy"] for row in rows if row["kind"] == "upper_copy"]
    statements, found = [], {"legs_to_upper_core": [], "legs_removed": [], "legs_sent_kept": []}
    unsent = f" AND {unsent_sql('workouts')}"
    while broken := leg_days_newly_broken(before, items) & changeable.keys():
        day = min(broken)
        row, item = changeable.pop(day)
        if row["sent"]:
            found["legs_sent_kept"].append(day)
        elif not has_upper_copy:
            items.remove(item)
            replace_sql, replace_args = replace_workout_update(row["id"])
            statements.append((replace_sql + unsent, replace_args))
            found["legs_removed"].append(day)
        else:
            item["title"] = STRENGTH_TITLES["upper_core"]
            copy_sql = newest_focus_workout_sql("workouts.plan_id", UPPER_CORE_SQL)
            statements.append((f"UPDATE workouts SET session_type = 'upper_core', title = ?,"
                               f" {copy_plan_workout_set_sql(copy_sql)} WHERE id = ? AND status = 'planned'{unsent}",
                               (STRENGTH_TITLES["upper_core"], row["id"])))
            found["legs_to_upper_core"].append(day)
    return statements, {field: tuple(days) for field, days in found.items()}


def resume_plan(database: Database, user_id: str, today: date, first_day: date) -> ResumeSummary:
    """Resume the paused plan from `first_day` (after today), moving its remaining planned runs later.

    All or nothing: saves only while the plan is still paused from the day read; a second resume saves nothing
    (`PlanAlreadyResumed`)."""
    plan = _plan(database, user_id, "paused")
    if plan["paused_on"] is None:
        raise PlanPauseError("paused without a pause date: set status by hand")
    if first_day <= today:
        raise PlanPauseError("resume from tomorrow or later")
    paused_on = date.fromisoformat(plan["paused_on"])
    # Only plan days she was off count: a pause before the plan starts, ended before it starts, moves nothing.
    plan_first = date.fromisoformat(plan["first_day"])
    shift = max((first_day - max(paused_on, plan_first)).days, 0)
    # A mid-week start paused before its first day moves with her runs: the first day becomes her first day back,
    # and week 1 (`start_date`) its Monday, so week 1's share and the added-run limits follow the moved runs.
    # A Monday start keeps both (it may not change).
    start = date.fromisoformat(plan["start_date"])
    moved_start = is_short_week_1(plan, start) and paused_on < plan_first and shift > 0
    if moved_start:
        plan_first += timedelta(days=shift)
        start = plan_monday(plan_first)
    now = utc_stamp(datetime.now(timezone.utc))
    adjustment_id = str(uuid.uuid4())
    shifted, moved, leg_statements, leg_days = [], {}, [], {}
    if shift:
        run_rows, leg_rows = database.read_many([  # one trip: both reads are independent
            shift_rows_statement(plan["id"], plan["paused_on"]),
            _leg_rows_statement(user_id, plan["id"], plan["paused_on"], first_day)])
        shifted, moved = shift_planned_workouts_statements(run_rows, user_id, plan["id"], shift, adjustment_id, now)
        leg_statements, leg_days = _leg_day_statements(leg_rows, moved, first_day)
    reason = (f"Back after {shift} days off: the rest of the plan moved {shift} days later." if shift
              else "Back before the plan started: nothing moved.")
    # The guarded update first: `changes()` in the adjustment insert reads only the statement just before it.
    statements = [
        ("UPDATE plans SET status = 'active', paused_on = NULL, paused_until = NULL,"
         " start_date = COALESCE(?, start_date), first_day = COALESCE(?, first_day)"
         " WHERE id = ? AND status = 'paused' AND paused_on = ?",  # an older plan's NULL first day stays NULL
         (*((start.isoformat(), plan_first.isoformat()) if moved_start else (None, None)),
          plan["id"], plan["paused_on"])),
        guarded_adjustment_insert(  # app_edit: this command stands in for the app's button
            adjustment_id, user_id, plan["id"], "app_edit", "pause", reason, False, now, 1),
        *shifted,
        *leg_statements,
    ]
    try:
        database.batch(statements)  # one transaction on both back ends
    except (sqlite3.IntegrityError, TursoSqlError):  # rolled back: a lost race, or a real failure
        if not database.execute("SELECT id FROM plans WHERE id = ? AND status = 'paused' AND paused_on = ?",
                                (plan["id"], plan["paused_on"])):
            raise PlanAlreadyResumed() from None
        raise

    last_day = max(moved.values(), default=None)
    past_target = bool(plan["target_date"] and last_day and last_day > plan["target_date"])
    return ResumeSummary(first_day.isoformat(), shift, len(moved), past_target, _left_off(database, plan, paused_on),
                         plan_first.isoformat(), **leg_days)


def resume_first_day(now: datetime) -> date:
    """The first day back for a resume made at `now` (aware): tomorrow in Melbourne, or the day after from 22:00.

    From 22:00 tonight's watch update has run, so tomorrow's run couldn't reach the watch.
    """
    return now.astimezone(_MELBOURNE).date() + timedelta(days=2 if nightly_check_done(now) else 1)


def nightly_check_done(now: datetime) -> bool:
    """Whether tonight's nightly check (the watch update) has already run at `now` (aware): from 22:00 Melbourne."""
    return now.astimezone(_MELBOURNE).hour >= NIGHTLY_CHECK_HOUR


def earliest_change_day(now: datetime, today: date) -> date:
    """The first day an app change (a resume, a moved or added run) can land on: `resume_first_day`, and never before
    tomorrow in her own time zone (`today`) when that isn't Melbourne's."""
    return max(resume_first_day(now), today + timedelta(days=1))


def still_on_watch(day: date, coros_name: str | None, now: datetime, today: date) -> bool:
    """Whether a run on `day` the sync put on the watch (`coros_name`) stays there after an app change at `now`: only
    the nightly sync updates the watch, and it can't reach a day before `earliest_change_day`."""
    return bool(coros_name) and day < earliest_change_day(now, today)


def resume_due(today: date, state: PauseState) -> bool:
    """Whether today is the pause's last day off (or later: a missed night), so tonight resumes the plan."""
    return bool(state.paused and state.paused_on and state.paused_until and today.isoformat() >= state.paused_until)


def resume_if_due(database: Database, user_id: str, today: date, state: PauseState) -> ResumeSummary | None:
    """Resume from tomorrow when `resume_due`, else None.

    An overdue resume still starts tomorrow, so the runs move further: the conservative choice. When the app resumed
    the plan after `state` was read, the night goes on as normal and this returns None.
    """
    if not resume_due(today, state):
        return None
    try:
        return resume_plan(database, user_id, today, today + timedelta(days=1))
    except PlanPauseError:
        now = read_pause_state(database, user_id)
        # A re-pause on another day (resumed, then paused again) counts as already resumed too: the night goes on.
        if now.paused and now.paused_on == state.paused_on:
            raise
        print("run_nightly: plan already resumed in the app")
        return None


def read_return_from_break(database: Database, user_id: str, today: date, plan: dict | None = None) -> dict | None:
    """`{days_off, first_run_back, resume_id}` on a night before the first run back from the active plan's latest resume, when
    she'll have gone `LONG_BREAK_DAYS`+ days without a run by then (counted from her last done run, or the plan's
    start without one), the first week back hasn't been eased for this resume yet (`mark_break_eased`) and the coach
    hasn't changed the plan since the resume; else None. Read-only, no health data.

    The first run back is her earliest planned run on or after the resume's first day, so a skipped or moved run
    passes the flag on to the next one. `plan`: her active plan when the caller already read it."""
    plan = plan or read_active_plan(database, user_id)
    resume = plan and _latest_resume(database, plan["id"])
    if not resume or resume["coach_asked_at"]:
        return None
    # Any status: the resume's first day stays put after the coach or a skip replaces its rows.
    [start] = database.execute(f"SELECT MIN(scheduled_date) AS day FROM {RUNS_TABLE} WHERE adjustment_id = ?",
                               (resume["id"],))
    if start["day"] is None:
        return None
    [first] = database.execute(
        f"SELECT MIN(scheduled_date) AS day FROM {RUNS_TABLE} WHERE plan_id = ? AND status = 'planned'"
        f" AND scheduled_date >= ? AND COALESCE(session_type, '') NOT IN ({', '.join('?' * len(NON_RUN_SESSION_TYPES))})",
        (plan["id"], start["day"], *NON_RUN_SESSION_TYPES))
    if first["day"] is None or today.isoformat() >= first["day"]:
        return None
    if database.execute(
            "SELECT id FROM adjustments WHERE plan_id = ? AND source IN ('nightly', 'check_in') AND used_ai = 1"
            " AND created_at > ? LIMIT 1", (plan["id"], resume["created_at"])):
        return None  # the coach has already acted (a plain-code move of a missed run isn't the coach)
    [last] = database.execute(
        f"SELECT MAX(scheduled_date) AS day FROM {RUNS_TABLE} WHERE user_id = ? AND status = 'completed'"
        " AND scheduled_date < ?",
        (user_id, first["day"]))
    days_off = (date.fromisoformat(first["day"]) - date.fromisoformat(last["day"] or plan["start_date"])).days
    if days_off < LONG_BREAK_DAYS:
        return None
    return {"days_off": days_off, "first_run_back": first["day"], "resume_id": resume["id"]}


def mark_break_eased(database: Database, resume_id: str, now: datetime) -> None:
    """Record that the nightly check eased the first week back for the resume `resume_id` (`read_return_from_break`'s,
    or found it already easy), so it isn't eased again on the nights before the first run back. The column keeps its
    old name."""
    database.execute("UPDATE adjustments SET coach_asked_at = ? WHERE id = ?", (utc_stamp(now), resume_id))


def _latest_resume(database: Database, plan_id: str) -> dict | None:
    """The plan's latest resume adjustment, or None. app_edit only: the coach's own `pause`-kind changes aren't one."""
    rows = database.execute(
        "SELECT id, created_at, coach_asked_at FROM adjustments WHERE plan_id = ? AND source = 'app_edit'"
        " AND kind = 'pause' ORDER BY created_at DESC LIMIT 1", (plan_id,))
    return rows[0] if rows else None


def main() -> None:
    # here, so the app server's start-up skips COROS
    from backend.account_logins import user_credentials
    from backend.calendar_sync import sync_calendar
    from backend.cli_errors import cli_failures, resolve_user_id

    parser = argparse.ArgumentParser(description="Pause the plan, or resume it with the remaining runs moved later.")
    parser.add_argument("--user-id", help="whose plan (default: the only user)")
    commands = parser.add_subparsers(dest="command", required=True)
    pause = commands.add_parser("pause", help="pause from today: no runs on COROS from tomorrow")
    pause.add_argument(
        "--back", dest="back_on", type=date.fromisoformat,
        help="first day back: the nightly check resumes the plan the night before (pausing after 22:00"
        " with tomorrow as the return date resumes a day later)",
    )
    resume = commands.add_parser("resume", help="resume: the remaining runs move later by the days paused")
    resume.add_argument("--from", dest="first_day", type=date.fromisoformat, help="first day back (default: tomorrow)")
    args = parser.parse_args()

    today = datetime.now(_MELBOURNE).date()
    with cli_failures((PlanPauseError,)) as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        if args.command == "pause":
            paused = pause_plan(database, user_id, today, args.back_on)
            left = paused.left_off
            back = f", back on {paused.back_on}" if paused.back_on else ""
            print(f"paused from {paused.paused_on}: week {left.week} of {left.weeks_total}, {left.done} runs done{back}")
        else:
            resumed = resume_plan(database, user_id, today, args.first_day or today + timedelta(days=1))
            print(f"resumed from {resumed.first_day}: {resumed.moved} runs moved {resumed.shift_days} days later")
            if line := resumed.leg_days_line():
                print(line)
            if resumed.past_target:
                print("warning: the plan now ends after its target date")
        stage.name = "COROS sync"
        sync_calendar(database, user_credentials(database, secrets, user_id), user_id, today)


if __name__ == "__main__":
    main()
