"""The week's run / strength / rest split, stored with each plan.

`plans.days_per_week` is run days and `plans.strength_days_per_week` is strength days; the rest
are rest days. The app's matching rules are in `src/state/weeklySplit.ts`: change both together.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from backend.db import Database
from backend.planned_workouts import read_current_plan

MAX_TRAINING_DAYS = 6  # at least one rest day
# More than 4 run days can't avoid three runs in a row week after week, which the reply checks refuse.
MAX_RUN_DAYS = 4
# A strength session's length in minutes, picked in onboarding (`STRENGTH_SESSION_MINUTES` in the app's
# weeklySplit.ts too). Plans made before the choice count as the default (the migration's column default).
STRENGTH_SESSION_MINUTES = (20, 30, 45)
DEFAULT_STRENGTH_SESSION_MINUTES = 30
# What she wants from strength (`plans.strength_goal`; `STRENGTH_GOALS` in the app's strengthGoal.ts too): support her
# running, or tone (some muscle, no bulk: fewer sets a muscle). Plans made before the choice count as the default.
STRENGTH_GOALS = ("running", "tone")
DEFAULT_STRENGTH_GOAL = "running"


class WeeklySplitError(ValueError):
    """A week that can't work. The message holds only numbers, never secrets."""


@dataclass(frozen=True)
class WeeklySplit:
    run_days: int
    strength_days: int

    @property
    def rest_days(self) -> int:
        return 7 - self.run_days - self.strength_days

    def describe(self) -> str:
        """e.g. `4 run, 0 strength, 3 rest`, as the tools print it."""
        return f"{self.run_days} run, {self.strength_days} strength, {self.rest_days} rest"


def is_session_minutes(value) -> bool:
    """Whether `value` is one of `STRENGTH_SESSION_MINUTES` (a whole number: never a bool, float or text)."""
    return _is_int(value) and value in STRENGTH_SESSION_MINUTES


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_weekly_split(run_days, strength_days) -> WeeklySplit:
    """The split, or WeeklySplitError naming every problem at once."""
    problems = []
    if not _is_int(run_days) or not 1 <= run_days <= MAX_RUN_DAYS:
        problems.append(f"run days must be 1–{MAX_RUN_DAYS} (got {run_days!r})")
    if not _is_int(strength_days) or not 0 <= strength_days <= MAX_TRAINING_DAYS - 1:
        problems.append(f"strength days must be 0–{MAX_TRAINING_DAYS - 1} (got {strength_days!r})")
    if _is_int(run_days) and _is_int(strength_days) and run_days + strength_days > MAX_TRAINING_DAYS:
        problems.append(f"run + strength days must leave a rest day (got {run_days + strength_days})")
    if problems:
        raise WeeklySplitError("weekly split: " + "; ".join(problems))
    return WeeklySplit(run_days=run_days, strength_days=strength_days)


def days_in_first_week(first_day: date) -> int:
    """How many days of week 1 (Monday to Sunday) are hers from `first_day`: 7 from a Monday, 1 from a Sunday."""
    return 7 - first_day.weekday()


def plan_monday(first_day: date) -> date:
    """Week 1's Monday (`plans.start_date`): plan weeks always run Monday to Sunday."""
    return first_day - timedelta(days=first_day.weekday())


def first_week_split(split: WeeklySplit, first_day: date) -> WeeklySplit:
    """Week 1's split for a plan starting on `first_day`: a short week (`days_in_first_week`) gets runs and strength
    scaled to its days (at least one run), then trimmed (strength first) so a rest day is left once there are 2 or
    more days. A Monday start (a full week) keeps `split`."""
    days = days_in_first_week(first_day)
    if days >= 7:
        return split
    runs = min(split.run_days, max(1, round(split.run_days * days / 7)))
    strength = split.strength_days * days // 7
    room = max(days - 1, 1)
    strength = max(0, min(strength, room - runs))
    runs = max(1, min(runs, room - strength))
    return WeeklySplit(run_days=runs, strength_days=strength)


def read_weekly_split(database: Database, user_id: str) -> WeeklySplit | None:
    """The current (active or paused) plan's split, None without one. Raises WeeklySplitError if it's bad."""
    plan = read_current_plan(database, user_id)
    if not plan:
        return None
    return check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"])
