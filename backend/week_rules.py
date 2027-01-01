"""A plan week's rules for sessions moved within it, checked in plain code (no AI): the app's move of a run
(`workout_reschedule`) and the nightly check's shift of the week back a day after a missed session, strength days
included (`missed_run_moves`).

The week's planned and done runs and the plan's strength days count, plus two days either side (`RULE_REACH_DAYS`):
no run on a strength day, only an easy run or walk-run next to a light leg day (at most one such leg day a
week), no hard days back to back, no three runs in a row, a rest day kept,
the plan's weekly split (`plan_validation.check_reschedule`). Only rules the change newly breaks count.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from backend.db import Database
from backend.plan_validation import RULE_REACH_DAYS, check_reschedule, leg_days_breaking_rule, strength_item_light
from backend.planned_workouts import plan_week, plan_week_start, read_held_workouts
from backend.strength_days import read_strength_days
from backend.weekly_split import WeeklySplit, first_week_split


@dataclass
class WeekRules:
    """A plan week's rule inputs, read once (`read_week_rules`), so several candidate changes are checked in memory.

    `held`: the week's planned and done runs, plus two days either side (three runs in a row and leg days across the
    edges); `strength`: the plan's planned and done strength days over the same days; `split`: the plan's weekly split; `week1_split`: week 1's (`first_week_split`: a
    mid-week start's short week 1 holds its own share)."""
    start: date
    held: list[dict]
    strength: list[dict]
    split: WeeklySplit | None
    week1_split: WeeklySplit | None

    def broken_by_moves(self, moves: dict[str, date],
                        added: Collection[tuple[dict, date]] = ()) -> str | None:
        """The code of the first week rule newly broken by moving held runs or strength days (`moves`: workout id →
        new day) and adding each `(row, day)` in `added` (a row with `session_type` and `title`, or a strength row
        with `type` 'strength': e.g. a missed or skipped session the nightly check moves, as the held runs and strength
        items leave out missed and skipped rows), or None."""
        after = self._items(moves) + [self._item(row, day) for row, day in added]
        broken = check_reschedule(self._items({}), after, self.split, self.week1_split)
        return broken[0][0] if broken else None

    def leg_day_broken_by_adding(self, row: dict, day: date) -> bool:
        """Whether adding `row` (a run she adds outside the plan, with `session_type` and `title`) on `day` newly breaks
        the leg-day rule (`plan_validation.leg_days_breaking_rule`) for a strength day read. Only that rule: an added
        run sits outside the plan's split."""
        before = self._items({})
        return bool(leg_days_breaking_rule(before + [self._item(row, day)]) - leg_days_breaking_rule(before))

    def _item(self, row: dict, day: date) -> dict:
        strength = row.get("type") == "strength"
        found = {"date": day.isoformat(), "week": plan_week(self.start, day),
                 "session_type": "strength" if strength else row["session_type"], "title": row["title"] or ""}
        if strength:  # a row without its workout read counts as a full-size leg day (cautious)
            found["light"] = "steps_json" in row and strength_item_light(found["title"], row["steps_json"])
        return found

    def _items(self, moved: dict[str, date]) -> list[dict]:
        return [self._item(row, moved.get(row["id"], date.fromisoformat(row["scheduled_date"])))
                for row in self.held + self.strength]

    def seen_strength(self) -> list[dict]:
        """The strength days read, as the `{date, title}` items `strength_clash_guard` leaves out."""
        return [{"date": row["scheduled_date"], "title": row["title"]} for row in self.strength]


def read_week_rules(database: Database, user_id: str, plan_id: str, start: date, origin: date,
                    split: WeeklySplit | None, first_day: date, exclude_ids: Collection[str] = ()) -> WeekRules:
    """The week rules' inputs for `origin`'s plan week, with the plan's `split` (the caller has it or reads it) and
    `first_day` (a mid-week start's short week 1 holds its own share).
    `exclude_ids` leaves held runs out of both weeks (a practice night's missed run, not saved missed yet, which the
    check adds back as moved)."""
    monday = plan_week_start(start, origin)
    first = (monday - timedelta(days=RULE_REACH_DAYS)).isoformat()
    last = (monday + timedelta(days=6 + RULE_REACH_DAYS)).isoformat()
    held = [row for row in read_held_workouts(database, user_id, first, last) if row["id"] not in exclude_ids]
    return WeekRules(start, held, read_strength_days(database, user_id, plan_id, first, last), split,
                     first_week_split(split, first_day) if split else None)
