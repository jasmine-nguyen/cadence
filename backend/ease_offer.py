"""Today's offer to ease the plan: shown when at least 2 of her last 3 rated runs on this plan felt Hard or Max Effort, and
quieted by a dismissal (or a hold or a started pace change) until 2 more hard ratings come in.

Plain code, no Claude (ADR-009). Reads ratings only, never the feedback note, and never logs them or the counts.
No COROS or Claude imports, so the app server's cold start stays light.
"""

import sys
from datetime import date, datetime

from backend.db import Database
from backend.hold_week import hold_refusal
from backend.planned_workouts import RUNS_TABLE, sql_values
from backend.workout_feedback import HARD_EFFORT_RATINGS

RATINGS_LOOKED_AT = 3
HARD_TO_OFFER = 2  # 2 of 2 counts too: coaching leans towards holding back
HARD_TO_RETURN = 2  # more hard ratings since the dismissal before it shows again

# Her hard ratings (Hard and Max Effort), ever: what a dismissal saves and the offer compares against. Read from the
# workouts_by_user_effort index alone: a rating is only saved on a done run (`save_feedback`, or the nightly and hourly
# watch import, `watch_effort_ratings`), and a done run is
# never replaced (only planned ones are). A dismissal saved before the five-step rating counted `feedback.felt =
# 'hard'`; migration 0040 made each of those Hard, so its stored count still compares.
_HARD_IN = sql_values(HARD_EFFORT_RATINGS)
_HARD_RATINGS_SQL = f"SELECT COUNT(*) FROM workouts WHERE user_id = ? AND effort_rating IN ({_HARD_IN})"


def ease_offer_due(database: Database, user_id: str, plan: dict, today: date, last_day: date) -> bool:
    """Whether Today offers to ease her active `plan` (from `read_current_plan`) on her local `today`: only when next
    plan week could be held (`last_day` is the plan's last day, `plan_overview.last_day_of_weeks`), with enough hard ratings
    since its start and since her last dismissal. One database read."""
    if hold_refusal(date.fromisoformat(plan["start_date"]), today, last_day):
        return False
    [row] = database.execute(
        f"SELECT (SELECT COUNT(*) FROM (SELECT w.effort_rating FROM {RUNS_TABLE} w"
        " WHERE w.user_id = ? AND w.effort_rating IS NOT NULL AND w.status = 'completed'"
        " AND w.scheduled_date BETWEEN ? AND ?"
        f" ORDER BY w.scheduled_date DESC, w.actual_started_at DESC, w.id DESC LIMIT ?) WHERE effort_rating IN ({_HARD_IN}))"
        " AS recent_hard,"
        " (SELECT hard_ratings FROM ease_offer_dismissals WHERE user_id = ?) AS dismissed_hard,"
        f" ({_HARD_RATINGS_SQL}) AS hard_total",
        (user_id, plan["first_day"], today.isoformat(), RATINGS_LOOKED_AT, user_id, user_id),
    )
    if row["recent_hard"] < HARD_TO_OFFER:
        return False
    return row["dismissed_hard"] is None or row["hard_total"] >= row["dismissed_hard"] + HARD_TO_RETURN


def dismiss_ease_offer(database: Database, user_id: str, now: datetime) -> None:
    """Hide the offer until 2 more hard ratings come in. Safe to repeat."""
    database.execute(
        f"INSERT INTO ease_offer_dismissals (user_id, hard_ratings, dismissed_at) VALUES (?, ({_HARD_RATINGS_SQL}), ?)"
        " ON CONFLICT(user_id) DO UPDATE SET hard_ratings = excluded.hard_ratings,"
        " dismissed_at = excluded.dismissed_at",
        (user_id, user_id, now.isoformat()),
    )


def quiet_after_easing(database: Database, user_id: str, now: datetime) -> None:
    """She eased the plan (a hold, or a started pace change): the offer stays away until 2 more hard ratings. A
    failure here never fails the change, which is already saved: it logs the error's type only."""
    try:
        dismiss_ease_offer(database, user_id, now)
    except Exception as error:
        print(f"ease offer: couldn't save the dismissal ({type(error).__name__})", file=sys.stderr)
