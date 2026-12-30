"""The session move's rehearsal and check (`python -m backend.workouts_move_check`): `rehearse --database <file>`
moves a copy of an old-layout file and compares counts before and after; `check` compares the safety copy with the
moved `workouts` table. Both print counts and totals only, and exit 1 on any mismatch."""

from backend import db, workouts_move_check
from tests.support.commands import command_exit_code
from tests.support.core_rows import strength_workout_row, watch_walk_row, workout_row
from tests.support.migrations import apply_migrations_before
from tests.support.old_session_layout import MOVE_MIGRATION, seed_old_session_layout


def _local_database(path):
    return db.connect({"TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}, local_path=path)


def _tables(path):
    return {row["name"] for row in _local_database(path).execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_rehearsal_and_check_print_only_counts_and_exit_1_once_a_moved_session_is_missing(
        tmp_path, monkeypatch, capsys):
    old_file = tmp_path / "copy.db"
    old = _local_database(old_file)
    apply_migrations_before(old, tmp_path, MOVE_MIGRATION)
    user_id, plan_id, expected, links = seed_old_session_layout(old)
    never_printed = [user_id, plan_id, *expected, "Some run", "Gym day title", "Why this", "2026-11", "a-long", "@example"]

    # Rehearsing moves a copy: the counts match, and the file she exported stays at the old layout.
    assert command_exit_code(workouts_move_check.main, ["rehearse", "--database", str(old_file)]) == 0
    rehearsal = capsys.readouterr().out
    assert any(character.isdigit() for character in rehearsal)
    assert "strength_workouts" in _tables(old_file) and "legacy_workouts" not in _tables(old_file)

    # After the release, `check` reads the live database (read-only) against its safety copy.
    db.apply_migrations(old)
    monkeypatch.setattr(workouts_move_check, "get_secrets", lambda *args, **kwargs: {})
    monkeypatch.setattr(workouts_move_check, "connect", lambda *args, **kwargs: old)
    assert command_exit_code(workouts_move_check.main, ["check"]) == 0
    matching = capsys.readouterr().out

    # Sessions saved after the release (a new run, a strength day, a walk) aren't part of the move: still no difference.
    old.batch([workout_row(user_id, plan_id, day="2026-12-01", status="completed", actual_distance_km=4.0,
                           actual_duration_seconds=1500),
               strength_workout_row(user_id, plan_id, day="2026-12-02"),
               watch_walk_row(user_id, day="2026-12-03")])
    assert command_exit_code(workouts_move_check.main, ["check"]) == 0
    capsys.readouterr()

    # A run moved under the wrong kind is a difference, though its type and status still match.
    [walk_run] = old.execute("SELECT id FROM workouts WHERE session_type = 'walk_run' LIMIT 1")
    old.execute("UPDATE workouts SET session_type = 'easy_run' WHERE id = ?", (walk_run["id"],))
    assert command_exit_code(workouts_move_check.main, ["check"]) == 1
    wrong_kind = capsys.readouterr().out
    old.execute("UPDATE workouts SET session_type = 'walk_run' WHERE id = ?", (walk_run["id"],))

    old.batch([("DELETE FROM feedback WHERE workout_id = ?", (links["feedback"],)),
               ("DELETE FROM workouts WHERE id = ?", (links["feedback"],))])
    assert command_exit_code(workouts_move_check.main, ["check"]) == 1
    mismatch = capsys.readouterr()

    for output in (rehearsal, matching, wrong_kind, mismatch.out, mismatch.err):
        assert not [text for text in never_printed if text in output]
