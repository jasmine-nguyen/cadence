"""Her saved strength days (`workouts` rows of type `strength`, `STRENGTH_SQL`) on the Plan and Today replies, skipping one from the app, and the
items the week's rules count them as, so a run never lands next to a leg day.

Imports only the database, the plan readers and `plan_validation`'s strength rules (plain code), so the app server's
cold start stays free of COROS and Claude.
"""

import json
import uuid
from datetime import date, timedelta

from backend.db import Database
from backend.plan_validation import (
    EASED_SETS_PER_EXERCISE, LEG_DAY_NEIGHBOUR_RUN_TYPES, TIRING_RUN_TYPES, strength_focus, strength_kind,
    strength_rule_item,
)
from backend.planned_workouts import (
    COPY_COLUMNS, DONE_STATUS, PLANNED_STATUS, RUNS_TABLE, SKIPPED_STATUS, can_skip, fail_batch_if_exists, plan_week,
    replace_workout_update, reply_status,
)

# Strength days are `workouts` rows of type 'strength': `session_type` is the focus (legs or upper_core; a full-body day
# is a leg day whose title says full body, `strength_kind_sql`),
# `steps_json` the GM2 workout (speediance-cli's plan format, NULL until the coach has written it),
# `planned_duration_seconds` the session length and `strength_goal` the plan's strength goal it was written for (NULL
# counts as the plan's goal).
def strength_sql(alias: str = "") -> str:
    """The WHERE condition that picks strength days out of `workouts`; `alias`: the workouts alias, if any."""
    return f"{alias}.type = 'strength'" if alias else "type = 'strength'"


STRENGTH_SQL = strength_sql()
# Days placed in plain code, by kind (`plan_validation.strength_kind`).
STRENGTH_TITLES = {"legs": "Leg strength", "full_body": "Full body strength",
                   "upper_core": "Upper body & core strength"}
LEG_DAY_SWAPPED_WHY_TODAY = "Changed to upper body & core tonight."  # neutral: never the reason (health data)

_STRENGTH_SQL = (
    f"SELECT id, scheduled_date, status, skip_reason, {', '.join(COPY_COLUMNS)} FROM workouts"
    f" WHERE {STRENGTH_SQL} AND user_id = ? AND plan_id = ? AND scheduled_date BETWEEN ? AND ? AND status IN ({{statuses}})"
    " ORDER BY scheduled_date, created_at, id"
)
_LIVE = (PLANNED_STATUS, DONE_STATUS)


def strength_days_statement(user_id: str, plan_id: str, first_day: str, last_day: str,
                            statuses: tuple[str, ...] = _LIVE) -> tuple[str, tuple]:
    """`read_strength_days` as a statement, to read with others in one trip (`database.read_many`)."""
    return (_STRENGTH_SQL.format(statuses=", ".join("?" * len(statuses))),
            (user_id, plan_id, first_day, last_day, *statuses))


def read_strength_days(database: Database, user_id: str, plan_id: str, first_day: str, last_day: str,
                       statuses: tuple[str, ...] = _LIVE) -> list[dict]:
    """The plan's strength days from first_day to last_day (ISO dates) in `statuses`, by date."""
    return database.execute(*strength_days_statement(user_id, plan_id, first_day, last_day, statuses))


def read_skipped_strength_day(database: Database, user_id: str, plan_id: str, day: str) -> dict | None:
    """The plan's strength day skipped on `day` (ISO), with its `skip_reason`, or None."""
    rows = read_strength_days(database, user_id, plan_id, day, day, statuses=(SKIPPED_STATUS,))
    return rows[0] if rows else None


def plan_session_seconds_sql(plan_sql: str) -> str:
    """The plan's strength session length (`plans.strength_session_minutes`) in seconds, as a subquery."""
    return f"(SELECT strength_session_minutes * 60 FROM plans WHERE id = {plan_sql})"


def plan_goal_sql(plan_sql: str) -> str:
    """The plan's strength goal (`plans.strength_goal`), as a subquery."""
    return f"(SELECT strength_goal FROM plans WHERE id = {plan_sql})"


LEGS_SQL, UPPER_CORE_SQL = "'legs'", "'upper_core'"  # the foci as SQL literals


