"""Old plans' cleanup (`backend/plan_cleanup.py`): the command `main(argv)` lists her replaced and finished plans with
no done session and, with `--apply`, removes each with every row that belongs to it. Only the database is faked
(`backend_db`, through `connect`)."""

import pytest

from tests.support.core_rows import new_user, new_id, user_row
from tests.support.plan_history import plan_with_history_rows, rows_of_plan


def _retired_plan(database, user_id, status, start_date, done):
    """Save an old plan with history, its planned runs and strength days `replaced` as a retired plan's are."""
    plan_id = new_id()
    database.batch(plan_with_history_rows(user_id, plan_id, status=status, done=done, start_date=start_date))
    for table in ("workouts", "strength_workouts"):
        database.execute(f"UPDATE {table} SET status = 'replaced' WHERE plan_id = ? AND status = 'planned'", (plan_id,))
    return plan_id


def _run(argv):
    from backend import plan_cleanup

    try:
        return plan_cleanup.main(argv) or 0
    except SystemExit as stop:
        return stop.code or 0


# A dry run (the default) lists only her old plans with nothing done, by dates and counts, and changes nothing.
# `--apply` removes exactly those, every row that belongs to them included, and a rerun finds nothing more. Her
# current plan, an old plan with a done run and another person's plans are never touched; no health data is printed.
def test_cleanup_lists_her_old_plans_with_nothing_done_and_removes_only_those_with_apply(
        backend_db, monkeypatch, capsys):
    from backend import plan_cleanup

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

    assert _run(["--user-id", user_id]) == 0, backend_name
    listed = capsys.readouterr().out
    assert "2026-10-05" in listed and "2026-11-02" in listed
    assert "2026-09-07" not in listed and "2026-11-16" not in listed and "2026-10-12" not in listed
    assert "Felt heavy" not in listed
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in removable} == removable  # a dry run writes nothing

    assert _run(["--user-id", user_id, "--apply"]) == 0
    assert "Felt heavy" not in capsys.readouterr().out
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in removable} == {
        finished_unused: {}, replaced_unused: {}}
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in kept} == kept

    assert _run(["--user-id", user_id, "--apply"]) == 0  # safe to rerun: nothing left to remove
    assert {plan_id: rows_of_plan(database, plan_id) for plan_id in kept} == kept
