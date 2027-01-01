"""A stand-in for coros-mcp's `coros_mcp.coros_api`, with an in-memory calendar.

Used by every test that reaches COROS. `install(monkeypatch)`
puts it in `sys.modules`, so code that imports `coros_mcp.coros_api` gets this.

Raw schedule shape follows coros-mcp's fetch_schedule_raw: top-level `id`
(plan id), `entities[]` (happenDay, idInPlan, planProgramId, planId, executeStatus, and
`labelId` = the finished activity's id once a run was started from that entry) and
`programs[]` (idInPlan, name, duration in seconds).

Activities follow coros-mcp's ActivitySummary (activity_id, sport_type, start_time as a
UTC epoch string, duration_seconds, distance_meters, ...). `sport_name` is named like
coros-mcp does: its own table (no indoor run, 101), else `Sport <n>`, else None with no type. `fetch_activities` filters
by the UTC date, like a server that doesn't know Melbourne's day; one with no start
time is always returned. `reported_total` and `raw_schedule` override what the server says.

`fetch_activity_detail` returns RUN_LAP_DETAIL (a real reply's laps) for any activity, unless
`activity_details` holds one for that id (an exception there is raised for that id only) or
`activity_detail_error` is set (then it raises that for every id).
"""

import copy
import json
import os
import sys
import types
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.secrets import SecretsError
from backend.workout_steps import coros_steps
from tests.support.core_rows import JAS_BANDS, seed_user_with_plan

MELBOURNE = ZoneInfo("Australia/Melbourne")


def melbourne_today():
    return datetime.now(MELBOURNE).date()


def melbourne_day(offset):
    """The ISO date `offset` days from Melbourne's today."""
    return (melbourne_today() + timedelta(days=offset)).isoformat()


def daily_record(day, sleep_hrv=31.7, baseline=30.4, interval_list=(24, 27, 33, 37), rhr=57,
                 training_load=42, training_load_ratio=1.23):
    """One of coros-mcp's DailyRecords for `day` (a date), with Jas's normal numbers unless overridden.

    Pass None for a value the watch didn't record (e.g. no watch overnight).
    """
    return types.SimpleNamespace(
        date=day.strftime("%Y%m%d"), avg_sleep_hrv=sleep_hrv, baseline=baseline,
        interval_list=None if interval_list is None else list(interval_list),
        rhr=rhr, training_load=training_load, training_load_ratio=training_load_ratio,
    )


COROS_CREDS = {"COROS_EMAIL": "jas.coros@example.com", "COROS_PASSWORD": "c0r0s-Sup3rS3cret!", "COROS_REGION": "us"}


def unreadable_secret():
    """A `get_secrets` stand-in for a broken secret.

    Its own text varies (and could hold part of the secret); a command's message doesn't.
    """
    raise SecretsError(f"secret is not valid JSON near {COROS_CREDS['COROS_PASSWORD']}")


def easy_run_steps(minutes=30):
    """A one-step heart-rate run in coros-mcp's step format."""
    return [{"name": "Easy run", "duration_minutes": minutes, "intensity_low": 100, "intensity_high": 135}]


def timed_run(title, session_type, minutes):
    """A plan run's columns (for `workout_row` / `seed_user_with_plan`): `minutes` of one easy-run step."""
    return dict(title=title, session_type=session_type, planned_duration_seconds=minutes * 60,
                steps_json=json.dumps(easy_run_steps(minutes)))


INTERVALS_30 = timed_run("Intervals", "intervals", 30)
EASY_30 = timed_run("Easy run", "easy_run", 30)
EASY_45 = timed_run("Easy run", "easy_run", 45)


def walk_then_run_steps(walk_minutes, run_minutes):
    """A warm-up walk, then one easy run (`easy_run_steps`)."""
    return [{"name": "Easy walk", "duration_minutes": walk_minutes}, *easy_run_steps(run_minutes)]


