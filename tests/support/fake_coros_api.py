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
`activity_details` holds each activity's `fetch_activity_detail` reply (laps), built with `activity_detail`.
"""

import os
import sys
import types
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

MELBOURNE = ZoneInfo("Australia/Melbourne")
COROS_CREDS = {"COROS_EMAIL": "jas.coros@example.com", "COROS_PASSWORD": "c0r0s-Sup3rS3cret!", "COROS_REGION": "us"}


def easy_run_steps(minutes=30):
    """A one-step heart-rate run in coros-mcp's step format."""
    return [{"name": "Easy run", "duration_minutes": minutes, "intensity_low": 100, "intensity_high": 135}]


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


def activity_detail(*laps):
    """A made-up, trimmed `fetch_activity_detail` reply: one `lapList` entry whose items are the laps.

    Each lap is (duration_s, distance_m); a None distance leaves the key out. The item keys follow the
    activity summary's (`totalTime` in seconds, `distance` in metres). Assumed until one real benchmark
    run's detail is read: if COROS differs, change this one builder.
    """
    items = []
    for index, (duration_s, distance_m) in enumerate(laps, start=1):
        item = {"lapIndex": index, "totalTime": duration_s, "avgHr": 140}
        if distance_m is not None:
            item["distance"] = distance_m
        items.append(item)
    return {"summary": {"totalTime": sum(d for d, _ in laps)}, "lapList": [{"type": 1, "lapItemList": items}]}


def benchmark_run_laps(benchmark_m=780):
    """A benchmark run's laps: warm-up walk, easy, the 5-minute step, easy, cool-down walk."""
    return [(300, 420), (240, 510), (300, benchmark_m), (240, 500), (300, 410)]


SPORT_NAMES = {100: "Running", 102: "Trail Running", 103: "Track Running", 104: "Hiking", 900: "Walking",
               402: "Strength"}


def _ymd(offset):
    return (datetime.now(MELBOURNE).date() + timedelta(days=offset)).strftime("%Y%m%d")


class FakeCorosCalendar:
    PLAN_ID = 987654

    def __init__(self, copies=1):
        self.copies = copies
        self.entries = []  # dicts: happenDay(int), idInPlan(str), name, duration
        self.next_id = 100
        self.login_calls = []
        self.schedule_calls = []
        self.raw_calls = []
        self.add_calls = []
        self.remove_calls = []
        self.strength_calls = []
        self.calls = []  # ("add" | "remove", name), in the order COROS saw them
        self.env_at_login = {}
        self.activities = []  # SimpleNamespace, shaped like coros-mcp's ActivitySummary
        self.activity_calls = []  # (start, end, page)
        self.reported_total = None  # a total that disagrees with the activities, e.g. a runaway server
        self.daily_records = []  # SimpleNamespace, shaped like coros-mcp's daily records
        self.daily_calls = []  # (start, end)
        self.raw_schedule = None  # a fetch_schedule_raw reply to return as is
        self.activity_details = {}  # activity id → fetch_activity_detail reply (see `activity_detail`)
        self.detail_calls = []  # (activity_id, sport_type)

    def add_existing(self, offset, name, duration_secs, activity_id=None):
        """Put an entry on the calendar `offset` days from Melbourne's today. Returns its idInPlan.

        `activity_id`: the finished activity COROS tied to the entry (a run started from it on the watch).
        """
        self.next_id += 1
        self.entries.append(
            {"happenDay": int(_ymd(offset)), "idInPlan": str(self.next_id), "name": name, "duration": duration_secs,
             "activity_id": activity_id}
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
                    {"idInPlan": e["idInPlan"], "name": e["name"], "duration": e["duration"]} for e in chosen
                ],
            }

        async def fetch_schedule(auth, start_day, end_day):
            fake.schedule_calls.append((start_day, end_day))
            return _raw(start_day, end_day)

        async def fetch_schedule_raw(auth, start_day, end_day):
            fake.raw_calls.append((start_day, end_day))
            return fake.raw_schedule if fake.raw_schedule is not None else _raw(start_day, end_day)

        async def schedule_workout(auth, name, steps, happen_day, sport_type=2, intensity_type=None, sort_no=1):
            fake.calls.append(("add", name))
            fake.add_calls.append(
                {
                    "name": name,
                    "steps": steps,
                    "happen_day": happen_day,
                    "sport_type": sport_type,
                    "intensity_type": intensity_type,
                }
            )
            first_id = None
            for _ in range(fake.copies):
                fake.next_id += 1
                first_id = first_id or str(fake.next_id)
                minutes = sum(step.get("duration_minutes", 0) for step in steps)
                fake.entries.append(
                    {"happenDay": int(happen_day), "idInPlan": str(fake.next_id), "name": name, "duration": minutes * 60}
                )
            return {
                "plan_id": str(fake.PLAN_ID),
                "id_in_plan": first_id,
                "plan_program_id": first_id,
                "entity_id": first_id,
                "enrichment_ok": True,
            }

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

        async def fetch_daily_records(auth, start_day, end_day):
            fake.daily_calls.append((start_day, end_day))
            return fake.daily_records

        async def fetch_activity_detail(auth, activity_id, sport_type=0):
            fake.detail_calls.append((activity_id, sport_type))
            return fake.activity_details.get(activity_id, {"lapList": []})

        async def schedule_strength_workout(*args, **kwargs):
            fake.strength_calls.append((args, kwargs))
            return {}

        async def remove_scheduled_workout(auth, plan_id, id_in_plan, plan_program_id):
            fake.remove_calls.append({"plan_id": plan_id, "id_in_plan": str(id_in_plan)})
            fake.calls.extend(("remove", e["name"]) for e in fake.entries if e["idInPlan"] == str(id_in_plan))
            fake.entries = [e for e in fake.entries if e["idInPlan"] != str(id_in_plan)]
            return None

        pkg = types.ModuleType("coros_mcp")
        pkg.__path__ = []
        api = types.ModuleType("coros_mcp.coros_api")
        api.login = login
        api.fetch_schedule = fetch_schedule
        api.fetch_schedule_raw = fetch_schedule_raw
        api.schedule_workout = schedule_workout
        api.fetch_activities = fetch_activities
        api.fetch_daily_records = fetch_daily_records
        api.fetch_activity_detail = fetch_activity_detail
        api.schedule_strength_workout = schedule_strength_workout
        api.remove_scheduled_workout = remove_scheduled_workout
        api.CorosAPIError = type("CorosAPIError", (Exception,), {})
        pkg.coros_api = api
        monkeypatch.setitem(sys.modules, "coros_mcp", pkg)
        monkeypatch.setitem(sys.modules, "coros_mcp.coros_api", api)
