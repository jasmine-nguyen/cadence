"""A sample suggested week, shaped like Claude's reply, for the planner and week suggestion tests."""

from datetime import date, timedelta

from backend.weekly_split import WeeklySplit

TODAY = date(2026, 10, 2)
PLAN_DATES = [(TODAY + timedelta(days=i)).isoformat() for i in range(1, 8)]  # 3..9 Oct


def sample_split():
    """Jas's split, which `sample_week()` follows: 4 run days, no strength."""
    return WeeklySplit(run_days=4, strength_days=0)


def _day(d, kind, title):
    return {
        "date": d,
        "session_type": kind,
        "title": title,
        "duration_min": 0 if kind == "rest" else 30,
        "hr_target": "below 140 bpm" if kind.endswith("run") else "",
        "reason": f"{title} keeps the load gentle",
    }


def week_of(*days, dates=PLAN_DATES):
    """A suggested week for `dates` from (session_type, title) pairs, one per day."""
    return {
        "days": [_day(d, kind, title) for d, (kind, title) in zip(dates, days)],
        "rationale": "Sleep-HRV is 48 against a baseline of 52 and recent weekly running is 55 min, so hold steady.",
    }


def sample_week(dates=PLAN_DATES):
    """Four runs with rest between: fits `sample_split()`."""
    pattern = ["walk_run", "rest", "easy_run", "rest", "walk_run", "rest", "long_easy_run"]
    return week_of(*[(kind, kind.replace("_", " ").capitalize()) for kind in pattern], dates=dates)


def week_with(index, **changes):
    """The sample week with one day changed."""
    week = sample_week()
    week["days"][index] = dict(week["days"][index], **changes)
    return week