def strength_kind_sql(alias: str) -> str:
    """`plan_validation.strength_kind` of the strength day `alias`, in SQL: which of the plan's workouts it takes."""
    return (f"CASE WHEN {alias}.session_type = {LEGS_SQL} AND {alias}.title LIKE '%full_body%' THEN 'full_body'"
            f" ELSE {alias}.session_type END")


def _written_for_plan_sql(alias: str) -> str:
    """The condition that the strength day `alias` holds a workout written for its plan's session length and goal
    (a NULL goal counts as the plan's)."""
    return (f"{alias}.planned_duration_seconds = {plan_session_seconds_sql(f'{alias}.plan_id')}"
            f" AND ({alias}.strength_goal IS NULL OR {alias}.strength_goal = {plan_goal_sql(f'{alias}.plan_id')})")


def light_legs_sql(steps_sql: str) -> str:
    """`plan_validation.is_light_leg_workout` as a condition on a stored workout (`steps_sql`, never NULL here); an
    unreadable one isn't light."""
    sets_sql = f"COALESCE(json_array_length(exercise.value, '$.sets'), {EASED_SETS_PER_EXERCISE + 1})"  # none: not light
    return (f"CASE WHEN NOT json_valid({steps_sql}) THEN 0"
            f" WHEN json_type({steps_sql}, '$.exercises') IS NOT 'array' THEN 0"
            f" ELSE (SELECT COALESCE(MAX({sets_sql}), 0) <= {EASED_SETS_PER_EXERCISE}"
            f" FROM json_each({steps_sql}, '$.exercises') exercise) END")


def newest_kind_workout_sql(plan_sql: str, kind_sql: str) -> str:
    """The GM2 workout (`steps_json`) of the plan's newest live strength day of a kind (`strength_kind_sql`) with
    exercises written for the plan's session length and goal (NULL with none): a replaced day's workout, or one for
    another length or goal, is never reused, nor a full-size leg workout (`light_legs_sql`), as an easy run may sit
    beside any leg day."""
    return ("(SELECT newest.steps_json FROM workouts newest"
            f" WHERE {strength_sql('newest')} AND newest.plan_id = {plan_sql} AND {strength_kind_sql('newest')} = {kind_sql}"
            " AND newest.steps_json IS NOT NULL AND newest.status != 'replaced'"
            f" AND {_written_for_plan_sql('newest')}"
            f" AND (newest.session_type != {LEGS_SQL} OR {light_legs_sql('newest.steps_json')})"
            " ORDER BY newest.created_at DESC, newest.scheduled_date DESC LIMIT 1)")


def copy_plan_workout_set_sql(copy_sql: str) -> str:
    """An UPDATE's SET clause giving a strength day the workout `copy_sql`, tagged with its plan's length and goal,
    and clearing why its old weights were set."""
    return (f"planned_duration_seconds = {plan_session_seconds_sql('workouts.plan_id')},"
            f" strength_goal = {plan_goal_sql('workouts.plan_id')}, steps_json = {copy_sql},"
            " strength_progress_json = NULL")


def change_kind_statement(strength_id: str, kind: str, why_today: str | None = None) -> tuple[str, tuple]:
    """An UPDATE turning a planned, unsent strength day into `kind` on the same date, with a copy of the plan's newest
    live workout of that kind at its length and goal. With none, its exercises are cleared, so the old focus's never
    go out under the new name, and the fill writes them. `why_today` None keeps the day's own line."""
    copy_sql = newest_kind_workout_sql("workouts.plan_id", f"'{kind}'")
    return (f"UPDATE workouts SET session_type = ?, title = ?, why_today = COALESCE(?, why_today),"
            f" {copy_plan_workout_set_sql(copy_sql)} WHERE id = ? AND status = 'planned' AND {unsent_sql('workouts')}",
            (strength_focus(STRENGTH_TITLES[kind]), STRENGTH_TITLES[kind], why_today, strength_id))


def upper_core_copy_sql(plan_sql: str) -> str:
    """Whether the plan has an upper-body-and-core workout to copy (`newest_kind_workout_sql`), as a condition."""
    return f"{newest_kind_workout_sql(plan_sql, UPPER_CORE_SQL)} IS NOT NULL"


