"""A sample suggested week, shaped like Claude's reply, for the planner and week suggestion tests."""

from datetime import date, timedelta

TODAY = date(2026, 10, 2)
PLAN_DATES = [(TODAY + timedelta(days=i)).isoformat() for i in range(1, 8)]  # 3..9 Oct


def sample_week(dates=PLAN_DATES):
    pattern = ["walk_run", "rest", "easy_run", "rest", "walk_run", "rest", "long_easy_run"]
    return {
        "days": [
            {
                "date": d,
                "session_type": kind,
                "duration_min": 0 if kind == "rest" else 30,
                "hr_target": "" if kind == "rest" else "below 140 bpm",
                "reason": f"{kind} keeps the load gentle",
            }
            for d, kind in zip(dates, pattern)
        ],
        "rationale": "Sleep-HRV is 48 against a baseline of 52 and recent weekly running is 55 min, so hold steady.",
    }


def week_with(index, **changes):
    """The sample week with one day changed."""
    week = sample_week()
    week["days"][index] = dict(week["days"][index], **changes)
    return week
