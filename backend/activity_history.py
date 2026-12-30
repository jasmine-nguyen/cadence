"""The Activities history: the user's done workouts, formatted for the app's list and run pages.

Reads saved workouts only (the nightly check writes them), never COROS. Rows match the app's
`Activity` type (`src/state/types.ts`). Moving time is COROS's total duration. Distances and
paces are in her units ('km' or 'mi'); `totalKm` stays km for older app builds. A missing start
time shows the date alone; a missing distance, pace or heart rate shows "–". A walk or hike saved from the watch
(type `walk`) is listed as a walk and left out of the totals; a walk-run plan session is a run. Only a run's page
carries her note, whether she said something hurts (both to reopen her feedback) and its splits: per km as saved, or re-cut per mile (even pace assumed inside each saved km).
Each shows that split's pace per unit, with a bar as wide as its pace over the slowest split's
pace; a split under one unit (the last one) is labelled by its distance (".04").
"""

import json
from datetime import date, datetime

from backend.db import Database
from backend.distance_units import in_units
from backend.planned_workouts import RUNS_AND_WALKS_SQL
from backend.run_splits import KM_PER_MILE, cut_into_splits
from backend.workout_feedback import NEAREST_FELT

MISSING = "–"

_DONE_SQL = (
    "SELECT w.id, w.title, w.type, w.scheduled_date, w.actual_started_at, w.actual_duration_seconds,"
    " w.actual_distance_km, w.actual_avg_hr, w.actual_splits_json, w.effort_rating, f.note, f.hurts_at"
    " FROM workouts w LEFT JOIN feedback f ON f.workout_id = w.id"
    f" WHERE w.user_id = ? AND w.status = 'completed' AND w.{RUNS_AND_WALKS_SQL}"
)


def format_clock(seconds: int) -> str:
    """m:ss, or h:mm:ss from an hour up."""
    hours, rest = divmod(round(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _hours_minutes(seconds: int) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}:{minutes:02d}"


def format_pace(seconds, km, units: str) -> str:
    """m:ss per km or mile, or "–" without a time or distance."""
    if not seconds or not km:
        return MISSING
    return format_clock(seconds / in_units(km, units))


def format_distance(km, units: str) -> str:
    """"5.02 km" or "3.12 mi", or "–" without a distance."""
    return f"{in_units(km, units):.2f} {units}" if km is not None else MISSING


def _when(row) -> date | datetime:
    started_at = row["actual_started_at"]
    return datetime.fromisoformat(started_at) if started_at else date.fromisoformat(row["scheduled_date"])


def _date_label(when: date | datetime) -> str:
    """"Wed 15 Jul · 6:12pm", or "Wed 15 Jul" without a start time."""
    day = f"{when:%a} {when.day} {when:%b}"
    if not isinstance(when, datetime):
        return day
    return f"{day} · {when.hour % 12 or 12}:{when.minute:02d}{'am' if when.hour < 12 else 'pm'}"


def _splits(splits_json, units: str) -> list[dict]:
    """The saved [{"km", "seconds"}] splits as the app's `Split` bars, per km or re-cut per mile."""
    pieces = [(s["km"], s["seconds"]) for s in json.loads(splits_json or "[]") if s.get("km") and s.get("seconds")]
    if units == "mi":
        pieces = cut_into_splits(pieces, KM_PER_MILE)
    # A leftover that reads ".00" in her units (a few metres past a whole mile) isn't a split.
    pieces = [(km, seconds) for km, seconds in pieces if round(in_units(km, units), 2) > 0]
    lengths = [in_units(km, units) for km, _ in pieces]
    paces = [seconds / length for (_, seconds), length in zip(pieces, lengths)]
    return [
        {
            # Capped at ".99": a split just short of a whole unit would otherwise read "1.00".
            "label": f"{min(length, 0.99):.2f}".lstrip("0") if length < 1 - 1e-9 else str(number),
            "ratio": round(pace / max(paces), 3),
            "time": format_clock(pace),
            "partial": length < 1 - 1e-9,
        }
        for number, (length, pace) in enumerate(zip(lengths, paces), start=1)
    ]


def _activity(row, units: str, with_splits: bool = False) -> dict:
    seconds, km, hr = row["actual_duration_seconds"], row["actual_distance_km"], row["actual_avg_hr"]
    activity = {
        "id": row["id"],
        "title": row["title"],
        "type": row["type"],  # `run` or `walk`: a walk-run plan session is a run
        "dateLabel": _date_label(_when(row)),
        "distance": format_distance(km, units),
        "movingTime": format_clock(seconds) if seconds is not None else MISSING,
        "avgPace": format_pace(seconds, km, units),
        "avgHr": str(hr) if hr is not None else MISSING,
        "splits": _splits(row["actual_splits_json"], units) if with_splits else [],
    }
    if row["effort_rating"]:  # older apps read the nearest old rating
        activity["effortRating"] = row["effort_rating"]
        activity["felt"] = NEAREST_FELT[row["effort_rating"]]
    return activity


def list_activities(database: Database, user_id: str, units: str) -> dict:
    """Totals and the done workouts grouped by month, newest first, in `units` ('km' or 'mi')."""
    rows = database.execute(
        _DONE_SQL + " ORDER BY COALESCE(w.actual_started_at, w.scheduled_date) DESC, w.id", (user_id,)
    )
    months: list[dict] = []
    for row in rows:
        label = f"{_when(row):%B %Y}"
        if not months or months[-1]["label"] != label:
            months.append({"label": label, "activities": []})
        months[-1]["activities"].append(_activity(row, units))
    runs = [r for r in rows if r["type"] == "run"]
    total_km = sum(r["actual_distance_km"] or 0 for r in runs)
    total_s = sum(r["actual_duration_seconds"] or 0 for r in runs)
    return {
        "units": units,
        "summary": {
            "runs": len(runs),
            "totalKm": f"{total_km:.1f}",
            "totalDistance": f"{in_units(total_km, units):.1f}",
            "movingTime": _hours_minutes(total_s),
        },
        "months": months,
    }


def get_activity(database: Database, user_id: str, workout_id: str, units: str) -> dict | None:
    """One done workout of the user's in `units` ('km' or 'mi'), or None."""
    rows = database.execute(_DONE_SQL + " AND w.id = ?", (user_id, workout_id))
    if not rows:
        return None
    [row] = rows
    return {**_activity(row, units, with_splits=True), "units": units, "note": row["note"],
            "hurts": row["hurts_at"] is not None}
