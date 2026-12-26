"""A sample new-plan goal (what `goal_from_inputs` returns; `build_plan_request` sends it without the strength
session length), for the planner and plan generation tests, and the app's onboarding answers that start a plan
build."""

from backend.weekly_split import DEFAULT_STRENGTH_SESSION_MINUTES

# The app's onboarding answers as it sends them to start a plan build.
ONBOARDING_BODY = {
    "profile": {"age": 34, "weightKg": 61.5, "heightCm": 165, "sex": "female"},
    "background": {"ability": "getting-back", "runsPerWeekNow": 2, "injuries": ["knee"]},
    "goal": {"type": "5k", "runDays": 4, "strengthDays": 0},
}


def onboarding_body(**goal_changes) -> dict:
    """ONBOARDING_BODY with these `goal` answers changed or added."""
    return {**ONBOARDING_BODY, "goal": {**ONBOARDING_BODY["goal"], **goal_changes}}


# The same answers with 2 strength days a week (strength days need a Speediance login).
ONBOARDING_BODY_WITH_STRENGTH = onboarding_body(strengthDays=2)


def sample_goal(**overrides) -> dict:
    """Run 5K continuously: 10 weeks from Monday 23 Nov 2026, 4 run days, no strength. Starts on its Monday (a full
    week 1) unless `first_day`/`first_week_split` are given."""
    goal = {
        "goal_type": "5k", "start_date": "2026-11-23", "target_date": "2027-01-31", "weeks_total": 10,
        "run_days": 4, "strength_days": 0, "ability": "getting-back", "runs_per_week_now": 2, "injuries": [],
        "strength_session_minutes": DEFAULT_STRENGTH_SESSION_MINUTES,
        "strength_goal": "running",
        "progression": "balanced", "max_run_min": None,
    }
    goal = {**goal, **overrides}
    return {"first_day": goal["start_date"],
            "first_week_split": {"run_days": goal["run_days"], "strength_days": goal["strength_days"]}, **goal}
