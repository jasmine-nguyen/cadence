"""Sending tomorrow's strength workout to her Gym Monster 2, once, and recording every send twice.

`strength_pushes` links each send to its strength day (the machine read-back needs it) and is deleted with a plan she
never trained on; `strength_push_history` (same id, no link to a plan) keeps every send for good, since the GM2 still
holds it. Each write goes to both in one batch (`_paired_writes`), and "already sent" and the next version are read
from the history, so a new plan's day on a date a deleted plan sent is never sent again as a second v1.

Speediance doesn't de-duplicate a repeated push and can't date one, so each workout is named with its date and focus
(`Cadence · 2026-12-06 · Legs`) and recorded before it's sent. A workout whose content changed after it was sent goes
again as `… · v2`; the same night's removal step (`backend/gym_workout_removals.py`) deletes the old one.
The next nights read the GM2's recent sessions back and mark a strength day done when one carries its exact name.

Imports only the database, the COROS name prefix and speediance-cli's wrapper: never the plan generator or the
exercise catalogue's refresh (they read the settings file at import). Status lines are fixed text plus the
workout's name: never the exercises or the tool's output.
"""

import json
import subprocess
import uuid
from datetime import date, datetime, timedelta, timezone

from backend.coros_client import CADENCE_WORKOUT_PREFIX
from backend.db import Database
from backend.fingerprints import content_hash
from backend.speediance_api import read_machine_sessions
from backend.speediance_client import Runner, SpeedianceCliError, push_plan
from backend.strength_days import strength_kind_sql, strength_sql

KIND_NAMES = {"legs": "Legs", "full_body": "Full-Body", "upper_core": "Upper-Core"}
# Refused login, usage, bad plan, config: the tool stops before pushing. Not found or couldn't start (127): it never
# ran.
NOTHING_CREATED_EXITS = {2, 64, 65, 78, 127}
# Of those, the ones a rerun that evening can fix (after she reconnects Speediance): a refused login, a missing one.
# A usage error, a refused workout or a missing tool fails the same way again until a code fix.
RERUN_FIXES_EXITS = {2, 78}
MACHINE_READ_TIMEOUT_S = 45  # part of the night's 900 s budget (`backend/coach_calls.py`)


