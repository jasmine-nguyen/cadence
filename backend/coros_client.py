"""The COROS client: one place for COROS reads and writes.

Uses the community library coros-mcp (as a library), always through its web
login: the mobile login may log her COROS phone app out.

- `CorosSession(creds)`: the calls below, sharing one sign-in (the calendar sync and
  the nightly check use one per run).
- `CorosSession.list_activities(day)`: the activities completed on a Melbourne date,
  with their COROS id, sport type and Melbourne start time (the nightly check's input).
- `CorosSession.list_activity_splits(activity_id, sport_type)`: a finished run's per-km splits,
  from the watch's automatic 1 km laps (COROS sends cm and hundredths of a second).
- `CorosSession.read_activity_laps(activity_id, sport_type)`: a finished activity's raw lap groups
  (the splits and the 5-min benchmark result are read from them).
- `CorosSession.read_activity_feel_type(activity_id, sport_type)`: the watch's raw effort rating number
  (`sportFeelInfo.feelType`). A session reads each activity's detail from COROS once, shared by these reads.
- `CorosSession.list_linked_activity_ids(day)`: that day's Cadence entries that
  COROS tied to a finished activity (entry name → activity id), so the nightly
  check pairs runs with workouts the way COROS did.
- `CorosSession.list_cadence_workouts`: Cadence's own calendar entries in a date range.
- `CorosSession.schedule_run` / `remove_scheduled_workout`: add a run on a day (heart-rate
  targets when its steps carry them, else none), or remove an entry. Listing and removal only match workouts named with
  CADENCE_WORKOUT_PREFIX, by name whatever their type (strength workouts added
  before strength moved to the GM2 included), so Runna's or her own entries are
  never touched, and a rerun never adds a copy.

Activity names fill coros-mcp's gaps (sport type 101 is "Indoor run") and fall back
to "Workout" for any sport the library can't name.
"""

import asyncio
import os
from datetime import date, datetime, timedelta
from typing import TypedDict
from zoneinfo import ZoneInfo

from backend.json_numbers import number_or_none
from backend.run_splits import cut_into_splits

MELBOURNE = ZoneInfo("Australia/Melbourne")
CADENCE_WORKOUT_PREFIX = "Cadence · "
COROS_RUN_SPORT_TYPE = 100  # coros-mcp rejects wire id 1 for runs
COROS_HEART_RATE_TARGET = 2  # heart rate, not pace: threshold pace isn't calibrated yet
COROS_NO_TARGET = 0  # steps without heart-rate values (a person with no LTHR saved): time or distance only
LAMBDA_HOME = "/tmp"  # the only writable folder on Lambda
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


# COROS's result codes for a login it refused. 1030 came back for an unknown account (tried 2026-12-05, us and eu);
# a wrong password on a real account is assumed to answer the same until checked. Any other code is `unavailable`.
_WRONG_LOGIN_CODES = frozenset({"1030"})
# COROS signs an account in on any region, but refuses the token ("access token invalid") on every read outside its own.
_INVALID_TOKEN_CODE = "1019"


class CorosLoginError(Exception):
    """A live COROS sign-in check failed. `kind` is `refused`, `wrong region`, `timeout` or `unavailable`; the
    text is fixed."""

    def __init__(self, kind: str):
        super().__init__(f"COROS login {kind}")
        self.kind = kind


def check_login(email: str, password: str, region: str, timeout_s: float = 12) -> None:
    """Sign in to COROS once (web login) and make one small read, to test a login and its region before it's saved.
    Raises CorosLoginError, never COROS text."""
    import httpx  # coros-mcp's HTTP client

    coros_api = _import_coros_api()
    creds = {"COROS_EMAIL": email, "COROS_PASSWORD": password, "COROS_REGION": region}

    async def sign_in_and_read():
        await coros_api.verify_web_token(await _web_login(coros_api, creds))

    try:
        asyncio.run(asyncio.wait_for(sign_in_and_read(), timeout_s))
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise CorosLoginError("timeout") from None
    except coros_api.CorosAPIError as error:
        code = str(getattr(error, "code", ""))
        kind = ("refused" if code in _WRONG_LOGIN_CODES
                else "wrong region" if code == _INVALID_TOKEN_CODE else "unavailable")
        raise CorosLoginError(kind) from None
    except Exception:  # network errors, a 5xx, an odd reply: the text may quote the request
        raise CorosLoginError("unavailable") from None


async def _web_login(coros_api, creds: dict):
    return await coros_api.login(
        creds["COROS_EMAIL"],
        creds["COROS_PASSWORD"],
        creds.get("COROS_REGION") or "us",
        skip_mobile=True,  # the mobile login would log her phone app out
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
        self._details = {}  # activity id → fetch_activity_detail reply, stored only once a read worked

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

    def _activity_detail(self, activity_id: str, sport_type: int | None) -> dict:
        """A finished activity's detail reply ({} when empty), read from COROS once a session. A failed read raises
        and isn't stored, so the next read asks COROS again."""
        key = str(activity_id)
        if key not in self._details:
            coros_api = self._coros_api

            async def run():
                auth = await self._signed_in()
                return await coros_api.fetch_activity_detail(auth, key, sport_type or 0)

            self._details[key] = asyncio.run(run()) or {}
        return self._details[key]

    def read_activity_laps(self, activity_id: str, sport_type: int | None) -> list[dict]:
        """A finished activity's raw lap groups (COROS's `lapList`), or [] without lap data. Health data: never log."""
        return self._activity_detail(activity_id, sport_type).get("lapList") or []

    def read_activity_feel_type(self, activity_id: str, sport_type: int | None) -> int | None:
        """The watch's effort rating number (`sportFeelInfo.feelType`), or None when missing or not a whole number.
        Health data: never print or log it."""
        feel_info = self._activity_detail(activity_id, sport_type).get("sportFeelInfo")
        value = number_or_none(feel_info.get("feelType")) if isinstance(feel_info, dict) else None
        whole = isinstance(value, int) or (isinstance(value, float) and value.is_integer())
        return int(value) if whole else None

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
        """Add a run on `day` under Cadence's name for it, unless it's already there: a heart-rate run when its
        steps carry heart-rate targets, else one with no target.

        Same name on the same day counts as the same run, even if the steps differ:
        to change a run, remove it first.
        """
        coros_api = self._coros_api
        full_name, ymd = cadence_name(name), _ymd(day)
        flat = [step for item in steps for step in item.get("steps", [item])]
        intensity_type = COROS_HEART_RATE_TARGET if any("intensity_low" in step for step in flat) else COROS_NO_TARGET

        async def run():
            auth = await self._signed_in()
            return await _add_once(
                coros_api,
                auth,
                ymd,
                full_name,
                lambda: coros_api.schedule_workout(
                    auth, full_name, steps, ymd, sport_type=COROS_RUN_SPORT_TYPE, intensity_type=intensity_type
                ),
                "schedule_run",
            )

        return asyncio.run(run())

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