def leg_day_off_statement(strength_id: str, has_upper_copy: bool, why_today: str | None = None) -> tuple[str, tuple]:
    """An UPDATE taking a planned, unsent leg day off its legs: upper body and core with a copy of the plan's workout
    (`change_kind_statement`), or, with none to copy (`upper_core_copy_sql`), off (`replaced`), so no day goes out
    without exercises and no coach call is paid. A rerun matches nothing (no longer a planned leg day)."""
    if has_upper_copy:
        sql, args = change_kind_statement(strength_id, "upper_core", why_today)
    else:
        sql, args = replace_workout_update(strength_id)
        sql += f" AND {unsent_sql('workouts')}"
    return f"{sql} AND session_type = {LEGS_SQL}", args


def strength_day_insert(user_id: str, plan_id: str, day: str, title: str, why_today: str,
                        created_at: str, status_sql: str = "'planned'", status_args: tuple = ()) -> tuple[str, tuple]:
    """One new strength day's INSERT, its focus and kind from `title`, with a copy of the plan's newest live workout of
    its kind at the plan's session length and goal (none yet: no exercises, as on a new plan's days), tagged with the
    plan's goal. `status_sql` (with
    `status_args`) may be a guard expression that is NULL, failing its batch, when the day can't be saved."""
    return (
        "INSERT INTO workouts (id, user_id, plan_id, type, scheduled_date, session_type, title, why_today, status,"
        " created_at, planned_duration_seconds, strength_goal, steps_json) VALUES (?, ?, ?, 'strength', ?, ?, ?, ?,"
        f" {status_sql}, ?, {plan_session_seconds_sql('?')}, {plan_goal_sql('?')}, {newest_kind_workout_sql('?', '?')})",
        (str(uuid.uuid4()), user_id, plan_id, day, strength_focus(title), title, why_today, *status_args, created_at,
         plan_id, plan_id, plan_id, strength_kind(title)),
    )


def light_leg_run_clash(user_id: str, day: date) -> tuple[str, tuple]:
    """A SELECT finding a run a light leg day on `day` can't have (`plan_validation._leg_day_problems`): one on its day,
    one the day after that isn't easy (an unknown kind included), or one the day before that isn't, unless it's a hard
    or long one and no run follows the leg day."""
    def kinds(names: tuple[str, ...]) -> str:
        return ", ".join(f"'{name}'" for name in names)

    before, after = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
    live = f"FROM {RUNS_TABLE} {{0}} WHERE {{0}}.user_id = ? AND {{0}}.status IN ('planned', 'completed')"
    return (f"SELECT 1 {live.format('beside')} AND (beside.scheduled_date = ?"
            f" OR (beside.scheduled_date IN (?, ?)"
            f" AND COALESCE(beside.session_type, '') NOT IN ({kinds(LEG_DAY_NEIGHBOUR_RUN_TYPES)})"
            f" AND NOT (beside.scheduled_date = ? AND COALESCE(beside.session_type, '') IN ({kinds(TIRING_RUN_TYPES)})"
            f" AND NOT EXISTS (SELECT 1 {live.format('following')} AND following.scheduled_date = ?))))",
            (user_id, day.isoformat(), before, after, before, user_id, after))


def strength_clash_where(user_id: str, plan_id: str, run_days: list[str], seen: list[dict]) -> tuple[str, tuple]:
    """A WHERE condition over `workouts` matching the plan's live strength days a run on `run_days` (ISO)
    would break the week's rules with: on a run's day, or a leg day next to one. Strength days in `seen` (the week
    rules' items the coach read) are left out: its reply was already checked against them, and only new problems
    are refused."""
    # Strict on purpose: any run next to a leg day the coach didn't see fails the save, even an easy one.
    near = sorted({(date.fromisoformat(day) + timedelta(days=offset)).isoformat()
                   for day in run_days for offset in (-1, 0, 1)})
    seen_keys = sorted({f"{item['date']}|{strength_focus(item['title'])}" for item in seen})
    seen_sql = f" AND scheduled_date || '|' || session_type NOT IN ({', '.join('?' * len(seen_keys))})" if seen_keys else ""
    return (f"{STRENGTH_SQL} AND user_id = ? AND plan_id = ? AND status IN ('planned', 'completed')"
            f" AND (scheduled_date IN ({', '.join('?' * len(run_days))})"
            f" OR (session_type = 'legs' AND scheduled_date IN ({', '.join('?' * len(near))}))){seen_sql}",
            (user_id, plan_id, *run_days, *near, *seen_keys))