class StrengthPushError(Exception):
    """Sending a strength workout to the GM2 failed. Fixed text and the exit code only.

    `kind`: `no_exercises`, `off_shortlist` (nothing sent) or `send` (with the tool's `exit_code`, None when unknown;
    `NOTHING_CREATED_EXITS` and `RERUN_FIXES_EXITS` say what a rerun that evening can do)."""

    def __init__(self, message: str, kind: str = "send", exit_code: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.exit_code = exit_code


def _paired_writes(sql: str, params: tuple) -> list[tuple[str, tuple]]:
    """`sql` (a `{table}` statement keyed by the send's id) for both `strength_pushes` and `strength_push_history`,
    for one `database.batch`."""
    return [(sql.format(table=table), params) for table in ("strength_pushes", "strength_push_history")]


def _claim_statements(push_id: str, user_id: str, strength_id: str, day: str, name: str, workout_hash: str,
                      version: int) -> list[tuple[str, tuple]]:
    """Record a send as `sending` in both tables, for one `database.batch` that returns `[{"id": …}]` only when this
    run claimed it: the history insert goes first, and the pushes row is written only when it did (`changes()`)."""
    created_at = datetime.now(timezone.utc).isoformat()
    return [
        ("INSERT INTO strength_push_history (id, user_id, scheduled_date, name, plan_hash, version, status,"
         " created_at) VALUES (?, ?, ?, ?, ?, ?, 'sending', ?) ON CONFLICT DO NOTHING",
         (push_id, user_id, day, name, workout_hash, version, created_at)),
        # The WHERE lets SQLite parse the upsert after a SELECT.
        ("INSERT INTO strength_pushes (id, user_id, workout_id, scheduled_date, name, plan_hash, version,"
         " status, created_at) SELECT ?, ?, ?, ?, ?, ?, ?, 'sending', ? WHERE changes() = 1"
         " ON CONFLICT DO NOTHING RETURNING id",
         (push_id, user_id, strength_id, day, name, workout_hash, version, created_at)),
    ]


def push_name(day: date, kind: str, version: int = 1) -> str:
    """The workout's name on the GM2: `Cadence · YYYY-MM-DD · Legs|Full-Body|Upper-Core`, plus ` · vN` from version 2."""
    name = f"{CADENCE_WORKOUT_PREFIX}{day.isoformat()} · {KIND_NAMES[kind]}"
    return name if version == 1 else f"{name} · v{version}"


def latest_send(database: Database, user_id: str, day: str) -> dict | None:
    """The latest send to the GM2 for `day` (ISO), finished or not: its name, plan_hash, status and version."""
    rows = database.execute(
        "SELECT name, plan_hash, status, version FROM strength_push_history WHERE user_id = ? AND scheduled_date = ?"
        " ORDER BY version DESC LIMIT 1", (user_id, day))
    return rows[0] if rows else None


def removal_line(send: dict) -> str:
    """The line naming a send to remove by hand (the removal step's fallback); a failed or unfinished one may not be
    on the machine."""
    need = "needs" if send["status"] == "sent" else "may need"
    return f"strength: {send['name']} {need} removing in the Speediance app"


def push_strength_workouts(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False,
                           run: Runner = subprocess.run) -> list[str]:
    """Send tomorrow's planned strength workout (active plan) to the GM2 unless already sent; the status lines.

    `dry_run`: pass it through the tool's dry run and write nothing; a failure there is only a line.
    Raises StrengthPushError on a failed send, and when tomorrow's day has no exercises or one off her shortlist
    (nothing sent; `python -m backend.plan_generation --strength-only` fills missing exercises). When the tool
    certainly created nothing (`NOTHING_CREATED_EXITS`) the record is deleted, so a rerun the same night (before
    midnight Melbourne) sends it; the next night only looks at the day after, so the failed night's failure email
    is the cue to rerun. Otherwise it's kept as `failed` and never re-sent automatically (it may have been created
    anyway).
    """
    tomorrow = today + timedelta(days=1)
    rows = database.execute(
        f"SELECT s.id, {strength_kind_sql('s')} AS kind, s.steps_json FROM workouts s JOIN plans p ON p.id = s.plan_id"
        f" WHERE {strength_sql('s')} AND s.user_id = ? AND s.scheduled_date = ? AND s.status = 'planned' AND p.status = 'active'",
        (user_id, tomorrow.isoformat()))
    if not rows:
        return []
    row = rows[0]  # at most one: the one_live_workout_per_day index (per type)
    unsendable = kind = None
    if not row["steps_json"]:
        unsendable, kind = "no exercises for tomorrow", "no_exercises"
    else:
        plan = json.loads(row["steps_json"])
        shortlist = {r["exercise_id"] for r in database.execute(
            "SELECT exercise_id FROM exercise_catalog WHERE user_id = ?", (user_id,))}
        if any(exercise["id"] not in shortlist for exercise in plan["exercises"]):
            unsendable, kind = "an exercise isn't on the shortlist", "off_shortlist"
    if unsendable and dry_run:
        return [f"strength: not sent: {unsendable}"]
    if unsendable:  # fails the night like a failed send, so the failure email says why
        raise StrengthPushError(f"strength push failed ({unsendable})", kind)

    workout_hash = content_hash(json.loads(row["steps_json"]))
    latest = latest_send(database, user_id, tomorrow.isoformat())
    if latest and latest["plan_hash"] == workout_hash:  # only the latest: A → B → A sends A again
        return [f"strength: already sent {latest['name']}" if latest["status"] == "sent"
                else f"strength: not sent again: earlier push {latest['status']}"]
    version = latest["version"] + 1 if latest else 1
    name = push_name(tomorrow, row["kind"], version)
    workout = {"name": name, "exercises": plan["exercises"]}

    if dry_run:
        try:
            push_plan(creds, workout, dry_run=True, run=run)
        except SpeedianceCliError as error:
            return [f"strength: practice send failed: {error}"]
        return [f"would send {name}"]  # an older version goes in tonight's removal step

    push_id = str(uuid.uuid4())
    claimed = database.batch(_claim_statements(push_id, user_id, row["id"], tomorrow.isoformat(), name,
                                               workout_hash, version))
    if not claimed:  # another run recorded it first
        return [f"strength: already sent {name}"]
    try:
        push_plan(creds, workout, run=run)
    except SpeedianceCliError as error:
        if error.exit_code in NOTHING_CREATED_EXITS:
            database.batch(_paired_writes("DELETE FROM {table} WHERE id = ?", (push_id,)))
        else:
            # Written out, not `_paired_writes`: the error text is kept in strength_pushes only.
            database.batch([("UPDATE strength_pushes SET status = 'failed', error = ? WHERE id = ?",
                             (str(error), push_id)),
                            ("UPDATE strength_push_history SET status = 'failed' WHERE id = ?", (push_id,))])
        exit_code = "?" if error.exit_code is None else error.exit_code
        raise StrengthPushError(f"strength push failed (exit {exit_code})", exit_code=error.exit_code) from None
    database.batch(_paired_writes("UPDATE {table} SET status = 'sent' WHERE id = ?", (push_id,)))
    return [f"sent {name}"]


def mark_done_from_machine(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False,
                           run: Runner = subprocess.run) -> list[str]:
    """Mark today's or yesterday's sent strength day done when the GM2 has a session with its exact name; the lines.

    Skips the Speediance login when nothing was sent for those days. The tool's `date` is ignored (it's the
    machine's UTC day on Lambda): only the name counts. Never raises and never prints a session title.
    """
    days = ((today - timedelta(days=1)).isoformat(), today.isoformat())
    try:
        sent = database.execute(
            "SELECT DISTINCT s.id, p.name FROM strength_pushes p JOIN workouts s"
            " ON s.id = p.workout_id JOIN plans pl ON pl.id = s.plan_id WHERE p.user_id = ?"
            " AND p.status = 'sent' AND p.scheduled_date IN (?, ?) AND s.status = 'planned' AND pl.status = 'active'",
            (user_id, *days))
        if not sent:
            return []
        sessions = read_machine_sessions(creds, 2, run=run, timeout=MACHINE_READ_TIMEOUT_S)
        titles = {session.get("title") for session in sessions}
        matched = {row["id"] for row in sent if row["name"] in titles}
        if dry_run:
            return [f"would mark {len(matched)} strength day(s) done from the machine"]
        for strength_id in matched:
            database.execute("UPDATE workouts SET status = 'completed' WHERE id = ? AND status = 'planned'",
                             (strength_id,))
    except Exception as error:  # a failed read never fails the night; its text may hold her details
        return [f"strength: machine read failed ({type(error).__name__})"]
    return [f"strength: {len(matched)} marked done from the machine"]
