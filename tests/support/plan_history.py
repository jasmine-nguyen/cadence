"""A plan with history in every table that belongs to a plan (`plan_with_history_rows`), and a reader of every row
that still belongs to a plan (`rows_of_plan`), for the tests of replacing and cleaning up old plans."""

from datetime import date, timedelta

from tests.support.core_rows import (
    CREATED_AT, adjustment_row, feedback_row, new_id, plan_row, plan_week_row, strength_push_row,
    strength_workout_row, workout_row,
)

# Her old plan's planned runs fall on every day of the week a new plan from Monday 23 Nov 2026 uses, so the new
# plan's save clashes with them unless the old plan is retired or removed first.
OLD_PLAN_PLANNED_DAYS = [f"2026-11-{day}" for day in range(23, 30)]


def plan_with_history_rows(user_id, plan_id, status="active", done=True, start_date="2026-11-16"):
    """A plan (from Monday 16 Nov 2026 unless `start_date` is given) with a row in every table that belongs to a
    plan: week names, an app move (adjustment) whose run is still planned, a run on its Tuesday (done and rated with
    `done`, else missed and rated), a skipped run on its Thursday, planned runs on every day of 23-29 Nov, a skipped
    strength day on its Friday sent to the GM2, a planned strength day, a dismissed check-in, a finished pace change linked to the adjustment
    and the finished build that made the plan. Returns the statements for `database.batch`."""
    adjustment_id, first_run, strength_day = new_id(), new_id(), new_id()
    start = date.fromisoformat(start_date)
    tuesday, thursday, friday = (str(start + timedelta(days=offset)) for offset in (1, 3, 4))
    stamp = CREATED_AT
    return [
        plan_row(plan_id, user_id, status=status, start_date=start_date,
                 **({"paused_on": "2026-11-18"} if status == "paused" else {})),
        plan_week_row(plan_id, 1, title="Week 1 build"),
        plan_week_row(plan_id, 2, title="Week 2 build"),
        adjustment_row(adjustment_id, user_id, plan_id),
        workout_row(user_id, plan_id, day=tuesday, status="done" if done else "missed", workout_id=first_run,
                    **({"coros_activity_id": f"activity-{plan_id}"} if done else {})),
        feedback_row(user_id, first_run, "hard", note="Felt heavy."),
        workout_row(user_id, plan_id, day=thursday, status="skipped"),
        *[workout_row(user_id, plan_id, day=day, adjustment_id=adjustment_id if day == "2026-11-25" else None)
          for day in OLD_PLAN_PLANNED_DAYS],
        strength_workout_row(user_id, plan_id, day=friday, status="skipped", strength_id=strength_day),
        strength_push_row(user_id, strength_day, friday),
        strength_workout_row(user_id, plan_id, day="2026-11-24"),
        ("INSERT INTO check_ins (id, user_id, plan_id, status, missed_through, missed_count, created_at, updated_at)"
         " VALUES (?, ?, ?, 'dismissed', '2026-11-18', 2, ?, ?)", (new_id(), user_id, plan_id, stamp, stamp)),
        ("INSERT INTO pace_changes (id, user_id, plan_id, status, progression, adjustment_id, created_at,"
         " updated_at) VALUES (?, ?, ?, 'done', 'habit', ?, ?, ?)",
         (new_id(), user_id, plan_id, adjustment_id, stamp, stamp)),
        ("INSERT INTO plan_generation_runs (id, user_id, status, step, goal_json, plan_id, created_at, updated_at)"
         " VALUES (?, ?, 'done', 'syncing', '{}', ?, ?, ?)", (new_id(), user_id, plan_id, stamp, stamp)),
    ]


def rows_of_plan(database, plan_id) -> dict:
    """Every row still belonging to the plan, by table: the plan itself, each table with a `plan_id` column (found in
    the schema, so a table added later is checked too), and the rows linked through its workouts (feedback), strength
    days (strength_pushes) or adjustments (any row with an `adjustment_id`). Tables with no row are left out."""
    found = {}
    plan = database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,))
    if plan:
        found["plans"] = [row["status"] for row in plan]
    tables = [row["name"] for row in database.execute(
        "SELECT m.name AS name FROM sqlite_master m JOIN pragma_table_info(m.name) c"
        " WHERE m.type = 'table' AND c.name = 'plan_id' ORDER BY m.name")]
    for table in tables:
        rows = database.execute(f"SELECT * FROM {table} WHERE plan_id = ?", (plan_id,))
        if rows:
            found[table] = sorted(row.get("status") or "-" for row in rows)
    linked = {
        "feedback": "SELECT f.id FROM feedback f JOIN workouts w ON w.id = f.workout_id WHERE w.plan_id = ?",
        "strength_pushes": "SELECT p.id FROM strength_pushes p JOIN strength_workouts s"
                           " ON s.id = p.strength_workout_id WHERE s.plan_id = ?",
        "rows linked to its adjustments": "SELECT w.id FROM workouts w JOIN adjustments a ON a.id = w.adjustment_id"
                                          " WHERE a.plan_id = ? UNION ALL SELECT p.id FROM pace_changes p"
                                          " JOIN adjustments a ON a.id = p.adjustment_id WHERE a.plan_id = ?",
    }
    for name, sql in linked.items():
        rows = database.execute(sql, (plan_id,) * sql.count("?"))
        if rows:
            found[name] = len(rows)
    return found
