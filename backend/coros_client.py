"""The COROS client: one place for COROS reads and writes.

Uses the community library coros-mcp (as a library), always through its web
login: the mobile login may log Jas's COROS phone app out.

- `CorosReader.read(today)`: the last 28 days of activities, the daily records
  (nightly sleep-HRV, its baseline and normal range, resting HR, training load) and the calendar
  plan for the coming 7 days. Never reads sleep.
- `list_activities(creds, day)`: the activities completed on a Melbourne date,
  with their COROS id, sport type and Melbourne start time (the nightly check's input).
- `CorosSession.list_activity_splits(activity_id, sport_type)`: a finished run's per-km splits,
  from the watch's automatic 1 km laps (COROS sends cm and hundredths of a second).
- `CorosSession.read_activity_laps(activity_id, sport_type)`: a finished activity's raw lap groups
  (the splits and the 5-min benchmark result are read from them).
- `CorosSession.list_linked_activity_ids(day)`: that day's Cadence entries that
  COROS tied to a finished activity (entry name → activity id), so the nightly
  check pairs runs with workouts the way COROS did.
- `list_cadence_workouts`: Cadence's own calendar entries in a date range.
- `schedule_run` / `schedule_strength_workout` / `remove_scheduled_workout`: add a
  heart-rate run or a strength workout on a day, or remove either. All only match
  workouts named with CADENCE_WORKOUT_PREFIX, so Runna's or Jas's own entries are
  never touched, and a rerun never adds a copy.
- `list_strength_exercises`: COROS's strength exercise catalogue. Each `id` is what
  goes into an exercise's `origin_id`; `name` and `overview` are COROS's text keys
  (e.g. `T1061`, `sid_strength_squats`), not display text.
- `CorosSession(creds)`: these calls sharing one sign-in (the calendar sync and
  the nightly check use one per run); the module-level functions sign in each time.

Activity names fill coros-mcp's gaps (sport type 101 is "Indoor run") and fall back
to "Workout" for any sport the library can't name.
"""

import asyncio
import os
from datetime import date, datetime, timedelta
from typing import TypedDict
from zoneinfo import ZoneInfo

from backend.run_splits import cut_into_splits

MELBOURNE = ZoneInfo("Australia/Melbourne")
CADENCE_WORKOUT_PREFIX = "Cadence · "
COROS_RUN_SPORT_TYPE = 100  # coros-mcp rejects wire id 1 for runs
COROS_STRENGTH_SPORT_TYPE = 4
COROS_HEART_RATE_TARGET = 2  # heart rate, not pace: threshold pace isn't calibrated yet
LAMBDA_HOME = "/tmp"  # the only writable folder on Lambda
HISTORY_DAYS = 28
PLAN_DAYS = 7
PAGE_SIZE = 30
MAX_PAGES = 10
# Sport types coros-mcp doesn't name; add more here as they turn up.
COROS_SPORT_NAMES_MISSING_FROM_LIBRARY = {101: "Indoor run"}
FALLBACK_SPORT_NAME = "Workout"
COROS_KM_LAP_CM = 100_000  # an activity's automatic lap length for 1 km laps
COROS_WHOLE_RUN_LAP_TYPE = -1  # the lap group holding the whole run as one lap


def _ymd(day: date) -> str:
    return day.strftime("%Y%m%d")


def _iso_from_ymd(value):
    text = str(value)
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else None


def _seconds(value, unit=1):
    """`value` seconds as a whole number of `unit`-second units (rounded), or None if it isn't a number."""
    try:
        return round(float(value) / unit)
    except (TypeError, ValueError, OverflowError):
        return None


def _minutes(seconds):
    return _seconds(seconds, 60)


def _melbourne_datetime(epoch_seconds):
    """ISO Melbourne datetime with its UTC offset, or None on bad input."""
    try:
        return datetime.fromtimestamp(int(epoch_seconds), MELBOURNE).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _melbourne_date(epoch_seconds):
    started_at = _melbourne_datetime(epoch_seconds)
    return started_at[:10] if started_at else None


