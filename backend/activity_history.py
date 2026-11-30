"""The Activities history: the user's done workouts, formatted for the app's list and run pages.

Reads saved workouts only (the nightly check writes them), never COROS. Rows match the app's
`Activity` type (`src/state/types.ts`). Moving time is COROS's total duration. A missing start
time shows the date alone; a missing distance, pace or heart rate shows "–". Only a run's page
carries its per-km splits: each shows that split's pace per km, with a bar as wide as its pace over
the slowest split's pace; a split under 1 km (the last one) is labelled by its distance (".04").
"""

import json
from datetime import date, datetime

from backend.db import Database

MISSING = "–"

_DONE_SQL = (
    "SELECT w.id, w.title, w.type, w.scheduled_date, w.actual_started_at, w.actual_duration_s,"
    " w.actual_distance_km, w.actual_avg_hr, w.actual_splits_json, f.felt"
    " FROM workouts w LEFT JOIN feedback f ON f.workout_id = w.id"
    " WHERE w.user_id = ? AND w.status = 'done'"
)


def _clock(seconds: int) -> str:
    """m:ss, or h:mm:ss from an hour up."""
    hours, rest = divmod(round(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _hours_minutes(seconds: int) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}:{minutes:02d}"


def _pace(seconds, km) -> str:
    """m:ss per km, or "–" without a time or distance."""
    if not seconds or not km:
        return MISSING
    return _clock(seconds / km)


def _when(row) -> date | datetime:
    started_at = row["actual_started_at"]
    return datetime.fromisoformat(started_at) if started_at else date.fromisoformat(row["scheduled_date"])


def _date_label(when: date | datetime) -> str:
    """"Wed 15 Jul · 6:12pm", or "Wed 15 Jul" without a start time."""
    day = f"{when:%a} {when.day} {when:%b}"
    if not isinstance(when, datetime):
        return day
    return f"{day} · {when.hour % 12 or 12}:{when.minute:02d}{'am' if when.hour < 12 else 'pm'}"


def _splits(splits_json) -> list[dict]:
    """The saved [{"km", "seconds"}] splits as the app's `Split` bars."""
    saved = [s for s in json.loads(splits_json or "[]") if s.get("km") and s.get("seconds")]
    paces = [s["seconds"] / s["km"] for s in saved]
    return [
        {
            "label": f"{s['km']:.2f}".lstrip("0") if s["km"] < 1 else str(number),
            "ratio": round(pace / max(paces), 3),
            "time": _clock(pace),
            "partial": s["km"] < 1,
        }
        for number, (s, pace) in enumerate(zip(saved, paces), start=1)
    ]


def _activity(row, with_splits: bool = False) -> dict:
    seconds, km, hr = row["actual_duration_s"], row["actual_distance_km"], row["actual_avg_hr"]
    activity = {
        "id": row["id"],
        "title": row["title"],
        "type": "walk" if row["type"] == "walk" else "run",
        "dateLabel": _date_label(_when(row)),
        "distance": f"{km:.2f} km" if km is not None else MISSING,
        "movingTime": _clock(seconds) if seconds is not None else MISSING,
        "avgPace": _pace(seconds, km),
        "avgHr": str(hr) if hr is not None else MISSING,
        "splits": _splits(row["actual_splits_json"]) if with_splits else [],
    }
    if row["felt"]:
        activity["felt"] = row["felt"]
    return activity


def list_activities(database: Database, user_id: str) -> dict:
    """Totals and the done workouts grouped by month, newest first."""
    rows = database.execute(
        _DONE_SQL + " ORDER BY COALESCE(w.actual_started_at, w.scheduled_date) DESC, w.id", (user_id,)
    )
    months: list[dict] = []
    for row in rows:
        label = f"{_when(row):%B %Y}"
        if not months or months[-1]["label"] != label:
            months.append({"label": label, "activities": []})
        months[-1]["activities"].append(_activity(row))
    total_km = sum(r["actual_distance_km"] or 0 for r in rows)
    total_s = sum(r["actual_duration_s"] or 0 for r in rows)
    return {
        "summary": {"runs": len(rows), "totalKm": f"{total_km:.1f}", "movingTime": _hours_minutes(total_s)},
        "months": months,
    }


def get_activity(database: Database, user_id: str, workout_id: str) -> dict | None:
    """One done workout of the user's, or None."""
    rows = database.execute(_DONE_SQL + " AND w.id = ?", (user_id, workout_id))
    return _activity(rows[0], with_splits=True) if rows else None