def walk_run_steps(repeats=6):
    """A beginner walk-run: 5 min walk, `repeats` × (1 min run, 2 min walk), 5 min walk."""
    walk = {"intensity_low": 90, "intensity_high": 120}
    return [
        {"name": "Warm-up walk", "duration_minutes": 5, **walk},
        {"repeat": repeats, "steps": [
            {"name": "Run", "duration_minutes": 1, "intensity_low": 120, "intensity_high": 145},
            {"name": "Walk", "duration_minutes": 2, **walk},
        ]},
        {"name": "Cool-down walk", "duration_minutes": 5, **walk},
    ]


def unplanned_run(minutes):
    """A run she did outside the plan, as the night's comparison lists it (`DayComparison` extras)."""
    return {"activity_id": "u1", "sport_type": 100, "minutes": minutes}


def intervals_steps():
    """An intervals session: 5 min walk, 4 × (2 min hard run, 1 min walk), 5 min walk."""
    walk = {"intensity_low": 90, "intensity_high": 120}
    return [
        {"name": "Easy walk", "duration_minutes": 5, **walk},
        {"repeat": 4, "steps": [{"name": "Hard run", "duration_minutes": 2, "intensity_low": 148,
                                 "intensity_high": 162},
                                {"name": "Easy walk", "duration_minutes": 1, **walk}]},
        {"name": "Easy walk", "duration_minutes": 5, **walk},
    ]


# fetch_activity_detail's laps from a real 2.2 km indoor run (sport 101, 1899 s with pauses), kept to
# the fields Cadence reads; ids, GPS, timestamps and plan ids removed. Distances are in cm and lap times
# in hundredths of a second, pauses left out (pauseTime). Group `type` 2 is the watch's automatic
# 1 km laps (lapDistance 100000); `type` -1 is the whole run as one lap.
RUN_LAP_DETAIL = {"lapList": [
    {"fastLapIndexList": [1], "lapDistance": 100000, "type": 2, "lapItemList": [
        {"lapIndex": 1, "distance": 100000, "totalDistance": 100000, "time": 84594, "pauseTime": 0,
         "avgPace": 845.95, "avgHr": 129},
        {"lapIndex": 2, "distance": 100000, "totalDistance": 200000, "time": 76163, "pauseTime": 0,
         "avgPace": 761.64, "avgHr": 139},
        {"lapIndex": 3, "distance": 20000, "totalDistance": 220000, "time": 18409, "pauseTime": 10681,
         "avgPace": 920.45, "avgHr": 132},
    ]},
    {"fastLapIndexList": [1], "lapDistance": 220000, "type": -1, "lapItemList": [
        {"lapIndex": 1, "distance": 220000, "time": 179166, "pauseTime": 10681, "avgHr": 134},
    ]},
]}
RUN_LAP_SPLITS = [{"km": 1.0, "seconds": 846}, {"km": 1.0, "seconds": 762}, {"km": 0.2, "seconds": 184}]