def _sport_name(summary) -> str:
    sport_type = summary.sport_type
    if sport_type in COROS_SPORT_NAMES_MISSING_FROM_LIBRARY:
        return COROS_SPORT_NAMES_MISSING_FROM_LIBRARY[sport_type]
    name = summary.sport_name
    if name and name != f"Sport {sport_type}":  # coros-mcp's fallback for types it can't name
        return name
    return FALLBACK_SPORT_NAME


def _activity(summary) -> dict:
    distance = summary.distance_meters
    return {
        "date": _melbourne_date(summary.start_time),
        "sport_name": _sport_name(summary),
        "minutes": _minutes(summary.duration_seconds),
        "distance_km": round(distance / 1000, 2) if distance is not None else None,
        "avg_hr": summary.avg_hr,
        "max_hr": summary.max_hr,
        "training_load": summary.training_load,
        "name": summary.name,
    }


def _daily(record) -> dict:
    return {
        "date": _iso_from_ymd(record.date) or record.date,
        "sleep_hrv": record.avg_sleep_hrv,
        "hrv_baseline": record.baseline,
        "hrv_range": record.interval_list,  # COROS's normal range as sent (percentile bands, exact meaning unknown)
        "rhr": record.rhr,
        "training_load": record.training_load,
        "load_ratio": record.training_load_ratio,
    }


def _km_splits(lap_groups: list[dict]) -> list[dict]:
    """Per-km splits as [{"km", "seconds"}], the last one possibly shorter.

    COROS gives lap distance in cm and lap time in hundredths of a second, pauses left out. The
    watch's automatic 1 km laps are used as they are. Without them (a structured workout's
    per-step laps, or laps set in miles) the first other lap group, never the whole-run lap
    (`type` -1), is cut into km; a lap a km ends inside shares its time out by distance.
    """
    groups = [g for g in lap_groups if g.get("type") != COROS_WHOLE_RUN_LAP_TYPE]
    if not groups:
        return []
    km_groups = [g for g in groups if g.get("lapDistance") == COROS_KM_LAP_CM]
    laps = [
        (lap["distance"] / 100_000, lap["time"] / 100)
        for lap in (km_groups or groups)[0].get("lapItemList") or []
        if lap.get("distance") and lap.get("time")
    ]
    if km_groups:
        return [{"km": round(km, 2), "seconds": round(seconds)} for km, seconds in laps]
    return [{"km": round(km, 2), "seconds": round(seconds)} for km, seconds in cut_into_splits(laps, 1.0)]


class ScheduledEntry(TypedDict):
    date: str | None  # ISO date
    name: str | None
    planned_min: int | None


class StrengthExercise(TypedDict):
    id: str  # goes into a strength exercise's `origin_id`
    name: str  # COROS's text key, e.g. "T1061", not display text
    overview: str  # COROS's text key, e.g. "sid_strength_squats"


class CompletedActivity(TypedDict):
    date: str | None  # ISO date in Melbourne
    started_at: str | None  # ISO datetime in Melbourne, with its UTC offset
    sport_name: str
    minutes: int | None
    distance_km: float | None
    avg_hr: int | None
    max_hr: int | None
    training_load: int | None
    name: str | None
    activity_id: str
    sport_type: int | None
    duration_s: int | None


class CorosWriteError(Exception):
    """A COROS write didn't do what it should. Fixed messages only, never server text."""


def _import_coros_api(home: str | None = None):
    """Import coros-mcp's API with its environment set first.

    The null keyring stops its login hanging on a headless machine. It picks its
    token folder from HOME when first imported, so on Lambda HOME points at /tmp.
    """
    os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
    if home is None and os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        home = LAMBDA_HOME
    if home is not None:
        os.environ["HOME"] = home
    from coros_mcp import coros_api

    return coros_api


def _pair_entities_with_programs(schedule, first: str, last: str) -> list[tuple[dict, dict]]:
    """Each calendar entity in first..last (YYYYMMDD) with its program, joined on idInPlan."""
    schedule = schedule or {}
    programs = {str(program.get("idInPlan")): program for program in schedule.get("programs") or []}
    return [
        (entity, programs.get(str(entity.get("idInPlan"))) or {})
        for entity in schedule.get("entities") or []
        if first <= str(entity.get("happenDay")) <= last  # happenDay may arrive as an int
    ]


