"""The real migrations, by name: tests never write a migration's number, so renumbering one changes no test."""

from backend import db


def migration_file(name):
    """The file name of the real migration called `name` (its file name without the number and `.sql`)."""
    [path] = db.MIGRATIONS_DIR.glob(f"[0-9][0-9][0-9][0-9]_{name}.sql")
    return path.name


def migration_files_from(name):
    """The file names of the migration called `name` and every later one, in the order they apply."""
    first = migration_file(name)
    return sorted(path.name for path in db.MIGRATIONS_DIR.glob("*.sql") if path.name >= first)


def apply_migrations_before(database, tmp_path, name):
    """Apply every real migration before the one called `name`, as a database that hasn't had it yet."""
    before, first_left_out = tmp_path / "migrations", migration_file(name)
    before.mkdir()
    for path in db.MIGRATIONS_DIR.glob("*.sql"):
        if path.name < first_left_out:
            (before / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    db.apply_migrations(database, before)
