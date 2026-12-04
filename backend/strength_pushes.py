"""Sending tomorrow's strength workout to her Gym Monster 2, once, and recording every send (`strength_pushes`).

Speediance doesn't de-duplicate a repeated push, can't date one and has no delete command, so each workout is named
with its date and focus (`Cadence · 2026-12-06 · Legs`) and recorded before it's sent. A workout whose content
changed after it was sent goes again as `… · v2`, and the old one is named for removal by hand in the Speediance app.

Imports only the database, the COROS name prefix and speediance-cli's wrapper: never the plan generator or the
exercise catalogue's refresh (they read the settings file at import). Status lines are fixed text plus the
workout's name: never the exercises or the tool's output.
"""

import hashlib
import json
import subprocess
import uuid
from datetime import date, datetime, timedelta, timezone

from backend.coros_client import CADENCE_WORKOUT_PREFIX
from backend.db import Database
from backend.speediance_client import Runner, SpeedianceCliError, push_plan

FOCUS_NAMES = {"legs": "Legs", "upper_core": "Upper/Core"}


class StrengthPushError(Exception):
    """Sending a strength workout to the GM2 failed. Fixed text and the exit code only."""


def push_name(day: date, focus: str, version: int = 1) -> str:
    """The workout's name on the GM2: `Cadence · YYYY-MM-DD · Legs|Upper/Core`, plus ` · vN` from version 2."""
    name = f"{CADENCE_WORKOUT_PREFIX}{day.isoformat()} · {FOCUS_NAMES[focus]}"
    return name if version == 1 else f"{name} · v{version}"


def plan_hash(plan_json: str) -> str:
    """A workout's fingerprint: the same exercises give the same hash, whatever the key order or spacing."""
    canonical = json.dumps(json.loads(plan_json), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def push_strength_workouts(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False,
                           run: Runner = subprocess.run) -> list[str]:
    """Send tomorrow's planned strength workout (active plan) to the GM2 unless already sent; the status lines.

    `dry_run`: pass it through the tool's dry run and write nothing; a failure there is only a line.
    Raises StrengthPushError after recording a failed send: it's never re-sent automatically (it may have
    been created anyway).
    """
    tomorrow = today + timedelta(days=1)
    rows = database.execute(
        "SELECT s.id, s.focus, s.plan_json FROM strength_workouts s JOIN plans p ON p.id = s.plan_id"
        " WHERE s.user_id = ? AND s.scheduled_date = ? AND s.status = 'planned' AND p.status = 'active'",
        (user_id, tomorrow.isoformat()))
    if not rows:
        return []
    row = rows[0]  # at most one: the one_live_strength_workout_per_day index
    if not row["plan_json"]:
        return ["strength: no exercises yet for tomorrow, nothing sent"]
    plan = json.loads(row["plan_json"])
    shortlist = {r["exercise_id"] for r in database.execute(
        "SELECT exercise_id FROM exercise_catalog WHERE user_id = ?", (user_id,))}
    if any(exercise["id"] not in shortlist for exercise in plan["exercises"]):
        return ["strength: not sent: an exercise isn't on the shortlist"]

    workout_hash = plan_hash(row["plan_json"])
    earlier = database.execute(
        "SELECT name, plan_hash, status FROM strength_pushes WHERE user_id = ? AND scheduled_date = ?"
        " ORDER BY version", (user_id, tomorrow.isoformat()))
    same = [push for push in earlier if push["plan_hash"] == workout_hash]
    if same:
        status = same[0]["status"]
        return [f"strength: already sent {same[0]['name']}" if status == "sent"
                else f"strength: not sent again: earlier push {status}"]
    version = len(earlier) + 1
    name = push_name(tomorrow, row["focus"], version)
    lines = [f"strength: {earlier[-1]['name']} needs removing in the Speediance app"] if earlier else []
    workout = {"name": name, "exercises": plan["exercises"]}

    if dry_run:
        try:
            push_plan(creds, workout, dry_run=True, run=run)
        except SpeedianceCliError as error:
            return [*lines, f"strength: practice send failed: {error}"]
        return [*lines, f"would send {name}"]

    push_id = str(uuid.uuid4())
    claimed = database.execute(
        "INSERT INTO strength_pushes (id, user_id, strength_workout_id, scheduled_date, name, plan_hash, version,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'sending', ?) ON CONFLICT DO NOTHING RETURNING id",
        (push_id, user_id, row["id"], tomorrow.isoformat(), name, workout_hash, version,
         datetime.now(timezone.utc).isoformat()))
    if not claimed:  # another run recorded it first
        return [f"strength: already sent {name}"]
    try:
        push_plan(creds, workout, run=run)
    except SpeedianceCliError as error:
        database.execute("UPDATE strength_pushes SET status = 'failed', error = ? WHERE id = ?", (str(error), push_id))
        exit_code = "?" if error.exit_code is None else error.exit_code
        raise StrengthPushError(f"strength push failed (exit {exit_code})") from None
    database.execute("UPDATE strength_pushes SET status = 'sent' WHERE id = ?", (push_id,))
    return [*lines, f"sent {name}"]
