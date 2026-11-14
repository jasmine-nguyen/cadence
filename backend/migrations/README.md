# Migrations

Numbered SQL files that build the database layout, applied by
`python -m backend.db` (run from the repo root).

- Name each file `NNNN_what_it_does.sql`, e.g. `0001_create_runs.sql`: four digits,
  then lowercase letters, digits and `_`. Numbers are unique.
- One file per change. Files are applied in number order, once each, and each file
  is all-or-nothing: if any statement fails, nothing in that file is kept.
  The runner adds the transaction, so files never contain `BEGIN`, `COMMIT`,
  `ROLLBACK` or `SAVEPOINT` (the runner refuses them).
- Never edit a file that has been applied anywhere (your Mac or Turso). Add a new
  one instead.
- The `schema_migrations` table records which files have been applied; the runner
  creates it, so it needs no file here.