def _entry(entity, program) -> ScheduledEntry:
    return {
        "date": _iso_from_ymd(entity.get("happenDay")),
        "name": program.get("name"),
        "planned_min": _minutes(program.get("duration") or program.get("estimatedTime")),
    }


def _planned(schedule, first: str, last: str) -> list[ScheduledEntry]:
    entries = [_entry(entity, program) for entity, program in _pair_entities_with_programs(schedule, first, last)]
    entries.sort(key=lambda entry: entry["date"] or "")
    return entries


def cadence_name(name: str) -> str:
    return name if name.startswith(CADENCE_WORKOUT_PREFIX) else CADENCE_WORKOUT_PREFIX + name


def _named(schedule, day: str, name: str) -> list[tuple[dict, dict]]:
    """Entities on `day` whose program name is exactly `name`. Nothing else."""
    return [pair for pair in _pair_entities_with_programs(schedule, day, day) if pair[1].get("name") == name]


def _linked(schedule, day: str) -> dict[str, str]:
    """Cadence entries on `day` (YYYYMMDD) that carry a labelId: entry name → activity id as text.

    If two entries share a name, the first linked one wins; the other activity is left as an extra.
    """
    linked: dict[str, str] = {}
    for entity, program in _pair_entities_with_programs(schedule, day, day):
        label, name = entity.get("labelId"), program.get("name") or ""
        if label not in (None, "", 0) and name.startswith(CADENCE_WORKOUT_PREFIX):
            linked.setdefault(name, str(label))
    return linked


async def _web_login(coros_api, creds: dict):
    return await coros_api.login(
        creds["COROS_EMAIL"],
        creds["COROS_PASSWORD"],
        creds.get("COROS_REGION") or "us",
        skip_mobile=True,  # the mobile login would log Jas's phone app out
    )


async def _remove_entities(coros_api, auth, schedule, entities) -> int:
    """Remove each given calendar entity. Returns how many removals returned None (success)."""
    returned_none = 0
    for entity in entities:
        outcome = await coros_api.remove_scheduled_workout(
            auth,
            str(entity.get("planId") or schedule["id"]),
            str(entity["idInPlan"]),
            str(entity.get("planProgramId") or ""),
        )
        returned_none += outcome is None
    return returned_none


async def _add_once(coros_api, auth, ymd: str, full_name: str, add, label: str) -> ScheduledEntry:
    """Run `add()` unless `full_name` is already on `ymd`, then check exactly one copy landed."""
    existing = _named(await coros_api.fetch_schedule_raw(auth, ymd, ymd), ymd, full_name)
    if existing:
        return _entry(*existing[0])
    await add()
    added = _named(await coros_api.fetch_schedule_raw(auth, ymd, ymd), ymd, full_name)
    if len(added) > 1:
        raise CorosWriteError(f"{label}: duplicate entries")
    if not added:
        raise CorosWriteError(f"{label}: not found after adding")
    return _entry(*added[0])


async def _fetch_activities(coros_api, auth, start: str, end: str) -> list:
    """Every activity summary from start to end (YYYYMMDD), up to MAX_PAGES pages."""
    activities = []
    for page in range(1, MAX_PAGES + 1):
        batch, total = await coros_api.fetch_activities(auth, start, end, page=page, size=PAGE_SIZE)
        activities.extend(batch)
        if not batch or len(activities) >= (total or 0):
            break
    return activities


