"""Today's offer to ease the plan: shown when at least 2 of her last 3 rated runs on this plan felt hard, and
quieted by a dismissal (or a hold or a started pace change) until 2 more hard ratings come in.

Plain code, no Claude (ADR-009). Reads ratings only, never the feedback note, and never logs them or the counts.
No COROS or Claude imports, so the app server's cold start stays light.
"""

from datetime import date, datetime

from backend.db import Database
from backend.plan_overview import last_plan_day
from backend.planned_workouts import next_plan_week_start
from backend.workout_feedback import count_hard_ratings, read_latest_ratings

RATINGS_LOOKED_AT = 3
HARD_TO_OFFER = 2  # 2 of 2 counts too: coaching leans towards holding back
HARD_TO_RETURN = 2  # more hard ratings since the dismissal before it shows again


def ease_offer_due(database: Database, user_id: str, plan: dict, today: date) -> bool:
    """Whether Today offers to ease `plan` (from `read_current_plan`) on her local `today`: an active, started plan
    with a later plan week to hold, and enough hard ratings since its start and since her last dismissal."""
    if plan["status"] != "active":
        return False
    start = date.fromisoformat(plan["start_date"])
    if today < start:
        return False
    # The same last day as hold_week's `plan_last_day(..., last_run_day)` (both read `last_run_day_sql`), so the
    # card only shows when a hold is possible.
    if next_plan_week_start(start, today) > last_plan_day(database, plan):
        return False
    ratings = read_latest_ratings(database, user_id, plan["start_date"], today.isoformat(), RATINGS_LOOKED_AT)
    if ratings.count("hard") < HARD_TO_OFFER:
        return False
    dismissed = database.execute("SELECT hard_ratings FROM ease_offer_dismissals WHERE user_id = ?", (user_id,))
    return not dismissed or count_hard_ratings(database, user_id) >= dismissed[0]["hard_ratings"] + HARD_TO_RETURN


def dismiss_ease_offer(database: Database, user_id: str, now: datetime) -> None:
    """Hide the offer until 2 more hard ratings come in (a dismissal, a hold or a started pace change). Safe to repeat."""
    database.execute(
        "INSERT INTO ease_offer_dismissals (user_id, hard_ratings, dismissed_at) VALUES (?, ?, ?)"
        " ON CONFLICT(user_id) DO UPDATE SET hard_ratings = excluded.hard_ratings,"
        " dismissed_at = excluded.dismissed_at",
        (user_id, count_hard_ratings(database, user_id), now.isoformat()),
    )
