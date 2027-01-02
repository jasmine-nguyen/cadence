"""Valid planner replies shaped like Claude's, for the plan validation, generation and adjustment tests.

`sample_plan()` is a whole 10-week plan for `sample_goal()` that passes every check; the helpers break one
thing at a time. `sample_situation()` / `sample_adjustment()` are one night and a decision that passes.
"""

import copy
from datetime import date, timedelta

START = date(2026, 11, 23)  # sample_goal()'s start_date, a Monday
RUN_OFFSETS = (0, 2, 4, 6)  # Mon, Wed, Fri, Sun
# Run minutes of each run, per week: rising within every pace's limits, with deloads (the weeks that drop) in weeks 4 and 8.
RUN_MINUTES = (10, 12, 14, 11, 16, 17, 18, 14, 19, 20)
# A Go gently plan's run minutes: at most +10% a week, deloads in weeks 3, 6 and 9. The other is the same plan with +15%
# in week 2 (80 → 92 running minutes), which only Go gently refuses.
HABIT_RUN_MINUTES = (20, 21, 16, 22, 23, 18, 24, 25, 20, 25)
FIFTEEN_PERCENT_IN_WEEK_2 = (20, 23, 18, 23, 23, 18, 24, 25, 20, 25)
PHASES = ("walk_run", "walk_run", "build", "build", "build", "build", "intervals", "build", "build", "goal")
INTERVAL_WEEK = 7


