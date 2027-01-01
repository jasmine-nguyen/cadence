"""Old plans' cleanup (`backend/plan_cleanup.py`): the command `main(argv)` lists her replaced and finished plans with
no done session and, with `--apply`, removes each with every row that belongs to it. Only the database is faked
(`backend_db`, through `connect`)."""

import re

import pytest

from backend import plan_cleanup
from tests.support.commands import command_exit_code
from tests.support.core_rows import (
    adjustment_row, new_id, new_user, plan_row, strength_set_row, strength_workout_row, user_row, workout_row,
)
from tests.support.plan_history import day_statuses, plan_with_history_rows, rows_of_plan


def _retired_plan(database, user_id, status, start_date, done):
    """Save an old plan with history, its planned runs and strength days `replaced` as a retired plan's are."""
    plan_id = new_id()
    database.batch(plan_with_history_rows(user_id, plan_id, status=status, done=done, start_date=start_date))
    database.execute("UPDATE workouts SET status = 'replaced' WHERE plan_id = ? AND status = 'planned'", (plan_id,))
    return plan_id


# A dry run (the default) lists only her old plans with nothing done, by dates and counts, and changes nothing.
# `--apply` removes exactly those, every row that belongs to them included, and a rerun finds nothing more. Her
# current plan, an old plan with a done run and another person's plans are never touched; no health data is printed.
def test_cleanup_lists_her_old_plans_with_nothing_done_and_removes_only_those_with_apply(
        backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    monkeypatch.setattr(plan_cleanup, "connect", lambda secrets: database)
    monkeypatch.setattr(plan_cleanup, "get_secrets", lambda *args, **kwargs: {})
    user_id = new_user(database)
    trained = _retired_plan(database, user_id, "replaced", "2026-09-07", done=True)
    finished_unused = _retired_plan(database, user_id, "finished", "2026-10-05", done=False)
    replaced_unused = _retired_plan(database, user_id, "replaced", "2026-11-02", done=False)
    current = new_id()
    database.batch(plan_with_history_rows(user_id, current, status="active", done=False, start_date="2026-11-16"))
    someone_else = new_id()
    database.execute(*user_row(someone_else))
    theirs = _retired_plan(database, someone_else, "finished", "2026-10-12", done=False)
    kept = {plan_id: rows_of_plan(database, plan_id) for plan_id in (trained, current, theirs)}
    removable = {plan_id: rows_of_plan(database, plan_id) for plan_id in (finished_unused, replaced_unused)}
    capsys.readouterr()

    assert command_exit_code(plan_cleanup.main, ["--user-id", user_id]) == 0, backend_name
    listed = capsys.readouterr().out
    assert "2026-10-05" in listed and "2026-11-02" in listed
    assert "2026-09-07" not in listed and "2026-11-16" not in listed and "2026-10-12" not in listed
    assert "Felt heavy" not in listed
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in removable} == removable  # a dry run writes nothing

    assert command_exit_code(plan_cleanup.main, ["--user-id", user_id, "--apply"]) == 0
    assert "Felt heavy" not in capsys.readouterr().out
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in removable} == {
        finished_unused: {}, replaced_unused: {}}
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in kept} == kept

    assert command_exit_code(plan_cleanup.main, ["--user-id", user_id, "--apply"]) == 0  # safe to rerun: nothing left to remove
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in kept} == kept


# [A1] Only a done run or a done strength day keeps the old plan (retired): a done strength day alone is enough, while
# missed and skipped runs and a skipped strength day aren't a done session, so that plan is removed whole.
@pytest.mark.parametrize("old_sessions, kept", [
    (lambda user, plan: [strength_workout_row(user, plan, day="2026-11-20", status="completed"),
                         workout_row(user, plan, day="2026-11-19", status="missed")], True),
    (lambda user, plan: [strength_workout_row(user, plan, day="2026-11-20", status="skipped"),
                         workout_row(user, plan, day="2026-11-19", status="missed"),
                         workout_row(user, plan, day="2026-11-17", status="skipped")], False),
], ids=["done_strength_day_only_is_retired", "missed_and_skipped_only_is_removed"])
def test_retire_or_remove_keeps_a_plan_only_for_a_done_run_or_done_strength_day(backend_db, old_sessions, kept):
    database = backend_db[0]
    user_id, plan_id = new_user(database), new_id()
    database.batch([plan_row(plan_id, user_id), *old_sessions(user_id, plan_id),
                    workout_row(user_id, plan_id, day="2026-11-24"),
                    strength_workout_row(user_id, plan_id, day="2026-11-25")])

    database.batch(plan_cleanup.retire_or_remove_statements(plan_id, skipped_from="2026-11-23"))

    if kept:
        assert rows_of_plan(database, plan_id) == {
            "plans": ["replaced"], "workouts": ["completed", "missed", "replaced", "replaced"]}
    else:
        assert rows_of_plan(database, plan_id) == {}