# A 5-min benchmark as the planner builds it: 5 min warm-up walk, 3 min easy, the 5-minute steady step on
# its own, 3 min easy, 5 min cool-down walk (coros-mcp steps, through Cadence's own block conversion).
BENCHMARK_STEPS = coros_steps([
    {"repeat": 1, "steps": [
        {"kind": "walk", "effort": "easy", "duration_s": 300},
        {"kind": "run", "effort": "easy", "duration_s": 180},
        {"kind": "run", "effort": "steady", "duration_s": 300},
        {"kind": "run", "effort": "easy", "duration_s": 180},
        {"kind": "walk", "effort": "easy", "duration_s": 300},
    ]},
], JAS_BANDS)
BENCHMARK_STEPS_JSON = json.dumps(BENCHMARK_STEPS)
# The 5-minute effort's lap distance in cm (812.6 m, saved as 813 m). Digits chosen so a test can check
# they never reach the output.
BENCHMARK_EFFORT_CM = 81260
BENCHMARK_EFFORT_M = 813
# The lap layout the benchmark is expected to have (unconfirmed until her first real one): one lap per
# planned step (time in hundredths of a second, distance in cm), next to the 1 km auto-laps and the whole run.
BENCHMARK_LAP_DETAIL = {"lapList": [
    {"lapDistance": 100000, "type": 2, "lapItemList": [
        {"lapIndex": 1, "distance": 100000, "time": 70000},
        {"lapIndex": 2, "distance": 100000, "time": 40000},
        {"lapIndex": 3, "distance": 41020, "time": 16000},
    ]},
    {"lapDistance": 0, "type": 1, "lapItemList": [
        {"lapIndex": 1, "distance": 41000, "time": 30000},
        {"lapIndex": 2, "distance": 42020, "time": 18000},
        {"lapIndex": 3, "distance": BENCHMARK_EFFORT_CM, "time": 30050},
        {"lapIndex": 4, "distance": 42000, "time": 18000},
        {"lapIndex": 5, "distance": 34740, "time": 29950},
    ]},
    {"lapDistance": 241020, "type": -1, "lapItemList": [
        {"lapIndex": 1, "distance": 241020, "time": 126000},
    ]},
]}

SPORT_NAMES = {100: "Running", 102: "Trail Running", 103: "Track Running", 104: "Hiking", 900: "Walking",
               402: "Strength"}


def _ymd(offset):
    return (datetime.now(MELBOURNE).date() + timedelta(days=offset)).strftime("%Y%m%d")


def melbourne_happen_day(offset):
    """COROS's happenDay (int YYYYMMDD) `offset` days from Melbourne's today."""
    return int(_ymd(offset))