def unsent_sql(alias: str) -> str:
    """The condition that nothing was sent to the GM2 yet for the strength day `alias`'s date (its push hashes the
    workout, so a sent day is never rewritten)."""
    return ("NOT EXISTS (SELECT 1 FROM strength_push_history sent"
            f" WHERE sent.user_id = {alias}.user_id AND sent.scheduled_date = {alias}.scheduled_date)")


def needs_workout_where(plan_id: str, rewrite_from: str) -> tuple[str, tuple]:
    """A WHERE condition over `workouts` matching the plan's planned strength days that need a GM2 workout: no
    exercises yet, or, from `rewrite_from` (ISO), exercises written for another session length or goal than the plan's,
    on a date nothing was sent to the GM2 for yet. Until a workout is stored a day keeps its old one. Done, past and
    sent days are never rewritten."""
    return (f"{STRENGTH_SQL} AND plan_id = ? AND status = 'planned' AND (steps_json IS NULL"
            f" OR (NOT ({_written_for_plan_sql('workouts')}) AND scheduled_date >= ? AND {unsent_sql('workouts')}))",
            (plan_id, rewrite_from))


def copy_workouts_statement(plan_id: str, rewrite_from: str) -> tuple[str, tuple]:
    """An UPDATE giving each day `needs_workout_where` matches a copy of the plan's newest live workout of its kind at
    the plan's session length and goal, when there is one (no paid call), clearing why the old weights were set; a day
    with no copy keeps what it has (the fill writes a leg day light when the plan has only a full-size one)."""
    needs_sql, needs_args = needs_workout_where(plan_id, rewrite_from)
    copy_sql = newest_kind_workout_sql("workouts.plan_id", strength_kind_sql("workouts"))
    return (f"UPDATE workouts SET {copy_plan_workout_set_sql(copy_sql)} WHERE {needs_sql} AND {copy_sql} IS NOT NULL",
            needs_args)


def store_workout_statement(plan_id: str, rewrite_from: str, kind: str, steps_json: str, session_minutes: int,
                            strength_goal: str) -> tuple[str, tuple]:
    """An UPDATE storing the coach's workout on each day of the kind `needs_workout_where` matches, only while the
    plan still has the session length and goal it was written for. It clears why the old weights were set."""
    needs_sql, needs_args = needs_workout_where(plan_id, rewrite_from)
    seconds = session_minutes * 60
    return ("UPDATE workouts SET steps_json = ?, planned_duration_seconds = ?, strength_goal = ?,"
            " strength_progress_json = NULL"
            f" WHERE {needs_sql} AND {strength_kind_sql('workouts')} = ? AND {plan_session_seconds_sql('workouts.plan_id')} = ?"
            f" AND {plan_goal_sql('workouts.plan_id')} = ?",
            (steps_json, seconds, strength_goal, *needs_args, kind, seconds, strength_goal))


def strength_clash_guard(user_id: str, plan_id: str, run_days: list[str],
                         seen_strength_days: list[dict]) -> tuple[str, tuple] | None:
    """A coach save's statement that fails its `database.batch` when a strength day the coach didn't see
    (`seen_strength_days`, the week rules' items it read) is on one of `run_days`, or a leg day is next to one
    (`strength_clash_where`, through `fail_batch_if_exists`). None when there are no run days."""
    if not run_days:
        return None
    where, params = strength_clash_where(user_id, plan_id, run_days, seen_strength_days)
    return fail_batch_if_exists(user_id, plan_id, f"SELECT 1 FROM workouts WHERE {where}", params)