def _walk(seconds):
    return {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": seconds}]}


def _workout(day, week, session_type, title, run_s, blocks):
    return {
        "date": day.isoformat(), "week": week, "session_type": session_type, "title": title,
        "duration_min": (run_s + 600) // 60, "hr_target": "below 140 bpm", "blocks": blocks,
        "why_today": "Builds the habit gently.",
    }


def _run_workout(day, week, session_type, run_min):
    run_s = round(run_min * 60)  # whole seconds, so a part-minute run (33.4) stays a valid reply
    if session_type == "intervals":
        middle = {"repeat": 4, "steps": [{"kind": "run", "effort": "hard", "duration_s": run_s // 4},
                                         {"kind": "walk", "effort": "easy", "duration_s": 120}]}
        title = "Intervals"
    else:
        middle = {"repeat": 1, "steps": [{"kind": "run", "effort": "easy", "duration_s": run_s}]}
        title = "Long easy run" if session_type == "long_easy_run" else "Easy run"
    return _workout(day, week, session_type, title, run_s, [_walk(300), middle, _walk(300)])


def easy_run_workout(day: date, week: int, run_min: float) -> dict:
    """One planner easy run (a 5-min walk either side, so `run_min + 10` minutes in all), as in a new plan."""
    return _run_workout(day, week, "easy_run", run_min)


# A pace change on Wed 25 Nov, in week 2 of a plan from Mon 16 Nov: the re-plan starts Mon 30 Nov, week 3.
PACE_REPLAN_FROM = date(2026, 11, 30)


def run_days(monday: date) -> list[str]:
    """The week's run days from `monday` (ISO): Mon, Wed, Fri and Sun."""
    return [(monday + timedelta(days=offset)).isoformat() for offset in RUN_OFFSETS]


def pace_change_reply(run_min=(25, 25), shift=0, drop=()) -> dict:
    """A pace change's coach reply: weeks from 3 (plus the `shift` days' weeks, like the last), 4 easy runs a week of
    `run_min[i]` running minutes each (walks: 10 more), named "Gentle week N", without the dates in `drop`."""
    run_min = tuple(run_min) + (run_min[-1],) * (shift // 7)
    mondays = [PACE_REPLAN_FROM + timedelta(weeks=index) for index in range(len(run_min))]
    workouts = [easy_run_workout(date.fromisoformat(day), index + 3, minutes)
                for index, (monday, minutes) in enumerate(zip(mondays, run_min)) for day in run_days(monday)
                if day not in drop]
    weeks = [{"week": index + 3, "title": f"Gentle week {index + 3}", "phase": "build", "deload": False,
              "weekly_run_min": round(minutes * 4), "focus": "Settle into the habit"}
             for index, minutes in enumerate(run_min)]
    return {"weeks": weeks, "workouts": workouts, "goal_shift_days": shift, "summary": "Gentler weeks from Monday."}


def walk_run_workout(day: date, week: int, total_min: int, run_min: int) -> dict:
    """A planner walk-run of `total_min` with `run_min` running: a 5-min walk either side and `run_min` × (1 min run,
    an even walk), so the running minutes are `run_min` and the rest are walks."""
    walk_s = (total_min - 10 - run_min) * 60 // run_min
    blocks = [_walk(300), {"repeat": run_min, "steps": [{"kind": "run", "effort": "easy", "duration_s": 60},
                                                        {"kind": "walk", "effort": "easy", "duration_s": walk_s}]},
              _walk(300)]
    return dict(_workout(day, week, "walk_run", f"Walk-run {total_min} min", run_min * 60, blocks),
                duration_min=total_min)


def sample_plan(run_minutes=RUN_MINUTES) -> dict:
    """A valid 10-week plan: 4 runs a week, a deload in each week that drops, one interval session in week 7."""
    weeks, workouts = [], []
    for index, minutes in enumerate(run_minutes):
        week = index + 1
        weeks.append({"week": week, "title": f"Week {week} build", "phase": PHASES[index], "deload": index > 0 and minutes < run_minutes[index - 1],
                      "weekly_run_min": minutes * len(RUN_OFFSETS), "focus": "Steady build"})
        for offset in RUN_OFFSETS:
            session_type = {0: "easy_run", 2: "easy_run", 4: "easy_run", 6: "long_easy_run"}[offset]
            if week == INTERVAL_WEEK and offset == 2:
                session_type = "intervals"
            day = START + timedelta(days=index * 7 + offset)
            workouts.append(_run_workout(day, week, session_type, minutes))
    return {"weeks_total": len(run_minutes), "weeks": weeks, "workouts": workouts,
            "rationale": "Ten weeks from two runs a week: rise slowly, deload in weeks 4 and 8."}


def plan_without_week_field(index, field: str) -> dict:
    """The sample plan with one field left out of one entry of `weeks`."""
    plan = sample_plan()
    del plan["weeks"][index][field]
    return plan


def plan_with_workout(index, **changes) -> dict:
    """The sample plan with one workout changed."""
    plan = sample_plan()
    return plan_with_workouts(RUN_MINUTES, {index: dict(plan["workouts"][index], **changes)})


def plan_with_workouts(run_minutes, replacements: dict) -> dict:
    """The sample plan at `run_minutes` with workouts replaced, by index in `workouts`."""
    plan = sample_plan(run_minutes=run_minutes)
    for index, workout in replacements.items():
        plan["workouts"][index] = workout
    return plan


def plan_with_strength(day: str, title: str) -> dict:
    """The sample plan with a strength workout added on `day`, kept in date order."""
    plan = sample_plan()
    week = (date.fromisoformat(day) - START).days // 7 + 1
    plan["workouts"].append(_workout(date.fromisoformat(day), week, "strength", title, 0, []))
    plan["workouts"].sort(key=lambda workout: workout["date"])
    return plan


def plan_with(**changes) -> dict:
    """The sample plan with top-level fields changed."""
    return dict(sample_plan(), **changes)


def plan_without(field: str) -> dict:
    plan = sample_plan()
    del plan[field]
    return plan


def sample_situation() -> dict:
    """Tuesday 24 Nov: today's easy run was missed, one easy run left in the coming week (30 min, all running)."""
    return {
        "today": "2026-11-24", "is_sunday": False,
        "today_outcomes": [{"workout_id": "w-1", "date": "2026-11-24", "status": "missed", "title": "Easy run",
                            "session_type": "easy_run", "duration_min": 30, "run_min": 30, "actual_min": None}],
        "upcoming": [{"workout_id": "w-2", "date": "2026-11-26", "week": 1, "session_type": "easy",
                      "title": "Easy run", "duration_min": 30, "run_min": 30}],
        "recovery": {"poor": False, "signs": [], "easy_days": 3}, "life_events": [], "unplanned_runs": [],
        "weekly_split": {"run_days": 4, "strength_days": 0}, "later_in_plan_week": [], "skipped_runs": [],
    }


def sample_adjustment(*changes, no_change=False) -> dict:
    """An adjustment for `sample_situation()`; with no changes given, today's missed run moves to tomorrow."""
    if not changes and not no_change:
        changes = (change("move", workout_id="w-1", from_date="2026-11-24", date="2026-11-25"),)
    return {"no_change": no_change, "changes": list(changes), "summary": "Moved the missed easy run to tomorrow."}


def change(action, workout_id="", from_date="", date="", workout=None, kind="missed") -> dict:
    return {"action": action, "kind": kind, "workout_id": workout_id, "from_date": from_date, "date": date,
            "workout": copy.deepcopy(workout), "reason": "Shifted from yesterday — no stress, the week still works."}