class FakeCorosAPIError(ValueError):
    """coros-mcp's CorosAPIError: a non-success result code, kept on `code`; the message may quote COROS."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class FakeCorosCalendar:
    PLAN_ID = 987654

    def __init__(self, copies=1):
        self.copies = copies
        self.entries = []  # dicts: happenDay(int), idInPlan(str), name, duration
        self.next_id = 100
        self.login_calls = []
        self.token_checks = 0
        self.schedule_calls = []
        self.raw_calls = []
        self.add_calls = []
        self.remove_calls = []
        self.calls = []  # ("add" | "remove", name), in the order COROS saw them
        self.env_at_login = {}
        self.activities = []  # SimpleNamespace, shaped like coros-mcp's ActivitySummary
        self.activity_calls = []  # (start, end, page)
        self.reported_total = None  # a total that disagrees with the activities, e.g. a runaway server
        self.daily_records = []  # SimpleNamespace, shaped like coros-mcp's daily records
        self.daily_calls = []  # (start, end)
        self.raw_schedule = None  # a fetch_schedule_raw reply to return as is
        self.activity_details = {}  # activity id → fetch_activity_detail reply, instead of RUN_LAP_DETAIL
        self.activity_detail_error = None  # an exception fetch_activity_detail raises
        self.detail_calls = []  # (activity_id, sport_type)

    def add_existing(self, offset, name, duration_secs, activity_id=None, sport_type=None):
        """Put an entry on the calendar `offset` days from Melbourne's today. Returns its idInPlan.

        `activity_id`: the finished activity COROS tied to the entry (a run started from it on the watch).
        `sport_type`: the program's COROS sportType (e.g. 4 for strength), left out when None.
        """
        self.next_id += 1
        self.entries.append(
            {"happenDay": melbourne_happen_day(offset), "idInPlan": str(self.next_id), "name": name, "duration": duration_secs,
             "activity_id": activity_id, "sport_type": sport_type}
        )
        return str(self.next_id)

    def add_activity(
        self, offset, sport_type=100, minutes=30, distance_km=None, hour=7, activity_id=None, name="Activity"
    ):
        """A completed activity starting at `hour`:00 Melbourne time, `offset` days from Melbourne's today."""
        day = datetime.now(MELBOURNE).date() + timedelta(days=offset)
        start = datetime.combine(day, time(hour), MELBOURNE)
        self.next_id += 1
        activity = types.SimpleNamespace(
            activity_id=activity_id or f"act-{self.next_id}",
            name=name,
            sport_type=sport_type,
            sport_name=SPORT_NAMES.get(sport_type, f"Sport {sport_type}") if sport_type else None,
            start_time=str(int(start.timestamp())),
            duration_seconds=minutes * 60,
            distance_meters=distance_km * 1000 if distance_km is not None else None,
            avg_hr=135,
            max_hr=150,
            training_load=30,
        )
        self.activities.append(activity)
        return activity.activity_id

    def names(self):
        return [entry["name"] for entry in self.entries]

    def install(self, monkeypatch):
        for name in list(sys.modules):
            if name == "coros_mcp" or name.startswith("coros_mcp."):
                monkeypatch.delitem(sys.modules, name, raising=False)

        fake = self

        async def login(email, password, region="eu", *, skip_mobile=True):
            fake.env_at_login = {
                "HOME": os.environ.get("HOME"),
                "PYTHON_KEYRING_BACKEND": os.environ.get("PYTHON_KEYRING_BACKEND"),
            }
            fake.login_calls.append({"email": email, "region": region, "skip_mobile": skip_mobile})
            return object()

        def _raw(start_day, end_day):
            low, high = int(start_day), int(end_day)
            chosen = [e for e in fake.entries if low <= e["happenDay"] <= high]
            return {
                "id": fake.PLAN_ID,
                "entities": [
                    {
                        "happenDay": e["happenDay"],
                        "idInPlan": e["idInPlan"],
                        "planProgramId": e["idInPlan"],
                        "planId": fake.PLAN_ID,
                        **({"labelId": e["activity_id"], "executeStatus": 2} if e.get("activity_id")
                           else {"executeStatus": 0}),
                    }
                    for e in chosen
                ],
                "programs": [
                    {"idInPlan": e["idInPlan"], "name": e["name"], "duration": e["duration"],
                     **({"sportType": e["sport_type"]} if e.get("sport_type") is not None else {})}
                    for e in chosen
                ],
            }

        async def verify_web_token(auth):
            fake.token_checks += 1

        async def fetch_schedule(auth, start_day, end_day):
            fake.schedule_calls.append((start_day, end_day))
            return _raw(start_day, end_day)

        async def fetch_schedule_raw(auth, start_day, end_day):
            fake.raw_calls.append((start_day, end_day))
            return fake.raw_schedule if fake.raw_schedule is not None else _raw(start_day, end_day)

        def _add_copies(name, happen_day, duration_secs):
            """Put `fake.copies` entries on the calendar and answer like COROS's schedule POST."""
            fake.calls.append(("add", name))
            first_id = None
            for _ in range(fake.copies):
                fake.next_id += 1
                first_id = first_id or str(fake.next_id)
                fake.entries.append(
                    {"happenDay": int(happen_day), "idInPlan": str(fake.next_id), "name": name,
                     "duration": duration_secs}
                )
            return {
                "plan_id": str(fake.PLAN_ID),
                "id_in_plan": first_id,
                "plan_program_id": first_id,
                "entity_id": first_id,
                "enrichment_ok": True,
            }

        async def schedule_workout(auth, name, steps, happen_day, sport_type=2, intensity_type=None, sort_no=1):
            fake.add_calls.append(
                {
                    "name": name,
                    "steps": steps,
                    "happen_day": happen_day,
                    "sport_type": sport_type,
                    "intensity_type": intensity_type,
                }
            )
            minutes = sum(step.get("duration_minutes", 0) for step in steps)
            return _add_copies(name, happen_day, minutes * 60)

        async def fetch_activities(auth, start_day, end_day, page=1, size=30):
            fake.activity_calls.append((start_day, end_day, page))
            low, high = int(start_day), int(end_day)
            chosen = [
                a for a in fake.activities
                if a.start_time is None
                or low <= int(datetime.fromtimestamp(int(a.start_time), timezone.utc).strftime("%Y%m%d")) <= high
            ]
            total = fake.reported_total if fake.reported_total is not None else len(chosen)
            return chosen[(page - 1) * size: page * size], total

        async def fetch_activity_detail(auth, activity_id, sport_type=0):
            fake.detail_calls.append((activity_id, sport_type))
            if fake.activity_detail_error is not None:
                raise fake.activity_detail_error
            reply = fake.activity_details.get(activity_id, RUN_LAP_DETAIL)
            if isinstance(reply, Exception):
                raise reply
            return copy.deepcopy(reply)

        async def fetch_daily_records(auth, start_day, end_day):
            fake.daily_calls.append((start_day, end_day))
            return fake.daily_records

        async def remove_scheduled_workout(auth, plan_id, id_in_plan, plan_program_id):
            fake.remove_calls.append({"plan_id": plan_id, "id_in_plan": str(id_in_plan)})
            fake.calls.extend(("remove", e["name"]) for e in fake.entries if e["idInPlan"] == str(id_in_plan))
            fake.entries = [e for e in fake.entries if e["idInPlan"] != str(id_in_plan)]
            return None

        pkg = types.ModuleType("coros_mcp")
        pkg.__path__ = []
        api = types.ModuleType("coros_mcp.coros_api")
        api.login = login
        api.verify_web_token = verify_web_token
        api.fetch_schedule = fetch_schedule
        api.fetch_schedule_raw = fetch_schedule_raw
        api.schedule_workout = schedule_workout
        api.fetch_activities = fetch_activities
        api.fetch_activity_detail = fetch_activity_detail
        api.fetch_daily_records = fetch_daily_records
        api.remove_scheduled_workout = remove_scheduled_workout
        api.CorosAPIError = FakeCorosAPIError
        pkg.coros_api = api
        monkeypatch.setitem(sys.modules, "coros_mcp", pkg)
        monkeypatch.setitem(sys.modules, "coros_mcp.coros_api", api)