def strength_rule_items(database: Database, user_id: str, plan_id: str, start: date, first_day: str,
                        last_day: str) -> list[dict]:
    """The plan's planned and done strength days from first_day to last_day as the week rules' items
    (`plan_validation.strength_rule_item`, plus each one's plan `week`)."""
    return [{**strength_rule_item(row["scheduled_date"], row["title"], row["steps_json"]),
             "week": plan_week(start, date.fromisoformat(row["scheduled_date"]))}
            for row in read_strength_days(database, user_id, plan_id, first_day, last_day)]


def strength_reply(row: dict, status: str) -> dict:
    """One strength day for the app: its title, `status` (the Plan's day status) and the coach's exercises
    (speediance-cli's `{id, title, sets}`; empty until the coach has written them)."""
    plan = json.loads(row["steps_json"]) if row["steps_json"] else {}
    return {"id": row["id"], "title": row["title"], "status": status, "exercises": plan.get("exercises", [])}


MARK_DONE_DAYS = 7  # she can mark a strength day done from today back this many days


def can_mark_strength_done(row: dict, plan_status: str, today: date) -> bool:
    """Only a planned strength day, today or up to `MARK_DONE_DAYS` back, of an active plan can be marked done."""
    first_day = (today - timedelta(days=MARK_DONE_DAYS)).isoformat()
    return (row["status"] == PLANNED_STATUS and first_day <= row["scheduled_date"] <= today.isoformat()
            and plan_status == "active")


def read_her_strength_day(database: Database, user_id: str, strength_id: str) -> dict | None:
    """Her live (not replaced) strength day with its plan's id, status, weeks and pause day, or None."""
    rows = database.execute(
        "SELECT s.id, s.plan_id, s.scheduled_date, s.title, s.why_today, s.steps_json, s.planned_duration_seconds,"
        " s.status, s.strength_progress_json, p.status AS plan_status, p.start_date, p.weeks_total, p.paused_on"
        " FROM workouts s JOIN plans p ON p.id = s.plan_id"
        f" WHERE s.id = ? AND s.user_id = ? AND {strength_sql('s')} AND s.status != 'replaced'",
        (strength_id, user_id))
    return rows[0] if rows else None


def skip_strength_day(database: Database, user_id: str, strength_id: str, today: date,
                      reason: str) -> tuple[int, dict] | None:
    """Skip her strength day like a run, saving `reason` (checked by the caller; the nightly check makes up a
    too-busy one): (status code, the refreshed day), or None when `strength_id` isn't one of her strength days. A
    retry is a safe 200."""
    row = read_her_strength_day(database, user_id, strength_id)
    if row is None:
        return None
    if row["status"] != SKIPPED_STATUS:
        if not can_skip(row, today):
            return 409, {"error": "can't skip this strength day"}
        if not database.execute(  # changed meanwhile (e.g. done in another tap): refused; a double tap is fine
                "UPDATE workouts SET status = 'skipped', skip_reason = ? WHERE id = ? AND status IN ('planned', 'skipped')"
                " RETURNING id", (reason, strength_id)):
            return 409, {"error": "can't skip this strength day"}
    return 200, strength_reply(dict(row, status=SKIPPED_STATUS), reply_status(SKIPPED_STATUS))


def mark_strength_done(database: Database, user_id: str, strength_id: str, today: date) -> tuple[int, dict] | None:
    """Mark her planned strength day done (today or up to `MARK_DONE_DAYS` back, active plan): (status code, the
    refreshed day), or None when `strength_id` isn't one of her strength days. A retry is a safe 200."""
    row = read_her_strength_day(database, user_id, strength_id)
    if row is None:
        return None
    if row["status"] != DONE_STATUS:
        if not can_mark_strength_done(row, row["plan_status"], today):
            return 409, {"error": "can't mark this strength day done"}
        if not database.execute(  # changed meanwhile (e.g. done in another tap): refused; a double tap is fine
                "UPDATE workouts SET status = 'completed' WHERE id = ? AND status IN ('planned', 'completed')"
                " RETURNING id", (strength_id,)):
            return 409, {"error": "can't mark this strength day done"}
    return 200, strength_reply(dict(row, status=DONE_STATUS), reply_status(DONE_STATUS))
