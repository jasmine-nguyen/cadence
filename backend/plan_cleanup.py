"""Old plans: retiring or removing the plan a new one replaces, and removing old plans she never trained on.

A plan with a done session (a done run with its `plan_id`, or a done strength day) is kept, retired: status `replaced`,
its planned runs and strength days `replaced`, and its skipped ones too from the new plan's first day (so they never
hold days the new plan uses), every other row as it was. One with none is removed with every row that belongs to it
(its GM2 sends stay in `strength_push_history`, which no plan deletion touches). Her added runs (`plan_id` NULL) and
other plans' rows are never touched.

    python -m backend.plan_cleanup --user-id <id> [--apply]

lists her `replaced` and `finished` plans with no done session (dates and counts only) and, with `--apply`, removes
them. A dry run by default; safe to rerun. Prints no health data.
"""

import argparse
import re

from backend.db import Database, backend_name, connect
from backend.planned_workouts import RUNS_TABLE, first_day_sql
from backend.secrets import get_secrets
from backend.strength_days import strength_sql

# Whether the plan (each `{p}` is its id) has a done session. Read inside each statement, so the keep-or-remove
# choice is made in the batch's own transaction.
HAS_DONE_SESSION_SQL = "EXISTS (SELECT 1 FROM workouts WHERE plan_id = {p} AND status = 'completed')"

# Every row that belongs to a plan (each `{p}` is its id), in an order the foreign keys allow: rows that point at a
# plan's sessions or adjustments go before them, the plan last. The safety copy of the old session tables
# (`legacy_workouts`, `legacy_strength_workouts`, migration 0038) still points at plans and adjustments: its rows of
# the plan go too, so they never block the removal and no removed plan's data stays in the copy.
_REMOVE_SQL = [
    "DELETE FROM feedback WHERE workout_id IN (SELECT id FROM workouts WHERE plan_id = {p})",
    "DELETE FROM strength_sets WHERE workout_id IN (SELECT id FROM workouts WHERE plan_id = {p})",
    # The send itself stays recorded in strength_push_history, which plan deletion never touches.
    "DELETE FROM strength_pushes WHERE workout_id IN (SELECT id FROM workouts WHERE plan_id = {p})",
    "DELETE FROM pace_changes WHERE plan_id = {p}",
    # Defensive: a row outside the plan never points at its adjustments today, but one would block their delete.
    *[f"UPDATE {table} SET adjustment_id = NULL"
      " WHERE adjustment_id IN (SELECT id FROM adjustments WHERE plan_id = {p}) AND (plan_id IS NULL OR plan_id != {p})"
      for table in ("workouts", "legacy_workouts")],
    "DELETE FROM workouts WHERE plan_id = {p}",
    "DELETE FROM legacy_strength_workouts WHERE plan_id = {p}",
    "DELETE FROM legacy_workouts WHERE plan_id = {p}",
    "DELETE FROM check_ins WHERE plan_id = {p}",
    "DELETE FROM adjustments WHERE plan_id = {p}",
    "DELETE FROM plan_weeks WHERE plan_id = {p}",
    "DELETE FROM plan_generation_runs WHERE plan_id = {p}",
    "DELETE FROM plans WHERE id = {p}",
]

# Each `{d}` is the new plan's first day: skipped days from then on are let go with the planned ones.
_RETIRE_SQL = [
    "UPDATE workouts SET status = 'replaced' WHERE plan_id = {p}"
    " AND (status = 'planned' OR (status = 'skipped' AND scheduled_date >= {d}))",
    "UPDATE plans SET status = 'replaced' WHERE id = {p}",
]


def _with_done_check(sql: str, plan_id: str, keep: bool, day: str | None = None) -> tuple[str, tuple]:
    """`sql` run only when the plan has a done session (`keep`) or has none. Each `{p}` is the plan's id, each `{d}`
    `day`."""
    guarded = f"{sql} AND {'' if keep else 'NOT '}{HAS_DONE_SESSION_SQL}"
    values = {"p": plan_id, "d": day}
    return guarded.format(p="?", d="?"), tuple(values[name] for name in re.findall(r"\{([pd])\}", guarded))


def remove_plan_statements(plan_id: str) -> list[tuple[str, tuple]]:
    """Statements for `database.batch` that remove the plan and every row belonging to it, only if it has no done
    session (else they change nothing)."""
    return [_with_done_check(sql, plan_id, keep=False) for sql in _REMOVE_SQL]


def retire_or_remove_statements(plan_id: str, skipped_from: str) -> list[tuple[str, tuple]]:
    """Statements for `database.batch` that retire the plan (status `replaced`, its planned runs and strength days
    `replaced`, and its skipped ones from `skipped_from`, ISO, the new plan's first day) when it has a done session,
    else remove it (`remove_plan_statements`)."""
    return ([_with_done_check(sql, plan_id, keep=True, day=skipped_from) for sql in _RETIRE_SQL]
            + remove_plan_statements(plan_id))


def read_unused_old_plans(database: Database, user_id: str) -> list[dict]:
    """Her `replaced` and `finished` plans with no done session, oldest first: id, status, start and first day, and
    their run and strength day counts."""
    return database.execute(
        f"SELECT p.id, p.status, p.start_date, {first_day_sql('p')},"
        f" (SELECT COUNT(*) FROM {RUNS_TABLE} w WHERE w.plan_id = p.id) AS runs,"
        f" (SELECT COUNT(*) FROM workouts s WHERE s.plan_id = p.id AND {strength_sql('s')}) AS strength_days"
        " FROM plans p WHERE p.user_id = ? AND p.status IN ('replaced', 'finished')"
        f" AND NOT {HAS_DONE_SESSION_SQL.format(p='p.id')} ORDER BY p.start_date, p.id",
        (user_id,))


def main(argv: list[str] | None = None) -> int:
    from backend.cli_errors import cli_failures, resolve_user_id  # here, as the other commands: it loads COROS

    parser = argparse.ArgumentParser(prog="python -m backend.plan_cleanup",
                                     description="Remove her old plans with no done session (a dry run by default).")
    parser.add_argument("--user-id", help="whose plans (default: the only user)")
    parser.add_argument("--apply", action="store_true", help="remove them (default: only list them)")
    args = parser.parse_args(argv)
    with cli_failures():
        database = connect(get_secrets())
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        plans = read_unused_old_plans(database, user_id)
        for plan in plans:
            print(f"{plan['id'][:8]} {plan['status']}: from {plan['first_day']} (week 1 {plan['start_date']}),"
                  f" {plan['runs']} runs, {plan['strength_days']} strength days")
        if not args.apply:
            print(f"{len(plans)} old plans with nothing done; nothing removed (pass --apply to remove them)")
            return 0
        for plan in plans:  # one batch each: a failure keeps the plans not yet reached
            database.batch(remove_plan_statements(plan["id"]))
        print(f"{len(plans)} old plans removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
