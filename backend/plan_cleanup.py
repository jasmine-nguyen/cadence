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

from backend.db import Database, backend_name, connect
from backend.planned_workouts import first_day_sql
from backend.secrets import get_secrets

# Whether the plan (both `?` are its id) has a done session. Read inside each statement, so the keep-or-remove choice
# is made in the batch's own transaction.
HAS_DONE_SESSION_SQL = ("(EXISTS (SELECT 1 FROM workouts WHERE plan_id = ? AND status = 'done')"
                        " OR EXISTS (SELECT 1 FROM strength_workouts WHERE plan_id = ? AND status = 'done'))")

# Every row that belongs to a plan (each `{p}` is its id), in an order the foreign keys allow: rows that point at a
# plan's workouts, strength days or adjustments go before them, the plan last.
_REMOVE_SQL = [
    "DELETE FROM feedback WHERE workout_id IN (SELECT id FROM workouts WHERE plan_id = {p})",
    # The send itself stays recorded in strength_push_history, which plan deletion never touches.
    "DELETE FROM strength_pushes WHERE strength_workout_id IN (SELECT id FROM strength_workouts WHERE plan_id = {p})",
    "DELETE FROM strength_workouts WHERE plan_id = {p}",
    "DELETE FROM pace_changes WHERE plan_id = {p}",
    # Defensive: a row outside the plan never points at its adjustments today, but one would block their delete.
    "UPDATE workouts SET adjustment_id = NULL WHERE adjustment_id IN (SELECT id FROM adjustments WHERE plan_id = {p})"
    " AND (plan_id IS NULL OR plan_id != {p})",
    "UPDATE pace_changes SET adjustment_id = NULL"
    " WHERE adjustment_id IN (SELECT id FROM adjustments WHERE plan_id = {p})",
    "DELETE FROM workouts WHERE plan_id = {p}",
    "DELETE FROM check_ins WHERE plan_id = {p}",
    "DELETE FROM adjustments WHERE plan_id = {p}",
    "DELETE FROM plan_weeks WHERE plan_id = {p}",
    "DELETE FROM plan_generation_runs WHERE plan_id = {p}",
    "DELETE FROM plans WHERE id = {p}",
]

_RETIRE_SQL = [
    "UPDATE workouts SET status = 'replaced' WHERE plan_id = {p} AND status = 'planned'",
    "UPDATE strength_workouts SET status = 'replaced' WHERE plan_id = {p} AND status = 'planned'",
    "UPDATE plans SET status = 'replaced' WHERE id = {p}",
]

# Each `?` is the new plan's first day.
_RETIRE_SKIPPED_SQL = [
    "UPDATE workouts SET status = 'replaced' WHERE plan_id = {p} AND status = 'skipped' AND scheduled_date >= ?",
    "UPDATE strength_workouts SET status = 'replaced' WHERE plan_id = {p} AND status = 'skipped'"
    " AND scheduled_date >= ?",
]


def _with_done_check(sql: str, plan_id: str, keep: bool, extra: tuple = ()) -> tuple[str, tuple]:
    """`sql` run only when the plan has a done session (`keep`) or has none. `extra`: the params of its own `?`, all
    after its `{p}`s."""
    return (f"{sql.format(p='?')} AND {'' if keep else 'NOT '}{HAS_DONE_SESSION_SQL}",
            (plan_id,) * sql.count("{p}") + tuple(extra) + (plan_id, plan_id))


def remove_plan_statements(plan_id: str) -> list[tuple[str, tuple]]:
    """Statements for `database.batch` that remove the plan and every row belonging to it, only if it has no done
    session (else they change nothing)."""
    return [_with_done_check(sql, plan_id, keep=False) for sql in _REMOVE_SQL]


def retire_or_remove_statements(plan_id: str, skipped_from: str | None = None) -> list[tuple[str, tuple]]:
    """Statements for `database.batch` that retire the plan (status `replaced`, its planned runs and strength days
    `replaced`, and with `skipped_from` (ISO, the new plan's first day) its skipped ones from that day on) when it has
    a done session, else remove it (`remove_plan_statements`)."""
    skipped = [_with_done_check(sql, plan_id, keep=True, extra=(skipped_from,))
               for sql in _RETIRE_SKIPPED_SQL] if skipped_from else []
    return ([_with_done_check(sql, plan_id, keep=True) for sql in _RETIRE_SQL] + skipped
            + remove_plan_statements(plan_id))


def read_unused_old_plans(database: Database, user_id: str) -> list[dict]:
    """Her `replaced` and `finished` plans with no done session, oldest first: id, status, start and first day, and
    their run and strength day counts."""
    return database.execute(
        f"SELECT p.id, p.status, p.start_date, {first_day_sql('p')},"
        " (SELECT COUNT(*) FROM workouts w WHERE w.plan_id = p.id) AS runs,"
        " (SELECT COUNT(*) FROM strength_workouts s WHERE s.plan_id = p.id) AS strength_days"
        " FROM plans p WHERE p.user_id = ? AND p.status IN ('replaced', 'finished')"
        f" AND NOT {HAS_DONE_SESSION_SQL.replace('?', 'p.id')} ORDER BY p.start_date, p.id",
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
