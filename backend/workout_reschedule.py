"""Moving one of her planned runs to another day of its Mon–Sun plan week from the app (POST /workouts/{id}/reschedule).

A drop on a rest day moves the run; a drop on another planned run's day swaps the two. Saved strength days stay put
and count for the week's rules: a run can't land on one, or next to a leg day. Every resulting date is on or
after the earliest move day (`plan_pause.earliest_change_day`): tomorrow, or the day after from 22:00 Melbourne, since
the watch only catches up at the nightly calendar sync. The week's rules are checked in plain code (no AI): a move
that breaks one is refused and nothing is saved. The same check (`read_week_rules`) decides where the nightly check
may move a missed key run (`missed_run_moves`).

Saved like every plan change: the old rows become 'replaced' and copies on the new dates carry one 'app_edit'
'reschedule' adjustment, all or nothing (`replace_all_or_fail`), so a run the nightly check saves done at the same
moment is never moved.

Imports only the database, workout, split and rule helpers, so the app server's cold start stays free of COROS and
Claude.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.iso_dates import parse_iso_date
from backend.plan_pause import earliest_change_day, still_on_watch
from backend.plan_validation import RULE_REACH_DAYS, check_reschedule
from backend.planned_workouts import (
    guarded_copy_insert,
    plan_week,
    plan_week_start,
    read_held_workouts,
    read_plan_workouts,
    read_workout_for_copy,
    replace_all_or_fail,
    save_app_change,
)
from backend.strength_days import strength_rule_items
from backend.weekly_split import WeeklySplit, read_weekly_split

_CANT_MOVE = {"error": "can't move this run"}
_RUN_CHANGED = {"error": "run changed"}
_SOURCE_SQL = (
    "SELECT w.id, w.plan_id, w.scheduled_date, w.status, w.coros_name, p.status AS plan_status, p.start_date"
    " FROM workouts w JOIN plans p ON p.id = w.plan_id"
    " WHERE w.id = ? AND w.user_id = ? AND w.status IN ('planned', 'done', 'missed', 'skipped')"
)


@dataclass
class WeekRules:
    """A plan week's rule inputs, read once (`read_week_rules`), so several candidate changes are checked in memory.

    `held`: the week's planned and done runs, plus two days either side (three runs in a row and leg days across the
    edges); `strength`: the plan's strength days over the same days as the week rules' items (what a coach save's
    `strength_clash_guard` sees); `split`: the plan's weekly split."""
    start: date
    held: list[dict]
    strength: list[dict]
    split: WeeklySplit | None

    def broken(self, moves: dict[str, date], added: Sequence[tuple[dict, date]] = ()) -> str | None:
        """The code of the first week rule the change newly breaks, or None. The change moves held runs (`moves`:
        workout id → new day) and adds runs only in the "after" week (`added`: (row with `session_type` and `title`,
        day), e.g. a missed run the nightly check moves)."""
        def item(row: dict, day: date) -> dict:
            return {"date": day.isoformat(), "week": plan_week(self.start, day), "session_type": row["session_type"],
                    "title": row["title"] or ""}

        def items(moved: dict[str, date]) -> list[dict]:
            return [item(row, moved.get(row["id"], date.fromisoformat(row["scheduled_date"])))
                    for row in self.held] + self.strength

        after = items(moves) + [item(row, day) for row, day in added]
        broken = check_reschedule(items({}), after, self.split)
        return broken[0][0] if broken else None


def read_week_rules(database: Database, user_id: str, plan_id: str, start: date, origin: date,
                    exclude_ids: Collection[str] = ()) -> WeekRules:
    """The week rules' inputs for `origin`'s plan week (shared by the app's move and the nightly check's move of a
    missed run). `exclude_ids` leaves held runs out of both weeks (a practice night's missed run, not saved missed
    yet, which the check adds back as moved)."""
    monday = plan_week_start(start, origin)
    first = (monday - timedelta(days=RULE_REACH_DAYS)).isoformat()
    last = (monday + timedelta(days=6 + RULE_REACH_DAYS)).isoformat()
    held = [row for row in read_held_workouts(database, user_id, first, last) if row["id"] not in exclude_ids]
    return WeekRules(start, held, strength_rule_items(database, user_id, plan_id, start, first, last),
                     read_weekly_split(database, user_id))


def reschedule_workout(database: Database, user_id: str, workout_id: str, new_date: str, today: date,
                       now: datetime) -> tuple[int, dict]:
    """Move her run to `new_date` (ISO text), or swap it with the planned run already there: (status code, body).

    `today` is her local date and `now` the aware time. A 200's body is `{"stillOnWatch": ISO date or None}`: the
    day the watch still shows a moved run on, when it was synced there and that day is before the earliest move
    day. Errors never echo the input.
    """
    target = parse_iso_date(new_date)
    if target is None:
        return 400, {"error": "bad date"}
    rows = database.execute(_SOURCE_SQL, (workout_id, user_id))
    if not rows:  # not hers, not a plan run, or replaced (a retry after a move)
        return 404, {"error": "not found"}
    source = rows[0]
    origin, start = date.fromisoformat(source["scheduled_date"]), date.fromisoformat(source["start_date"])
    earliest = earliest_change_day(now, today)
    if source["status"] != "planned" or source["plan_status"] != "active" or origin < today:
        return 409, _CANT_MOVE
    if target == origin:
        return 200, {"stillOnWatch": None}
    if target < earliest or plan_week(start, target) != plan_week(start, origin):
        return 409, _CANT_MOVE
    plan_id = source["plan_id"]
    on_target = read_plan_workouts(database, user_id, plan_id, target.isoformat(), target.isoformat())
    if any(row["status"] != "planned" for row in on_target):
        return 409, _CANT_MOVE
    moves = {workout_id: target}
    if on_target:  # at most one: the one_live_workout_per_day index
        if origin < earliest:  # the swapped-in run would land on a day the watch already has
            return 409, _CANT_MOVE
        moves[on_target[0]["id"]] = origin

    rule = read_week_rules(database, user_id, plan_id, start, origin).broken(moves)
    if rule is not None:
        return 409, {"error": "breaks the week's rules", "rule": rule}

    adjustment_id, created_at = str(uuid.uuid4()), now.isoformat()
    reason = (f"Swapped {origin:%a} and {target:%a} in the app." if on_target
              else f"Moved from {origin:%a} to {target:%a} in the app.")
    statements = replace_all_or_fail(list(moves), adjustment_id, user_id, plan_id, "reschedule", reason, created_at)
    for moved_id, day in moves.items():
        row = read_workout_for_copy(database, user_id, moved_id)
        statements.append(guarded_copy_insert(row, user_id, plan_id, adjustment_id, day.isoformat(),
                                              row["why_today"], created_at))
    if not save_app_change(database, statements, adjustment_id,
                           {moved_id: day.isoformat() for moved_id, day in moves.items()}):
        return 409, _RUN_CHANGED
    watch_day = origin.isoformat() if still_on_watch(origin, source["coros_name"], now, today) else None
    return 200, {"stillOnWatch": watch_day}