class CorosSession:
    """Calendar reads and writes sharing one COROS sign-in, made on the first call."""

    def __init__(self, creds: dict):
        self._creds = creds
        self._coros_api = _import_coros_api()
        self._auth = None  # plain token data, so it survives across asyncio.run calls

    async def _signed_in(self):
        if self._auth is None:
            self._auth = await _web_login(self._coros_api, self._creds)
        return self._auth

    def list_activities(self, day: date) -> list[CompletedActivity]:
        """The activities completed on `day` (a Melbourne date)."""
        coros_api = self._coros_api

        async def run():
            auth = await self._signed_in()
            # COROS's day filter may not be Melbourne's, so fetch a day either side and filter here.
            return await _fetch_activities(
                coros_api, auth, _ymd(day - timedelta(days=1)), _ymd(day + timedelta(days=1))
            )

        activities = [
            {
                **_activity(s),
                "activity_id": s.activity_id,
                "started_at": _melbourne_datetime(s.start_time),
                "sport_type": s.sport_type,
                "duration_s": _seconds(s.duration_seconds),
            }
            for s in asyncio.run(run())
        ]
        return [a for a in activities if a["date"] == day.isoformat()]

    def list_daily_records(self, first_day: date, last_day: date) -> list[dict]:
        """Daily signals (sleep HRV, its baseline and normal range, resting HR, training load and load ratio), one per day."""
        coros_api = self._coros_api

        async def run():
            auth = await self._signed_in()
            return await coros_api.fetch_daily_records(auth, _ymd(first_day), _ymd(last_day))

        return [_daily(record) for record in asyncio.run(run())]

    def read_activity_laps(self, activity_id: str, sport_type: int | None) -> list[dict]:
        """A finished activity's raw lap groups (COROS's `lapList`), or [] without lap data. Health data: never log."""
        coros_api = self._coros_api

        async def run():
            auth = await self._signed_in()
            return await coros_api.fetch_activity_detail(auth, str(activity_id), sport_type or 0)

        return (asyncio.run(run()) or {}).get("lapList") or []

    def list_activity_splits(self, activity_id: str, sport_type: int | None) -> list[dict]:
        """A finished activity's per-km splits ([{"km", "seconds"}]), or [] without 1 km laps."""
        return _km_splits(self.read_activity_laps(activity_id, sport_type))

    def list_linked_activity_ids(self, day: date) -> dict[str, str]:
        """Today's Cadence entries that COROS tied to a finished activity: entry name → activity id."""
        coros_api = self._coros_api
        ymd = _ymd(day)

        async def run():
            auth = await self._signed_in()
            return _linked(await coros_api.fetch_schedule_raw(auth, ymd, ymd), ymd)

        return asyncio.run(run())

    def list_cadence_workouts(self, first_day: date, last_day: date) -> list[ScheduledEntry]:
        """Calendar entries named with CADENCE_WORKOUT_PREFIX from first_day to last_day, by date."""
        coros_api = self._coros_api
        first, last = _ymd(first_day), _ymd(last_day)

        async def run():
            auth = await self._signed_in()
            return _planned(await coros_api.fetch_schedule_raw(auth, first, last), first, last)

        return [entry for entry in asyncio.run(run()) if (entry["name"] or "").startswith(CADENCE_WORKOUT_PREFIX)]

    def schedule_run(self, day: date, name: str, steps: list[dict]) -> ScheduledEntry:
        """Add a heart-rate run on `day` under Cadence's name for it, unless it's already there.

        Same name on the same day counts as the same run, even if the steps differ:
        to change a run, remove it first.
        """
        coros_api = self._coros_api
        full_name, ymd = cadence_name(name), _ymd(day)

        async def run():
            auth = await self._signed_in()
            return await _add_once(
                coros_api,
                auth,
                ymd,
                full_name,
                lambda: coros_api.schedule_workout(
                    auth, full_name, steps, ymd, sport_type=COROS_RUN_SPORT_TYPE, intensity_type=COROS_HEART_RATE_TARGET
                ),
                "schedule_run",
            )

        return asyncio.run(run())

    def schedule_strength_workout(self, day: date, name: str, exercises: list[dict], sets: int = 1) -> ScheduledEntry:
        """Add a strength workout on `day` under Cadence's name for it, unless it's already there.

        `exercises` are in coros-mcp's strength format (`origin_id` from `list_strength_exercises`).
        Same name on the same day counts as the same workout, even if the exercises differ:
        to change one, remove it first.
        """
        if not exercises:
            raise ValueError("schedule_strength_workout: no exercises")
        coros_api = self._coros_api
        full_name, ymd = cadence_name(name), _ymd(day)

        async def run():
            auth = await self._signed_in()
            return await _add_once(
                coros_api,
                auth,
                ymd,
                full_name,
                lambda: coros_api.schedule_strength_workout(auth, full_name, exercises, ymd, sets),
                "schedule_strength_workout",
            )

        return asyncio.run(run())

    def list_strength_exercises(self) -> list[StrengthExercise]:
        """COROS's strength exercise catalogue: each id (an exercise's `origin_id`) with its name and overview keys."""
        coros_api = self._coros_api

        async def run():
            auth = await self._signed_in()
            return await coros_api.fetch_exercises(auth, COROS_STRENGTH_SPORT_TYPE)

        return [
            {"id": str(item["id"]), "name": item.get("name") or "", "overview": item.get("overview") or ""}
            for item in asyncio.run(run())
            if item.get("id") is not None  # an id-less item can't be scheduled
        ]

    def remove_scheduled_workout(self, day: date, name: str) -> int:
        """Remove every workout on `day` under Cadence's name for `name`. Returns how many."""
        coros_api = self._coros_api
        full_name, ymd = cadence_name(name), _ymd(day)

        async def run():
            auth = await self._signed_in()
            schedule = await coros_api.fetch_schedule_raw(auth, ymd, ymd)
            entities = [entity for entity, _ in _named(schedule, ymd, full_name)]
            if await _remove_entities(coros_api, auth, schedule, entities) != len(entities):
                raise CorosWriteError("remove_scheduled_workout: removal failed")
            return len(entities)

        return asyncio.run(run())