# The safety copy of the old session tables still points at plans and adjustments: removing a plan
# clears its rows there too, so the copy never blocks the removal and keeps none of a removed plan's data. A row
# outside the plan that carries one of its adjustments only loses the link.
def test_removing_a_plan_clears_its_rows_from_the_safety_copy_of_the_old_session_tables(backend_db):
    database = backend_db[0]
    user_id, plan_id, adjustment_id, one_off = new_user(database), new_id(), new_id(), new_id()
    old_run = ("INSERT INTO legacy_workouts (id, user_id, plan_id, adjustment_id, scheduled_date, type, title, status,"
               " created_at) VALUES (?, ?, ?, ?, '2026-11-20', 'run', 'Easy run', ?, '2026-11-01T00:00:00')")
    database.batch([
        plan_row(plan_id, user_id), adjustment_row(adjustment_id, user_id, plan_id),
        (old_run, (new_id(), user_id, plan_id, adjustment_id, "replaced")),
        (old_run, (one_off, user_id, None, adjustment_id, "done")),
        ("INSERT INTO legacy_strength_workouts (id, user_id, plan_id, scheduled_date, focus, title, status, created_at)"
         " VALUES (?, ?, ?, '2026-11-21', 'legs', 'Leg strength', 'planned', '2026-11-01T00:00:00')",
         (new_id(), user_id, plan_id)),
    ])

    database.batch(plan_cleanup.remove_plan_statements(plan_id))

    assert rows_of_plan(database, plan_id) == {}
    assert database.execute("SELECT id, adjustment_id FROM legacy_workouts") == [
        {"id": one_off, "adjustment_id": None}]


# An achievement stays when the plan of the session that earned it is removed: it never blocks the removal.
def test_removing_a_plan_keeps_an_achievement_earned_on_its_strength_day(backend_db):
    database = backend_db[0]
    user_id, plan_id, day_id = new_user(database), new_id(), new_id()
    database.batch([
        plan_row(plan_id, user_id),
        strength_workout_row(user_id, plan_id, day="2026-11-20", strength_id=day_id),  # lifted, never marked done
        strength_set_row(user_id, day_id, "2026-11-20", 0, 0, 301, "Seated Row", 8, 30),
        ("INSERT INTO strength_achievements (id, user_id, kind, achievement_key, workout_id, achieved_on, found_on,"
         " rank) VALUES (?, ?, 'best', ?, ?, '2026-11-20', '2026-11-20', 50)",
         (new_id(), user_id, f"best:301:{day_id}", day_id)),
    ])

    database.batch(plan_cleanup.remove_plan_statements(plan_id))

    assert rows_of_plan(database, plan_id) == {}
    assert [row["workout_id"] for row in database.execute("SELECT workout_id FROM strength_achievements")] == [day_id]


# Removing a plan deletes the rows of every table that points at a plan or at its workouts, strength days or
# adjustments; a later migration adding such a table must add it to the delete too, or the delete fails on the foreign
# key inside the new plan's save.
def test_removing_a_plan_covers_every_table_that_points_at_its_rows(backend_db):
    database = backend_db[0]
    tables = [row["name"] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    pointing = {table for table in tables for key in database.execute(
        f"SELECT \"table\" AS target FROM pragma_foreign_key_list('{table}')")
        if key["target"] in ("plans", "workouts", "adjustments")}
    handled = {re.search(r"^(?:DELETE FROM|UPDATE) (\w+)", sql).group(1) for sql in plan_cleanup._REMOVE_SQL}
    assert pointing - handled == set()


# [A1] Retiring with the new plan's first day turns only this plan's skipped runs and strength days from that day on
# into `replaced`; its earlier skipped days, her added runs and another plan's skipped days stay skipped.
def test_retire_lets_go_only_this_plans_skipped_days_from_the_new_plans_first_day(backend_db):
    database = backend_db[0]
    user_id, plan_id, other_plan = new_user(database), new_id(), new_id()
    rows = {  # id: (kind, plan, day, status expected after the retire)
        "run-before": ("workouts", plan_id, "2026-11-22", "skipped"),
        "run-on": ("workouts", plan_id, "2026-11-23", "replaced"),
        "run-after": ("workouts", plan_id, "2026-11-27", "replaced"),
        "strength-before": ("strength", plan_id, "2026-11-21", "skipped"),
        "strength-on": ("strength", plan_id, "2026-11-23", "replaced"),
        "strength-after": ("strength", plan_id, "2026-11-28", "replaced"),
        "added-run-after": ("workouts", None, "2026-11-25", "skipped"),
        "other-plan-run-after": ("workouts", other_plan, "2026-11-26", "skipped"),
        "other-plan-strength-after": ("strength", other_plan, "2026-11-24", "skipped"),
    }
    database.batch([
        plan_row(plan_id, user_id, start_date="2026-11-09"), plan_row(other_plan, user_id, status="replaced"),
        workout_row(user_id, plan_id, day="2026-11-10", status="completed"),
        *[workout_row(user_id, plan, day=day, status="skipped", workout_id=row_id) if table == "workouts"
          else strength_workout_row(user_id, plan, day=day, status="skipped", strength_id=row_id)
          for row_id, (table, plan, day, _) in rows.items()],
    ])

    database.batch(plan_cleanup.retire_or_remove_statements(plan_id, skipped_from="2026-11-23"))

    statuses = day_statuses(database)
    assert {row_id: statuses[row_id] for row_id in rows} == {
        row_id: expected for row_id, (_, _, _, expected) in rows.items()}
