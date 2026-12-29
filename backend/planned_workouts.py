"""Cadence's live workouts and their planned minutes.

Live means either ad-hoc (`plan_id` NULL) or of an active plan: a paused plan's runs are live
again only once it's resumed. The calendar sync reads live 'planned' rows; the nightly check reads today's live
'planned', 'completed' and 'missed' rows, so a rerun sees the results it saved before. Neither reads the done one-offs the nightly
check saves for unplanned runs; the held read of past days (for the planner's weekly rules) does. The skipped read (with
each skip's reason) is for the nightly check and its planner only.
"""

import json
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import NamedTuple

from backend.db import Database, TursoError, TursoSqlError
from backend.workout_steps import block_seconds, coros_steps, round_minutes, run_step_minutes, step_blocks

RUN_TYPES = {"walk_run": "walk", "long_easy_run": "long"}  # the Plan reply's kind by session type; any other run: 'run'

# The share of its planned minutes that makes a run count as done in full: the nightly check's
# "full" vs "partial", and the Today line's "as planned" vs "shorter".
COMPLETE_SHARE = 0.8  # forgives a short cool-down or an early watch stop, not a run cut in half

# The words a session's saved status is stored as (runs and strength days). Replies and the coach never pass a saved
# status through: `reply_status` turns it into the word they use, so the stored words can change without them.
PLANNED_STATUS, DONE_STATUS, SKIPPED_STATUS, MISSED_STATUS, REPLACED_STATUS = (
    "planned", "completed", "skipped", "missed", "replaced")
_REPLY_STATUSES = {DONE_STATUS: "done"}  # the app and the coach still say `done`


def reply_status(status: str) -> str:
    """A saved session status as replies and the coach say it (`done` for a done session)."""
    return _REPLY_STATUSES.get(status, status)


def reply_kind(row: dict) -> str:
    """A run's kind as the Plan reply says it, from its `session_type`: `walk` (walk-run), `long` or `run` (also a
    one-off with no session type)."""
    return RUN_TYPES.get(row["session_type"], "run")


# Where sessions are read from. `run_workouts` (a view, migration 0038) holds runs only, so walks from the watch and
# strength days never count as running: every read of saved runs uses it. Activities and the nightly results also
# list walks (`RUNS_AND_WALKS_SQL`); strength reads use `strength_days.STRENGTH_SQL`. Writes go to `workouts`.
RUNS_TABLE = "run_workouts"
RUNS_AND_WALKS_SQL = "type IN ('run', 'walk')"


_LIVE_SELECT_SQL = (
    "SELECT w.id, w.plan_id, w.scheduled_date, w.type, w.title, w.steps_json, w.coros_name,"
    " w.planned_duration_seconds, w.planned_distance_km, w.session_type{extra_columns}"
    " FROM {table} w LEFT JOIN plans p ON p.id = w.plan_id"
    " WHERE w.user_id = ? AND w.status IN ({statuses}) AND w.scheduled_date BETWEEN ? AND ?"
    " AND (w.plan_id IS NULL OR p.status = 'active')"
    "{one_offs}"
    " ORDER BY {order}"
)
# One-off runs the nightly check saved: a rerun sees their activities as extras again, so its decision doesn't change.
# Workout Detail leaves them out too: a stray run isn't a planned run.
NO_ONE_OFFS_SQL = " AND NOT (w.plan_id IS NULL AND w.coros_name IS NULL AND w.status = 'completed')"
# Walks she added in the app (a watch walk is a done one-off, left out with NO_ONE_OFFS_SQL): read from `workouts`
# beside the runs-only reads, never through them, so no running number counts them.
ADDED_WALK_WHERE = "w.type = 'walk' AND w.plan_id IS NULL"
ADDED_WALKS_SQL = f" AND {ADDED_WALK_WHERE}" + NO_ONE_OFFS_SQL
_PLANNED = {"extra_columns": "", "statuses": "'planned'", "order": "w.scheduled_date"}
_DAY = {"extra_columns": ", w.status, w.coros_activity_id", "statuses": "'planned', 'completed', 'missed'",
        "order": "w.created_at, w.id"}
_LIVE_PLANNED_SQL = _LIVE_SELECT_SQL.format(table=RUNS_TABLE, one_offs=NO_ONE_OFFS_SQL, **_PLANNED)
_LIVE_DAY_SQL = _LIVE_SELECT_SQL.format(table=RUNS_TABLE, one_offs=NO_ONE_OFFS_SQL, **_DAY)
# Runs and her added walks in one read: a watch walk is a one-off, so an added walk is the only kind left.
_RUNS_AND_ADDED_WALKS_SQL = f" AND w.{RUNS_AND_WALKS_SQL}" + NO_ONE_OFFS_SQL
_PLANNED_FOR_WATCH_SQL = _LIVE_SELECT_SQL.format(table="workouts", one_offs=_RUNS_AND_ADDED_WALKS_SQL, **_PLANNED)
_DAY_COMPARISON_SQL = _LIVE_SELECT_SQL.format(table="workouts", one_offs=_RUNS_AND_ADDED_WALKS_SQL, **_DAY)
_DAY_ADDED_WALKS_SQL = _LIVE_SELECT_SQL.format(table="workouts", one_offs=ADDED_WALKS_SQL, **_DAY)
# Past days, so it keeps the one-offs: a run she did counts for run days in a row whoever's entry it came from.
_LIVE_HELD_SQL = _LIVE_SELECT_SQL.format(
    table=RUNS_TABLE, extra_columns="", statuses="'planned', 'completed'", one_offs="", order="w.scheduled_date")