def list_activities(creds: dict, day: date) -> list[CompletedActivity]:
    """One-call `CorosSession.list_activities`: signs in each time."""
    return CorosSession(creds).list_activities(day)


def list_cadence_workouts(creds: dict, first_day: date, last_day: date) -> list[ScheduledEntry]:
    """One-call `CorosSession.list_cadence_workouts`: signs in each time."""
    return CorosSession(creds).list_cadence_workouts(first_day, last_day)


def schedule_run(creds: dict, day: date, name: str, steps: list[dict]) -> ScheduledEntry:
    """One-call `CorosSession.schedule_run`: signs in each time."""
    return CorosSession(creds).schedule_run(day, name, steps)


def schedule_strength_workout(
    creds: dict, day: date, name: str, exercises: list[dict], sets: int = 1
) -> ScheduledEntry:
    """One-call `CorosSession.schedule_strength_workout`: signs in each time."""
    return CorosSession(creds).schedule_strength_workout(day, name, exercises, sets)


def list_strength_exercises(creds: dict) -> list[StrengthExercise]:
    """One-call `CorosSession.list_strength_exercises`: signs in each time."""
    return CorosSession(creds).list_strength_exercises()


def remove_scheduled_workout(creds: dict, day: date, name: str) -> int:
    """One-call `CorosSession.remove_scheduled_workout`: signs in each time."""
    return CorosSession(creds).remove_scheduled_workout(day, name)


class CorosReader:
    def __init__(self, email: str, password: str, region: str = "us"):
        self.email = email
        self.password = password
        self.region = region

    def read(self, today: date) -> dict:
        """Everything the planner needs, as JSON-safe dicts. `today` is Melbourne's date."""
        return asyncio.run(self._read(_import_coros_api(), today))

    async def _read(self, coros_api, today: date) -> dict:
        creds = {"COROS_EMAIL": self.email, "COROS_PASSWORD": self.password, "COROS_REGION": self.region}
        auth = await _web_login(coros_api, creds)

        start, end = _ymd(today - timedelta(days=HISTORY_DAYS)), _ymd(today - timedelta(days=1))
        activities = await _fetch_activities(coros_api, auth, start, end)

        records = await coros_api.fetch_daily_records(auth, start, end)

        first, last = _ymd(today + timedelta(days=1)), _ymd(today + timedelta(days=PLAN_DAYS))
        schedule = await coros_api.fetch_schedule_raw(auth, first, last)

        return {
            "activities": sorted((_activity(a) for a in activities), key=lambda a: a["date"] or ""),
            "daily": [_daily(r) for r in records],
            "planned": _planned(schedule, first, last),
            "sleep_available": False,
        }