ADDED_WALK_ENTRY = "Cadence · Added walk · 30 min"


def add_linked_added_walk(database, coros_fake, user_id, day, workout_id=None, **activity):
    """A 30-minute walk she added on `day` (a date), synced to the watch, and the Running activity COROS linked to its
    entry (it went as a run workout): that activity is the walk, never a run. `activity`: its minutes, distance or
    hour. Returns the activity's id."""
    from tests.support.core_rows import workout_row

    offset = (day - melbourne_today()).days
    database.execute(*workout_row(user_id, None, day=day.isoformat(), workout_id=workout_id, type="walk", title="Added walk",
                                  planned_duration_seconds=1800, coros_name=ADDED_WALK_ENTRY))
    activity_id = coros_fake.add_activity(offset, sport_type=100, **activity)
    coros_fake.add_existing(offset, ADDED_WALK_ENTRY, 1800, activity_id=activity_id)
    return activity_id


EASY_RUN_NAME = "Cadence · Easy run · 30 min"


def seed_easy_run_on_watch(database, monkeypatch, offset, workout_id):
    """Her 30-min easy run `offset` days from Melbourne's today, on the (installed) COROS calendar, and a 45-min one in
    3 days (`later`), in a plan that began 8 days ago. Returns (coros, user_id, plan_id)."""
    user_id, plan_id = seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(offset), workout_id=workout_id, coros_name=EASY_RUN_NAME),
        dict(EASY_45, day=melbourne_day(3), workout_id="later"), start_date=melbourne_day(-8))
    coros = FakeCorosCalendar()
    coros.add_existing(offset, EASY_RUN_NAME, 1800)
    coros.install(monkeypatch)
    return coros, user_id, plan_id