_LIVE_SKIPPED_SQL = _LIVE_SELECT_SQL.format(
    table=RUNS_TABLE,
    extra_columns=", w.skip_reason", statuses="'skipped'", one_offs="", order="w.scheduled_date")


def first_day_sql(table: str = "") -> str:
    """The plan's `first_day` column for a SELECT: the first day she trains (`plans.first_day`, a mid-week start), its
    `start_date` (week 1's Monday) on a plan saved before a start day could be picked. `table`: the plans alias."""
    prefix = f"{table}." if table else ""
    return f"COALESCE({prefix}first_day, {prefix}start_date) AS first_day"


ACTIVE_PLAN_COLUMNS = ("id, start_date, weeks_total, target_date, days_per_week, strength_days_per_week,"
                       f" strength_session_minutes, strength_goal, progression, max_run_min, {first_day_sql()}")
ACTIVE_PLAN_WHERE = "user_id = ? AND status = 'active'"


def read_active_plan(database: Database, user_id: str) -> dict | None:
    """The user's active plan (id, start_date: week 1's Monday, first_day: the first day she trains, weeks_total,
    target_date, days_per_week, strength_days_per_week, progression, max_run_min), or None; a paused one isn't. Use it for what only runs while the plan is live (the
    coach, reminders, skips); `read_current_plan` for what a paused plan still shows or blocks."""
    rows = database.execute(f"SELECT {ACTIVE_PLAN_COLUMNS} FROM plans WHERE {ACTIVE_PLAN_WHERE}", (user_id,))
    return rows[0] if rows else None  # at most one: the one_active_plan index


def list_users_for_nightly(database: Database) -> list[str]:
    """Who gets a nightly run: everyone with an active or paused plan (a paused plan's runs still leave the watch)
    or a stored COROS login (her done runs are still saved), by id."""
    rows = database.execute(
        "SELECT user_id FROM plans WHERE status IN ('active', 'paused')"
        " UNION SELECT user_id FROM account_logins WHERE service = 'coros' ORDER BY user_id")
    return [row["user_id"] for row in rows]


# An active plan is over once its target date has passed and nothing of it is planned from today on (runs or strength
# days): a resume can push runs past the target date, so the date alone isn't enough. No target date: never over.
# Runs and walks she added still planned hold it open too: a finished plan hides them in the app, so she couldn't
# skip them.
_OVER_PLAN_WHERE = (
    " WHERE user_id = ? AND status = 'active' AND target_date < ?"
    " AND NOT EXISTS (SELECT 1 FROM workouts w WHERE w.plan_id = plans.id"
    " AND w.status = 'planned' AND w.scheduled_date >= ?)"
    " AND NOT EXISTS (SELECT 1 FROM workouts a WHERE a.plan_id IS NULL AND a.user_id = plans.user_id"
    f" AND a.{RUNS_AND_WALKS_SQL} AND a.status = 'planned' AND a.scheduled_date >= ?)"
)


def finish_past_plan(database: Database, user_id: str, today: date, dry_run: bool = False) -> bool:
    """Mark her active plan 'finished' once it's over (`_OVER_PLAN_WHERE`), so a new plan can be built and the screens
    show no plan. A paused plan is left alone. Returns whether it was finished (with `dry_run`: would be)."""
    params = (user_id, *[today.isoformat()] * 3)
    if dry_run:
        return bool(database.execute("SELECT id FROM plans" + _OVER_PLAN_WHERE, params))
    return bool(database.execute("UPDATE plans SET status = 'finished'" + _OVER_PLAN_WHERE + " RETURNING id", params))


def read_current_plan(database: Database, user_id: str) -> dict | None:
    """The user's active or paused plan (id, goal_type, status, start_date (week 1's Monday), first_day (the first day
    she trains), weeks_total, paused_on, target_date, days_per_week, strength_days_per_week, strength_session_minutes,
    strength_goal, progression, max_run_min), or None. Use it where a paused plan still counts
    (screens, a new plan's clash check); `read_active_plan` where it doesn't."""
    rows = database.execute(
        "SELECT id, goal_type, status, start_date, weeks_total, paused_on, target_date, days_per_week,"
        f" strength_days_per_week, strength_session_minutes, strength_goal, progression, max_run_min,"
        f" {first_day_sql()} FROM plans WHERE user_id = ? AND status IN ('active', 'paused')",
        (user_id,),
    )
    return rows[0] if rows else None  # at most one: the one_active_plan index


