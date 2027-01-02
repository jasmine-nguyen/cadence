"""The 22:00 check's last strength step: removing workouts Cadence sent to her GM2 that no longer belong.

A sent workout no longer belongs when a newer version was sent for its date (`… · v2`), or when its date has no
strength day still planned or done (skipped, moved by the nightly week shift, or replaced with its plan or a
strength-days change). Only the last 14 days' sends (`REMOVAL_DAYS`, from 13 days ago to tomorrow) are looked at;
older leftovers are for removal by hand. A day still planned after its date keeps its workout, and so does a date
whose day was replaced by another one until a newer version is sent for it.

Deleting can't be undone, so:
- only a workout whose exact name is in this person's `strength_push_history` (sent or failed, never one still
  sending) is deleted, never one matched by prefix or date;
- a workout whose session she did is kept (its day is done or has saved sets, or the machine has a session with its
  name), until we know whether deleting it also removes the session's record; when her sessions can't be read for
  certain, nothing is deleted that night;
- one id per request, then her workout list is read again to confirm it's gone before `removed_at` is set (also
  set, quietly, when her list has no workout with that name: already gone or never created), so a rerun does nothing;
- anything that fails keeps the old "needs removing in the Speediance app" line for removal by hand, and never fails
  the night.

With nothing to remove, Speediance isn't contacted (no sign-in). A practice run only says what it would remove. Lines
are fixed text plus Cadence's own workout names: never an id, a token, another workout's name or a reply.
"""

import subprocess
import time
from datetime import date, datetime, timedelta, timezone

from backend.db import Database
from backend.speediance_api import (DELETE_WORKOUT_PATH, SpeedianceSession, SpeedianceSignedOutError,
                                    SpeedianceUnreachableError, list_custom_workouts, read_machine_sessions,
                                    sign_in_again)
from backend.speediance_client import Runner
from backend.strength_days import strength_sql
from backend.strength_pushes import MACHINE_READ_TIMEOUT_S, removal_line

REMOVAL_DAYS = 14  # from 13 days ago to tomorrow
REMOVAL_BUDGET_S = 60  # the whole step's seconds, part of the night's 900 s (`backend/coach_calls.py`)
REQUEST_TIMEOUT_S = 30
CONFIRM_CHECKS, CONFIRM_WAIT_S = 3, 3  # her list may take a moment to catch up after a delete


def _stale_sends(database: Database, user_id: str, today: date) -> list[dict]:
    """Her sends in the window that no longer belong and whose session she didn't do, oldest first."""
    return database.execute(
        "SELECT h.id, h.name, h.status, h.scheduled_date FROM strength_push_history h"
        " WHERE h.user_id = ? AND h.removed_at IS NULL AND h.status IN ('sent', 'failed')"
        " AND h.scheduled_date BETWEEN ? AND ?"
        " AND (EXISTS (SELECT 1 FROM strength_push_history n WHERE n.user_id = h.user_id"
        "       AND n.scheduled_date = h.scheduled_date AND n.version > h.version AND n.status = 'sent')"
        "  OR NOT EXISTS (SELECT 1 FROM workouts w WHERE " + strength_sql("w") + " AND w.user_id = h.user_id"
        "       AND w.scheduled_date = h.scheduled_date AND w.status IN ('planned', 'completed')))"
        " AND NOT EXISTS (SELECT 1 FROM strength_pushes p JOIN workouts d ON d.id = p.workout_id WHERE p.id = h.id"
        "       AND (d.status = 'completed' OR EXISTS (SELECT 1 FROM strength_sets s WHERE s.workout_id = d.id)))"
        " ORDER BY h.scheduled_date, h.version",
        (user_id, (today - timedelta(days=REMOVAL_DAYS - 1)).isoformat(), (today + timedelta(days=1)).isoformat()))


def _mark_removed(database: Database, send_id: str) -> None:
    database.execute("UPDATE strength_push_history SET removed_at = ? WHERE id = ? AND removed_at IS NULL",
                     (datetime.now(timezone.utc).isoformat(), send_id))


def remove_stale_gym_workouts(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False,
                              run: Runner = subprocess.run, clock=time.monotonic, sleep=time.sleep,
                              budget_s: float = REMOVAL_BUDGET_S) -> list[str]:
    """Remove her sent workouts that no longer belong from the GM2 (rules: the module docstring); the status lines.

    Never raises: a failure is one line with its type, plus the manual-removal line of each workout still there."""
    deadline = clock() + budget_s
    candidates: list[dict] = []
    left: list[dict] = []  # still to remove by hand if this fails
    try:
        candidates = _stale_sends(database, user_id, today)
        if not candidates:
            return []
        if dry_run:
            return [f"would check {len(candidates)} gym workout(s) for removal",
                    *(f"would remove {send['name']}" for send in candidates)]
        left = candidates
        oldest = date.fromisoformat(candidates[0]["scheduled_date"])
        days = max((today - oldest).days + 2, 1)
        titles = {session.get("title") for session in read_machine_sessions(
            creds, days, run=run, timeout=MACHINE_READ_TIMEOUT_S, must_be_certain=True) if isinstance(session, dict)}
        left = [send for send in candidates if send["name"] not in titles]  # one done on the machine stays, quietly
        if not left:
            return []
        return _remove(database, creds, left, run, clock, sleep, deadline)
    except Exception as error:  # never fails the night; its text may hold her details
        return [f"strength: gym workout removal failed ({type(error).__name__})",
                *(removal_line(send) for send in left)]


def _remove(database: Database, creds: dict, sends: list[dict], run: Runner, clock, sleep, deadline: float
            ) -> list[str]:
    def timeout() -> float:
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError("removal budget used up")
        return min(REQUEST_TIMEOUT_S, remaining)

    session = SpeedianceSession(creds)
    try:
        listing = list_custom_workouts(session, timeout())
    except SpeedianceSignedOutError:  # Speediance ended the saved sign-in: sign in once, then try again
        sign_in_again(creds, 1, run, MACHINE_READ_TIMEOUT_S)
        session = SpeedianceSession(creds)
        listing = list_custom_workouts(session, timeout())

    lines, deleted = [], {}  # send id → the ids deleted for it
    failed = []
    for index, send in enumerate(sends):
        ids = [row["id"] for row in listing if row["name"] == send["name"]]
        if not ids:  # already gone, or never created
            _mark_removed(database, send["id"])
            continue
        try:
            for workout_id in ids:  # a retried push may have made two: each its own request
                session.delete(DELETE_WORKOUT_PATH, [("ids", workout_id)], timeout())
            deleted[send["id"]] = ids
        except SpeedianceUnreachableError:  # the next request would wait as long: the rest are left for later
            failed.extend(sends[index:])
            break
        except Exception:
            failed.append(send)

    gone: set = set()
    if deleted:
        wanted = {workout_id for ids in deleted.values() for workout_id in ids}
        for check in range(CONFIRM_CHECKS):
            if check:
                sleep(min(CONFIRM_WAIT_S, max(deadline - clock(), 0)))
            try:
                still_there = {row["id"] for row in list_custom_workouts(session, timeout())}
            except Exception:  # unconfirmed: removed by hand, or confirmed (and recorded) on a later night
                break
            gone = wanted - still_there  # only our ids count
            if gone == wanted or deadline - clock() <= 0:
                break
    for send in sends:
        ids = deleted.get(send["id"])
        if ids is None:
            if send in failed:
                lines.append(removal_line(send))
        elif set(ids) <= gone:
            _mark_removed(database, send["id"])
            lines.append(f"strength: removed {send['name']} from the Gym Monster")
        else:
            lines.append(removal_line(send))
    return lines
