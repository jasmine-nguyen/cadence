"""One sample ask per coach task (`workout_planners.COACH_TASKS`' names), for tests that run every task."""

from tests.support.plan_goals import sample_goal
from tests.support.plan_replies import sample_situation
from tests.support.strength_replies import strength_request

PACE_CHANGE = {"replan_from": "2026-11-30", "first_week": 3, "progression": {"name": "habit", "max_run_min": 40},
               "this_week": {"week_total_run_min": 120}, "allowed_goal_shift_days": [0, 7, 14]}

TASK_ASKS = {
    "new_plan": lambda planner: planner.generate_plan(sample_goal()),
    "nightly_review": lambda planner: planner.adjust_plan(sample_situation()),
    "check_in": lambda planner: planner.check_in(sample_situation()),
    "pace_change": lambda planner: planner.change_pace(PACE_CHANGE),
    "strength_workout": lambda planner: planner.generate_strength_workout(strength_request()),
}