def read_planned_workouts(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """The user's live planned workouts from first_day to last_day (ISO dates), by date."""
    return database.execute(_LIVE_PLANNED_SQL, (user_id, first_day, last_day))


def read_day_workouts(database: Database, user_id: str, day: str) -> list[dict]:
    """The user's live workouts on `day` (ISO date) still planned or already saved done/missed, oldest first."""
    return database.execute(_LIVE_DAY_SQL, (user_id, day, day))


def read_planned_for_watch(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """`read_planned_workouts` plus her added walks still planned: what the calendar sync puts on the watch."""
    return database.execute(_PLANNED_FOR_WATCH_SQL, (user_id, first_day, last_day))


def read_day_added_walks(database: Database, user_id: str, day: str) -> list[dict]:
    """Her added walks on `day` still planned or saved done/missed, with `read_day_workouts`' columns."""
    return database.execute(_DAY_ADDED_WALKS_SQL, (user_id, day, day))


def read_day_comparison_workouts(database: Database, user_id: str, day: str) -> list[dict]:
    """`read_day_workouts` plus her added walks that day: what the day's COROS activities are compared with, so the
    activity linked to an added walk's entry pairs with it and is never taken for a run. Comparisons only: every
    other reader of the day's runs stays runs-only."""
    return database.execute(_DAY_COMPARISON_SQL, (user_id, day, day))


def read_held_workouts(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """The user's live workouts from first_day to last_day still planned or done (not missed), by date,
    including the done one-offs saved for unplanned runs."""
    return database.execute(_LIVE_HELD_SQL, (user_id, first_day, last_day))


TOO_BUSY_SKIP_REASON = "too-busy"  # the one skip the nightly check makes up like a miss (`missed_run_moves`)
SKIP_REASONS = ("not-up-to-it", TOO_BUSY_SKIP_REASON, "injury")  # the workouts.skip_reason CHECK


def can_skip(row: dict, today: date) -> bool:
    """Only a planned run or strength day, today or later, of an active plan (`plan_status`) or added by her (no
    `plan_id`), can be skipped."""
    return (row["status"] == "planned" and row["scheduled_date"] >= today.isoformat()
            and (row["plan_id"] is None or row["plan_status"] == "active"))


def read_skipped_workouts(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """The user's live skipped workouts from first_day to last_day (ISO dates), by date, with their `skip_reason`."""
    return database.execute(_LIVE_SKIPPED_SQL, (user_id, first_day, last_day))


# Saving workouts. Plan changes never edit a workout: the old row becomes 'replaced' and the new row carries the
# change's adjustment. Each helper returns one (sql, params) for `database.batch`; replace old rows before
# inserting new ones, or the one-live-workout-per-day index refuses a new row on a still-planned day.

# What a copy of a workout keeps: everything but its date, status, results and COROS name.
COPY_COLUMNS = ("type", "title", "steps_json", "planned_duration_seconds", "planned_distance_km", "session_type",
                "why_today")
_INSERT_INTO = (
    "INSERT INTO workouts (id, user_id, plan_id, adjustment_id, scheduled_date, {columns}, status, created_at)"
).format(columns=", ".join(COPY_COLUMNS))
_INSERT_VALUES = "?, ?, ?, ?, ?, {marks}, 'planned', ?".format(marks=", ".join("?" * len(COPY_COLUMNS)))
_INSERT_SQL = f"{_INSERT_INTO} VALUES ({_INSERT_VALUES})"
# The same insert, run only while its adjustment row exists (see `replace_all_or_fail`).
_GUARDED_INSERT_SQL = f"{_INSERT_INTO} SELECT {_INSERT_VALUES} WHERE EXISTS (SELECT 1 FROM adjustments WHERE id = ?)"


def read_workout_for_copy(database: Database, user_id: str, workout_id: str) -> dict | None:
    """One of the user's workouts, with only the COPY_COLUMNS, or None if it isn't theirs."""
    rows = database.execute(
        f"SELECT {', '.join(COPY_COLUMNS)} FROM {RUNS_TABLE} WHERE id = ? AND user_id = ?", (workout_id, user_id))
    return rows[0] if rows else None


def copied_workout_insert(row: dict, user_id: str, plan_id: str, adjustment_id: str | None, day: str,
                          why_today: str | None, now: str) -> tuple[str, tuple]:
    """A new planned copy of `row` (its COPY_COLUMNS) on `day`, with `why_today` as its WHY TODAY line."""
    values = tuple(why_today if column == "why_today" else row[column] for column in COPY_COLUMNS)
    return _INSERT_SQL, (str(uuid.uuid4()), user_id, plan_id, adjustment_id, day, *values, now)


def planner_workout_insert(workout: dict, user_id: str, plan_id: str, adjustment_id: str | None,
                           now: str, bands: dict | None) -> tuple[str, tuple]:
    """A new planned run from a checked planner workout: its blocks become coros-mcp steps with her
    `heart_rate_bands` (None: no heart-rate targets)."""
    row = {"type": "run", "title": workout["title"],
           "steps_json": json.dumps(coros_steps(workout["blocks"], bands)),
           "planned_duration_seconds": block_seconds(workout["blocks"]),
           "planned_distance_km": None, "session_type": workout["session_type"]}
    return copied_workout_insert(row, user_id, plan_id, adjustment_id, workout["date"], workout["why_today"], now)


def replace_workout_update(workout_id: str) -> tuple[str, tuple]:
    """Mark a planned workout replaced. A done or missed one keeps its result."""
    return "UPDATE workouts SET status = 'replaced' WHERE id = ? AND status = 'planned'", (workout_id,)


def shift_planned_workouts_statements(database: Database, user_id: str, plan_id: str, from_date: str, days: int,
                                      adjustment_id: str, now: str, keep_off_skipped_days: bool = False,
                                      ) -> tuple[list[tuple[str, tuple]], list[str]]:
    """Move every planned run of the plan from `from_date` (ISO) on `days` later: (statements for `database.batch`,
    the new dates in order). Old rows are replaced first, then copies carrying `adjustment_id` keep their WHY TODAY.
    With `keep_off_skipped_days` (check-ins), a run that would land on a day she skipped is dropped, not moved:
    that day stays free. Resume leaves it off and moves every run."""
    rows = database.execute(
        f"SELECT id, scheduled_date, status, {', '.join(COPY_COLUMNS)} FROM {RUNS_TABLE}"
        " WHERE plan_id = ? AND status IN ('planned', 'skipped') AND scheduled_date >= ? ORDER BY scheduled_date",
        (plan_id, from_date),
    )
    skipped = {row["scheduled_date"] for row in rows if row["status"] == "skipped" and keep_off_skipped_days}
    planned = [row for row in rows if row["status"] == "planned"]
    moved = [(row, (date.fromisoformat(row["scheduled_date"]) + timedelta(days=days)).isoformat()) for row in planned]
    # Old rows first: the one-live-workout-per-day index would refuse a new row on a still-planned day.
    statements = [replace_workout_update(row["id"]) for row, _ in moved]
    kept = [(row, day) for row, day in moved if day not in skipped]
    statements += [copied_workout_insert(row, user_id, plan_id, adjustment_id, day, row["why_today"], now)
                   for row, day in kept]
    return statements, [day for _, day in kept]


def move_goal_date_statement(plan_id: str, weeks: int, new_target: str) -> tuple[str, tuple]:
    """The plan's goal date moved to `new_target` and its length `weeks` whole weeks longer (a check-in's restart
    weeks, a slower pace), as a statement for `database.batch`."""
    return ("UPDATE plans SET target_date = ?, weeks_total = weeks_total + ? WHERE id = ?", (new_target, weeks, plan_id))


def plan_week(start: date, day: date) -> int:
    """The plan week `day` falls in, week 1 being the 7 days from `start`; 0 or less before the plan starts."""
    return (day - start).days // 7 + 1


def plan_week_start(start: date, day: date) -> date:
    """The first day of the plan week `day` falls in."""
    return start + timedelta(weeks=plan_week(start, day) - 1)


def next_plan_week_start(start: date, day: date) -> date:
    """The first day of the plan week after the one `day` falls in."""
    return plan_week_start(start, day) + timedelta(weeks=1)


def adjustment_insert(adjustment_id: str, user_id: str, plan_id: str, source: str, kind: str, reason: str,
                      used_ai: bool, created_at: str) -> tuple[str, tuple]:
    """One `adjustments` row as a statement for `database.batch`."""
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (adjustment_id, user_id, plan_id, source, kind, reason, int(used_ai), created_at))


def guarded_adjustment_insert(adjustment_id: str, user_id: str, plan_id: str, source: str, kind: str, reason: str,
                              used_ai: bool, created_at: str, expected_changes: int) -> tuple[str, tuple]:
    """An `adjustments` row that fails the whole `database.batch` unless the statement just before it changed
    exactly `expected_changes` rows: otherwise `changes()` makes `kind` NULL and its NOT NULL constraint fails."""
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " VALUES (?, ?, ?, ?, CASE WHEN changes() = ? THEN ? END, ?, ?, ?)",
            (adjustment_id, user_id, plan_id, source, expected_changes, kind, reason, int(used_ai), created_at))


def fail_batch_if_exists(user_id: str, plan_id: str, exists_sql: str, params: tuple) -> tuple[str, tuple]:
    """A statement that fails its whole `database.batch` when `exists_sql` (a SELECT, with `params`) finds a row: it
    inserts an adjustment with no `kind`, which the NOT NULL constraint refuses; otherwise it inserts nothing. Being a
    write, it reads under SQLite's one-writer lock, so a row saved just before the batch is still seen."""
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            f" SELECT ?, ?, ?, NULL, NULL, '', 0, '' WHERE EXISTS ({exists_sql})",
            (str(uuid.uuid4()), user_id, plan_id, *params))


def fail_batch_unless_exists(user_id: str, plan_id: str, exists_sql: str, params: tuple) -> tuple[str, tuple]:
    """`fail_batch_if_exists` the other way round: fails the batch when `exists_sql` finds no row."""
    return fail_batch_if_exists(user_id, plan_id, f"SELECT 1 WHERE NOT EXISTS ({exists_sql})", params)


# A day that holds one of her planned or done workouts (the plan's or one she added) or a missed or skipped run of her
# current plan (active or paused; a replaced plan's leftovers hold nothing): no run may be moved there. The
# one-live-workout-per-day index covers only planned and done plan rows.
_TAKEN_DAY_WHERE = ("user_id = ? AND scheduled_date BETWEEN ? AND ?"
                    " AND (status IN ('planned', 'completed') OR (status IN ('missed', 'skipped')"
                    " AND plan_id IN (SELECT id FROM plans WHERE user_id = ? AND status IN ('active', 'paused'))))")


def read_taken_days(database: Database, user_id: str, first_day: str, last_day: str) -> set[str]:
    """The days (ISO) from first_day to last_day no run may be moved to (`_TAKEN_DAY_WHERE`)."""
    return {row["scheduled_date"] for row in database.execute(
        f"SELECT scheduled_date FROM {RUNS_TABLE} WHERE {_TAKEN_DAY_WHERE}", (user_id, first_day, last_day, user_id))}


def fail_batch_if_day_taken(user_id: str, plan_id: str, day: str) -> tuple[str, tuple]:
    """A statement that fails its whole `database.batch` when `day` (ISO) is taken (`_TAKEN_DAY_WHERE`), through
    `fail_batch_if_exists`."""
    return fail_batch_if_exists(user_id, plan_id, f"SELECT 1 FROM {RUNS_TABLE} WHERE {_TAKEN_DAY_WHERE}",
                                (user_id, day, day, user_id))


def plan_week_upsert(plan_id: str, week: dict) -> tuple[str, tuple]:
    """Save one of a planner reply's week names (`week`, `title`, `phase`, `deload`, `focus`), replacing the saved one."""
    return ("INSERT INTO plan_weeks (plan_id, week, title, phase, deload, focus) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (plan_id, week) DO UPDATE SET title = excluded.title, phase = excluded.phase,"
            " deload = excluded.deload, focus = excluded.focus",
            (plan_id, week["week"], week["title"], week["phase"], int(week["deload"]), week["focus"]))


def plan_week_number(start_date: str, weeks_total: int, day: date) -> int:
    """The plan week `day` falls in, counted from `start_date` (ISO) and clamped to 1..weeks_total."""
    return min(max(plan_week(date.fromisoformat(start_date), day), 1), weeks_total)


# The nightly check's plain-code adjustments (source 'nightly', no AI) by kind: a move of today's missed or skipped
# session, or an ease or hold (which keeps each run's day). Only a move saves a move kind with no AI. The sessions the
# same night's shift slides a day later sit under their own nightly no-AI 'reschedule' adjustment: not a moved copy,
# so they still count in a week's level.
PLAIN_MOVE_KINDS = ("missed", "skip")
PLAIN_EASE_KINDS = ("fatigue", "period")


def sql_values(values: tuple[str, ...]) -> str:
    """Fixed values as an SQL list for `IN (...)`: only for constants, never for input."""
    return ", ".join(f"'{value}'" for value in values)


# `moved_copy`: the row is the planned copy of a nightly plain-code move ('nightly', no AI, kind 'missed' or 'skip',
# which leaves the original missed or skipped; the shift's sliding sessions are 'reschedule', so never a moved copy; only a move saves that kind with no AI, as it never shares a night
# with an ease or a hold), or a nightly no-AI ease or hold's row ('fatigue' or 'period') that replaced one on its day
# (an ease or hold keeps the day), as long as no row the app or the coach put on that day after the move (saved later,
# rowid breaking a same-second tie) was replaced there too (it may be the one the ease took over from: her real run,
# which counts); one that left the day before the move never was. Any other row on that day still counts. A
# copy moved to another day by the app or the coach loses it: no column links a copy to its original. The table, not
# `run_workouts`: the tie-break needs `rowid`, which a view lacks, and the adjustment joins already leave out strength
# days (they never carry one).
_MOVED_COPY_SQL = (
    ", w.plan_id IS NOT NULL AND EXISTS (SELECT 1 FROM workouts o JOIN adjustments oa ON oa.id = o.adjustment_id"
    " WHERE o.plan_id = w.plan_id AND o.scheduled_date = w.scheduled_date AND (o.id = w.id OR (o.status = 'replaced'"
    f" AND a.source = 'nightly' AND a.used_ai = 0 AND a.kind IN ({sql_values(PLAIN_EASE_KINDS)})"
    " AND NOT EXISTS (SELECT 1 FROM workouts p JOIN adjustments pa ON pa.id = p.adjustment_id"
    " WHERE p.plan_id = w.plan_id AND p.scheduled_date = w.scheduled_date AND p.status = 'replaced'"
    " AND (pa.source <> 'nightly' OR pa.used_ai = 1)"
    " AND (p.created_at > o.created_at OR (p.created_at = o.created_at AND p.rowid > o.rowid)))))"
    f" AND oa.source = 'nightly' AND oa.used_ai = 0 AND oa.kind IN ({sql_values(PLAIN_MOVE_KINDS)})) AS moved_copy"
)
_SCREEN_ROWS_SQL = (
    "SELECT w.id, w.scheduled_date, w.type, w.title, w.steps_json, w.planned_duration_seconds, w.planned_distance_km,"
    " w.status, w.session_type, w.why_today, a.reason AS adjustment_reason, w.actual_duration_seconds, w.actual_distance_km"
    "{moved_copy}"
    " FROM {table} w LEFT JOIN adjustments a ON a.id = w.adjustment_id"
    " WHERE w.user_id = ? AND {owner} AND w.scheduled_date BETWEEN ? AND ? AND w.status IN ({statuses})"
    " ORDER BY w.scheduled_date, w.created_at, w.id"
)
_PLAN_STATUSES = "'planned', 'completed', 'missed', 'skipped'"
_PLAN_ROWS_SQL = _SCREEN_ROWS_SQL.format(table=RUNS_TABLE, owner="w.plan_id = ?", statuses=_PLAN_STATUSES,
                                        moved_copy="")
_LEVEL_ROWS_SQL = _SCREEN_ROWS_SQL.format(table=RUNS_TABLE, owner="w.plan_id = ?", statuses=_PLAN_STATUSES,
                                         moved_copy=_MOVED_COPY_SQL)
_AD_HOC_ROWS_SQL = _SCREEN_ROWS_SQL.format(table=RUNS_TABLE, owner="w.plan_id IS NULL",
                                           statuses="'planned', 'completed'", moved_copy="")
_ADDED_WALK_ROWS_SQL = _SCREEN_ROWS_SQL.format(table="workouts", owner="1" + ADDED_WALKS_SQL,
                                               statuses="'planned', 'completed'", moved_copy="")


def read_plan_workouts(database: Database, user_id: str, plan_id: str, first_day: str, last_day: str,
                       with_moved_copy: bool = False) -> list[dict]:
    """The plan's runs from first_day to last_day (ISO dates) that aren't replaced, with their WHY TODAY
    (`why_today`, else the linked adjustment's `reason`) and actuals; by date, oldest row first. `with_moved_copy`:
    each row's `moved_copy` too, which a week's level needs (`level_rows`); screens leave it out, as it costs a
    lookup per row."""
    sql = _LEVEL_ROWS_SQL if with_moved_copy else _PLAN_ROWS_SQL
    return database.execute(sql, (user_id, plan_id, first_day, last_day))


def read_ad_hoc_workouts(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """Her runs outside the plan from first_day to last_day, with read_plan_workouts' columns: runs she added (still
    planned or done) and the done one-offs saved for stray runs. Skipped and missed ones are left out."""
    return database.execute(_AD_HOC_ROWS_SQL, (user_id, first_day, last_day))


def read_outside_plan(database: Database, user_id: str, first_day: str, last_day: str) -> tuple[list[dict], list[dict]]:
    """For Plan and Today, in one trip: `read_ad_hoc_workouts`' runs, and her added walks still planned or done with
    the same columns. The walks come apart, as they never count as running; her watch walks aren't among them
    (Activities shows those)."""
    params = (user_id, first_day, last_day)
    runs, walks = database.read_many([(_AD_HOC_ROWS_SQL, params), (_ADDED_WALK_ROWS_SQL, params)])
    return runs, walks


def read_done_runs(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """Every done run (never a walk from the watch) from first_day to last_day (ISO dates), plan runs and one-offs alike, by date: its
    `scheduled_date`, actuals (`actual_distance_km`, `actual_duration_seconds`, `actual_avg_hr`) and `session_type`."""
    return database.execute(
        "SELECT scheduled_date, actual_distance_km, actual_duration_seconds, actual_avg_hr, session_type"
        f" FROM {RUNS_TABLE} WHERE user_id = ? AND status = 'completed' AND scheduled_date BETWEEN ? AND ?"
        " ORDER BY scheduled_date",
        (user_id, first_day, last_day),
    )


DAY_PREFERENCE = (DONE_STATUS, PLANNED_STATUS, MISSED_STATUS)


def rows_by_day(rows: list[dict]) -> dict[date, list[dict]]:
    """Runs' or strength days' rows grouped by their scheduled day, in the same order; a day without any gives []."""
    by_day = defaultdict(list)
    for row in rows:
        by_day[date.fromisoformat(row["scheduled_date"])].append(row)
    return by_day


def pick_day_workout(rows: list[dict], preference: tuple[str, ...] = DAY_PREFERENCE) -> dict | None:
    """The day's one run from its rows: the first status in `preference` wins (a done run over a planned
    one, then missed); None when no row has one of those statuses."""
    for status in preference:
        for row in rows:
            if row["status"] == status:
                return row
    return None


def _step_total(steps: list[dict], key: str) -> float:
    """Total `key` ("duration_minutes" or "duration_meters") of coros-mcp steps, counting a repeat group
    ({"repeat": n, "steps": [...]}) n times. A step with neither key is invalid (KeyError)."""
    total = 0
    for step in steps:
        if "repeat" in step:
            if type(step["repeat"]) is not int or step["repeat"] < 0:
                raise ValueError("repeat must be a whole number")
            total += step["repeat"] * _step_total(step["steps"], key)
        elif "duration_minutes" in step or "duration_meters" in step:
            total += step.get(key, 0)
        else:
            raise KeyError(key)
    return total


def step_minutes(steps: list[dict]) -> float:
    """Total minutes of already-parsed coros-mcp steps (walks too), counting each repeat: what the watch entry's
    name rounds (`calendar_sync`)."""
    return _step_total(steps, "duration_minutes")


def parse_steps(steps_json) -> tuple[list[dict], float] | None:
    """The coros-mcp step list and its total minutes (0 for distance-only steps), or None if it's missing,
    unparseable, or has neither minutes nor metres."""
    try:
        steps = json.loads(steps_json)
        if not isinstance(steps, list):
            return None
        minutes = _step_total(steps, "duration_minutes")
        meters = _step_total(steps, "duration_meters")
    except (TypeError, ValueError, KeyError):
        return None
    return (steps, minutes) if minutes > 0 or meters > 0 else None


def display_blocks(parsed) -> list[dict]:
    """A workout's watch steps (its `parse_steps` result) as the app shows them (`step_blocks`); [] when they
    couldn't be read."""
    return step_blocks(parsed[0]) if parsed else []


# Sessions run easy all through: the check-in counts them, and the app gives them its how-it-should-feel tips.
EASY_SESSION_TYPES = ("easy_run", "walk_run", "long_easy_run")


_NOT_PARSED = object()


def planned_minutes(row: dict, parsed=_NOT_PARSED) -> float | None:
    """A planned workout's minutes: its steps' total, else `planned_duration_seconds`, else None (a distance-only run, so
    it's measured on `planned_distance_km`). `parsed`: its `parse_steps` result, when the caller already has it."""
    if parsed is _NOT_PARSED:
        parsed = parse_steps(row.get("steps_json"))
    if parsed is not None and parsed[1] > 0:
        return parsed[1]
    seconds = row.get("planned_duration_seconds")
    return seconds / 60 if seconds else None


def planned_run_minutes(row: dict, parsed=_NOT_PARSED) -> float | None:
    """A planned workout's running minutes: its saved steps' run steps only (walks left out, `run_step_minutes`).
    Without timed steps, `planned_minutes`: no step detail, so all of it counts as running. `parsed`: as
    `planned_minutes`."""
    if parsed is _NOT_PARSED:
        parsed = parse_steps(row.get("steps_json"))
    if parsed is not None and parsed[1] > 0:
        return run_step_minutes(parsed[0])
    return planned_minutes(row, parsed)


class WholeMinutes(NamedTuple):
    total: int
    running: int


def whole_minutes(row: dict, parsed=_NOT_PARSED) -> WholeMinutes:
    """A planned workout's total and running minutes, each whole (`round_minutes`, per run, as the coach's checks
    count them); 0 for a distance-only run. `parsed`: as `planned_minutes`."""
    if parsed is _NOT_PARSED:
        parsed = parse_steps(row.get("steps_json"))
    return WholeMinutes(round_minutes(planned_minutes(row, parsed)), round_minutes(planned_run_minutes(row, parsed)))


def level_rows(rows: list[dict]) -> list[dict]:
    """`read_plan_workouts(..., with_moved_copy=True)` rows as a week's level counts them: a run the nightly check
    moved (`moved_copy`) counts once, as its missed or skipped original."""
    return [row for row in rows if not row.get("moved_copy")]


def week_level(rows: list[dict]) -> dict:
    """A plan week's `WEEK_BASELINE_KEYS` in whole minutes per run (`level_rows`: a moved run once), then added up: the
    longest run by total (ties to the fewer running minutes) and the week's totals. An empty week is all 0: no
    fallback here."""
    return week_level_of([whole_minutes(row) for row in level_rows(rows)])


def full_week_minutes(run_minutes: list[int], run_days: int) -> int:
    """A short week 1's whole minutes as a full week, what week 2 rises from (a new plan's check and a pace change
    from week 2): its runs plus, for each run day it's short of `run_days`, one more at its shortest run's minutes.
    Never a long run's: holds back when unsure."""
    return sum(run_minutes) + max(run_days - len(run_minutes), 0) * min(run_minutes, default=0)


def is_short_week_1(plan: dict, week_start: date) -> bool:
    """Whether the plan week from `week_start` is a mid-week start's short week 1: week 1's Monday (`start_date`)
    with her first day (`first_day`) later in it. A Monday start, or an older plan with no first day, never is."""
    start = date.fromisoformat(plan["start_date"])
    return week_start == start and date.fromisoformat(plan.get("first_day") or plan["start_date"]) > start


def week_level_of(levels: list[WholeMinutes], full_week_run_days: int | None = None) -> dict:
    """`week_level` from runs already in whole minutes (`whole_minutes`). With `full_week_run_days` (a mid-week
    start's short week 1) its totals count as a full week of that many run days (`full_week_minutes`); the longest
    run stays as planned."""
    longest = max(levels, key=lambda run: (run.total, -run.running), default=WholeMinutes(0, 0))
    totals, running = [run.total for run in levels], [run.running for run in levels]
    if full_week_run_days:
        week_total = full_week_minutes(totals, full_week_run_days)
        week_run = full_week_minutes(running, full_week_run_days)
    else:
        week_total, week_run = sum(totals), sum(running)
    return {"longest_run_min": longest.total, "week_total_min": week_total,
            "longest_run_run_min": longest.running, "week_total_run_min": week_run}


def replace_all_or_fail(workout_ids: list[str], adjustment_id: str, user_id: str, plan_id: str, kind: str,
                        reason: str, created_at: str, used_ai: bool = False,
                        source: str = "app_edit") -> list[tuple[str, tuple]]:
    """Two statements for `database.batch`: mark every one of `workout_ids` replaced, then save one adjustment from
    `source`: 'app_edit' (her own edit, or with `used_ai` a coach change she asked for in the app, e.g. a pace change)
    or 'nightly' (the nightly check's plain-code ease).

    All or nothing: if any of them is no longer planned (the nightly check saved it done or missed meanwhile),
    `changes()` (the rows the update just changed) falls short, the adjustment's `kind` becomes NULL, its NOT NULL
    constraint fails, and the whole batch rolls back. Insert the copies after these with `guarded_copy_insert`.
    """
    marks = ", ".join("?" * len(workout_ids))
    return [
        (f"UPDATE workouts SET status = 'replaced' WHERE id IN ({marks}) AND status = 'planned'", tuple(workout_ids)),
        guarded_adjustment_insert(adjustment_id, user_id, plan_id, source, kind, reason, used_ai, created_at,
                                  len(workout_ids)),
    ]


def guarded_copy_insert(row: dict, user_id: str, plan_id: str, adjustment_id: str, day: str,
                        why_today: str | None, now: str) -> tuple[str, tuple]:
    """`copied_workout_insert`, inserted only while the adjustment `adjustment_id` exists."""
    _, params = copied_workout_insert(row, user_id, plan_id, adjustment_id, day, why_today, now)
    return _GUARDED_INSERT_SQL, (*params, adjustment_id)


def save_app_change(database: Database, statements: list[tuple[str, tuple]], adjustment_id: str,
                    new_days: dict[str, str], old_statuses: tuple[str, ...] = ("replaced",),
                    more_adjustment_ids: tuple[str, ...] = ()) -> bool:
    """Run an app change's `replace_all_or_fail` batch: whether it saved. `new_days` maps each replaced workout id to
    the day (ISO) its copy under `adjustment_id` (or one of `more_adjustment_ids`, a batch saving several
    adjustments) lands on; each old row must read back in one of `old_statuses` (a missed or skipped run the nightly
    check moves keeps its status).

    False when a row changed under it (the batch rolled back) or the rows don't read back as saved. A TursoError with
    no clear answer (e.g. the reply was lost) counts as saved only if the adjustment is there; else it's raised.
    """
    marks = ", ".join("?" * len(new_days))
    adjustment_ids = (adjustment_id, *more_adjustment_ids)
    # Read back in the same trip: the old rows by id, the copies by their adjustment.
    read_back = (f"SELECT id IN ({marks}) AS is_old, status, scheduled_date FROM workouts"
                 f" WHERE id IN ({marks}) OR (adjustment_id IN ({', '.join('?' * len(adjustment_ids))})"
                 " AND status = 'planned')",
                 (*new_days, *new_days, *adjustment_ids))
    try:
        rows = database.batch([*statements, read_back])
    except (sqlite3.IntegrityError, TursoSqlError):
        return False
    except TursoError:
        if not database.execute("SELECT 1 FROM adjustments WHERE id = ?", (adjustment_id,)):
            raise
        rows = database.execute(*read_back)
    old = [row for row in rows if row["is_old"]]
    copies = [row["scheduled_date"] for row in rows if not row["is_old"]]
    return (len(old) == len(new_days) and all(row["status"] in old_statuses for row in old)
            and sorted(copies) == sorted(new_days.values()))


def with_steps(row: dict, steps: list[dict]) -> dict:
    """`row` with new watch steps and their planned seconds (its old planned seconds when the steps have no time)."""
    return {**row, "steps_json": json.dumps(steps),
            "planned_duration_seconds": round(step_minutes(steps) * 60) or row.get("planned_duration_seconds")}


def save_replaced_rows(database: Database, rows: list[dict], user_id: str, plan_id: str, kind: str, reason: str,
                       created_at: str, source: str = "app_edit",
                       guards: tuple[tuple[str, tuple], ...] = ()) -> bool:
    """Replace each planned run in `rows` by its changed row (same id, same day, its own `why_today`) under one new
    adjustment, all or nothing (`replace_all_or_fail`, `save_app_change`): whether it saved. `guards` run first in
    the batch (e.g. `nightly_not_adjusted_guard`)."""
    adjustment_id = str(uuid.uuid4())
    days = {row["id"]: row["scheduled_date"] for row in rows}
    statements = [
        *guards,
        *replace_all_or_fail(list(days), adjustment_id, user_id, plan_id, kind, reason, created_at, source=source),
        *[guarded_copy_insert(row, user_id, plan_id, adjustment_id, row["scheduled_date"], row["why_today"],
                              created_at) for row in rows],
    ]
    return save_app_change(database, statements, adjustment_id, days)


RESTART_RUN_FALLBACK_MIN = 20  # a restart run's cap on a plan with no planned minutes at all
WEEK_BASELINE_KEYS = ("longest_run_min", "week_total_min", "longest_run_run_min", "week_total_run_min")


def read_week_baseline(database: Database, user_id: str, plan: dict, measured_week_start: date,
                       before_day: date) -> dict:
    """A plan week's level, what restart weeks and a pace change start from: `read_week_level` for the 7 days from
    `measured_week_start`, and `runs_before`: her runs (the plan's and
    her own, {workout_id, date}) in the `RULE_REACH_DAYS` before `before_day`."""
    from backend.plan_validation import NON_RUN_SESSION_TYPES, RULE_REACH_DAYS  # here: it imports this module

    week_rows, before = database.read_many([  # one trip: both reads are independent
        _week_rows_statement(user_id, plan, measured_week_start),
        (_LIVE_HELD_SQL, (user_id, (before_day - timedelta(days=RULE_REACH_DAYS)).isoformat(),
                          (before_day - timedelta(days=1)).isoformat()))])
    level = _week_level_from_rows(database, user_id, plan, measured_week_start, week_rows)
    return {
        **level,
        "runs_before": [{"workout_id": row["id"], "date": row["scheduled_date"]} for row in before
                        if row["plan_id"] in (plan["id"], None)
                        and row["session_type"] not in NON_RUN_SESSION_TYPES],
    }


def read_week_level(database: Database, user_id: str, plan: dict, measured_week_start: date) -> dict:
    """`week_level` for the plan's 7 days from `measured_week_start` (a moved run once), its longest run and total at
    least 1 minute. A mid-week start's short week 1 (`is_short_week_1`) counts its totals as a full week of the plan's
    run days (`full_week_minutes`), as week 2 rose from it. With nothing planned that week, her shortest planned run
    in the plan (else `RESTART_RUN_FALLBACK_MIN`) stands in for the longest run and the total: when unsure, hold back."""
    sql, params = _week_rows_statement(user_id, plan, measured_week_start)
    return _week_level_from_rows(database, user_id, plan, measured_week_start, database.execute(sql, params))


def _week_rows_statement(user_id: str, plan: dict, measured_week_start: date) -> tuple[str, tuple]:
    """`read_plan_workouts(..., with_moved_copy=True)` for the 7 days from `measured_week_start`, as a statement."""
    return _LEVEL_ROWS_SQL, (user_id, plan["id"], measured_week_start.isoformat(),
                             (measured_week_start + timedelta(days=6)).isoformat())


def _week_level_from_rows(database: Database, user_id: str, plan: dict, measured_week_start: date,
                          week_rows: list[dict]) -> dict:
    """`read_week_level` from the week's rows already read (its fallback read still goes to the database)."""
    level = week_level_of([whole_minutes(row) for row in level_rows(week_rows)],
                          plan["days_per_week"] if is_short_week_1(plan, measured_week_start) else None)
    if not level["longest_run_min"]:  # nothing planned this week: one run, her shortest in the plan, is the week
        plan_runs = [run for run in map(whole_minutes, level_rows(read_plan_workouts(
            database, user_id, plan["id"], plan["start_date"], "9999-12-31", with_moved_copy=True))) if run.total > 0]
        level = (week_level_of([min(plan_runs)]) if plan_runs
                 else dict.fromkeys(WEEK_BASELINE_KEYS, RESTART_RUN_FALLBACK_MIN))
    return {**level, "longest_run_min": max(level["longest_run_min"], 1),
            "week_total_min": max(level["week_total_min"], 1)}
