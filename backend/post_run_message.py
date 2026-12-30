"""The Today screen's post-run line (the "Nice work" card): two plain-code sentences from saved data.

Sentence one gives her real distance, time and pace (in her units) and how the minutes compared with
the plan; sentence two leads in with her rating, if she gave one, and names the next session. No
database, COROS or Claude: the same inputs always give the same line. It takes only the rating
choice, never the feedback note (notes may hold health details).
"""

from datetime import date, timedelta

from backend.activity_history import format_clock, format_distance, format_pace
from backend.planned_workouts import COMPLETE_SHARE, planned_minutes

LONGER_SHARE = 1.1  # past this share of the planned minutes, nudge her to hold back (conservative coaching)

_EFFORT_LEAD_INS = {
    "very_light": "It felt very light, a good sign: ",
    "light": "It felt light, a good sign: ",
    "moderate": "Moderate is where you want to be: ",
    "hard": "It felt hard, so rest up well: ",
    "max_effort": "That was a max effort, so rest up well: ",
}


def _how_it_went(run: dict, units: str) -> str:
    seconds, km = run["actual_duration_seconds"], run["actual_distance_km"]
    if not seconds:  # nothing to compare with the plan
        return f"{format_distance(km, units) if km else run['title']} saved from your watch."
    if km:
        numbers = f"{format_distance(km, units)} in {format_clock(seconds)} at {format_pace(seconds, km, units)} /{units}"
    else:  # e.g. an indoor run
        numbers = f"{format_clock(seconds)} on the clock"
    planned = planned_minutes(run)
    if not planned:
        return f"{numbers}, done as planned."
    share = seconds / 60 / planned
    if share < COMPLETE_SHARE:
        return f"{numbers}: {round(seconds / 60)} of the {round(planned)} minutes planned, and every one still counts."
    if share > LONGER_SHARE:
        return (f"{numbers}, a bit past the {round(planned)} minutes planned,"
                " so keep the extra for days you feel fresh.")
    if round(seconds / 60) < round(planned):  # done in full for the nightly check, but not the full minutes
        return (f"{numbers}: {round(seconds / 60)} of the {round(planned)} minutes as planned,"
                " close enough to count in full.")
    return f"{numbers}, the full {round(planned)} minutes as planned."


def _whats_next(next_run: dict | None, today: date) -> str:
    if next_run is None:
        return "that's the last session in your plan for now."
    day = date.fromisoformat(next_run["date"])
    if day == today + timedelta(days=1):
        return f"{next_run['title']} is tomorrow."
    when = f"{day:%A}" if day - today <= timedelta(days=6) else f"{day:%A} {day.day} {day:%b}"
    return f"rest tomorrow, then {next_run['title']} on {when}."


def post_run_message(run: dict, effort_rating: str | None, next_run: dict | None, units: str, today: date) -> str:
    """The line for today's done `run` (a `read_plan_workouts` row), with her five-step rating
    (`workout_feedback.EFFORT_RATINGS` or None), the next planned session ({date, title, minutes} or None) and her
    units ('km' or 'mi')."""
    lead_in = _EFFORT_LEAD_INS.get(effort_rating, "")
    next_part = _whats_next(next_run, today)
    if not lead_in:
        next_part = next_part[0].upper() + next_part[1:]
    return f"{_how_it_went(run, units)} {lead_in}{next_part}"
