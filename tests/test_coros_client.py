"""The COROS client (`backend/coros_client.py`): one place for COROS reads and writes.

The seam is the public functions (`schedule_run`, `schedule_strength_workout`, `remove_scheduled_workout`,
`list_strength_exercises`), their `CorosSession` methods and `CorosReader.read`.
Only the system boundary is faked: coros-mcp, as an in-memory calendar put in
`sys.modules` by the shared fake in `tests/support/`.
"""

import json
import sys
from datetime import datetime, timedelta

import pytest

from tests.support.fake_coros_api import COROS_CREDS as CREDS
from tests.support.fake_coros_api import (
    MELBOURNE,
    RUN_LAP_DETAIL,
    RUN_LAP_SPLITS,
    FakeCorosCalendar,
    daily_record,
    easy_run_steps,
    melbourne_day,
    melbourne_today,
    strength_exercises,
)

STEPS = easy_run_steps()
DAYS_AHEAD = 21
SERVER_TEXT = f"internal error for {CREDS['COROS_EMAIL']}"


def _day():
    return datetime.now(MELBOURNE).date() + timedelta(days=DAYS_AHEAD)


def test_on_lambda_coros_mcp_keeps_its_tokens_in_the_writable_folder(monkeypatch):
    monkeypatch.setenv("HOME", "/home/not-writable-on-lambda")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "cadence-nightly")
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import schedule_run

    schedule_run(CREDS, _day(), "Easy run", STEPS)

    assert coros.env_at_login["HOME"] == "/tmp"


def test_a_run_that_lands_twice_on_the_calendar_is_reported_not_hidden(monkeypatch):
    coros = FakeCorosCalendar(copies=2)
    coros.install(monkeypatch)

    from backend.coros_client import CorosWriteError, schedule_run

    with pytest.raises(CorosWriteError, match="duplicate entries"):
        schedule_run(CREDS, _day(), "Easy run", STEPS)


def test_a_removal_coros_does_not_confirm_raises_without_server_text(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run", 1800)
    coros.install(monkeypatch)

    async def refuse(*args, **kwargs):
        return {"message": SERVER_TEXT}

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "remove_scheduled_workout", refuse)

    from backend.coros_client import CorosWriteError, remove_scheduled_workout

    with pytest.raises(CorosWriteError) as raised:
        remove_scheduled_workout(CREDS, _day(), "Easy run")

    assert SERVER_TEXT not in str(raised.value)
    assert CREDS["COROS_PASSWORD"] not in str(raised.value)


def test_run_is_added_once_however_often_it_is_scheduled_and_removal_leaves_other_workouts(monkeypatch):
    monkeypatch.delenv("PYTHON_KEYRING_BACKEND", raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Easy run", 1800)  # same name, but not one of Cadence's
    coros.add_existing(DAYS_AHEAD, "Runna Long Run", 5400)
    coros.install(monkeypatch)
    day = _day()

    from backend.coros_client import remove_scheduled_workout, schedule_run

    first = schedule_run(CREDS, day, "Easy run", STEPS)
    again = schedule_run(CREDS, day, "Easy run", STEPS)

    # One write, as a heart-rate run under Cadence's own name; the rerun finds it.
    assert len(coros.add_calls) == 1
    assert coros.add_calls[0]["name"] == "Cadence · Easy run"
    assert coros.add_calls[0]["sport_type"] == 100
    assert coros.add_calls[0]["intensity_type"] == 2
    assert sorted(coros.names()) == ["Cadence · Easy run", "Easy run", "Runna Long Run"]
    for entry in (first, again):
        assert type(entry) is dict
        assert entry["name"] == "Cadence · Easy run"
        assert entry["date"] == day.isoformat()

    # Web login only (the mobile one logs Jas's phone out), keyring off before login.
    assert coros.login_calls and all(call["skip_mobile"] is True for call in coros.login_calls)
    assert coros.login_calls[0]["email"] == CREDS["COROS_EMAIL"]
    assert coros.env_at_login["PYTHON_KEYRING_BACKEND"] == "keyring.backends.null.Keyring"
    assert coros.strength_calls == []

    removed = remove_scheduled_workout(CREDS, day, "Easy run")

    assert removed == 1
    assert sorted(coros.names()) == ["Easy run", "Runna Long Run"]
    assert remove_scheduled_workout(CREDS, day, "Easy run") == 0
    assert sorted(coros.names()) == ["Easy run", "Runna Long Run"]


def test_strength_workout_is_added_once_however_often_it_is_scheduled_and_removal_leaves_other_workouts(
    monkeypatch,
):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Upper body", 1800)  # same name, but not one of Cadence's
    coros.add_existing(DAYS_AHEAD, "Runna Long Run", 5400)
    coros.install(monkeypatch)
    day = _day()
    exercises = strength_exercises()

    from backend.coros_client import remove_scheduled_workout, schedule_strength_workout

    first = schedule_strength_workout(CREDS, day, "Upper body", exercises)
    again = schedule_strength_workout(CREDS, day, "Upper body", exercises)

    # One strength write under Cadence's own name; the rerun finds it and writes nothing.
    assert coros.strength_calls == [
        {"name": "Cadence · Upper body", "exercises": exercises, "happen_day": day.strftime("%Y%m%d"), "sets": 1}
    ]
    assert coros.add_calls == []
    assert sorted(coros.names()) == ["Cadence · Upper body", "Runna Long Run", "Upper body"]
    # squats: 2 × 60 s rest; plank: 30 s + 30 s rest → 3 min
    expected = {"date": day.isoformat(), "name": "Cadence · Upper body", "planned_min": 3}
    assert first == expected and again == expected

    # Web login only: the mobile one logs Jas's phone app out.
    assert coros.login_calls and all(call["skip_mobile"] is True for call in coros.login_calls)

    assert remove_scheduled_workout(CREDS, day, "Upper body") == 1
    assert sorted(coros.names()) == ["Runna Long Run", "Upper body"]
    assert remove_scheduled_workout(CREDS, day, "Upper body") == 0


def test_strength_exercises_are_listed_with_their_id_name_and_overview_on_the_sessions_one_sign_in(monkeypatch):
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import CorosSession, list_strength_exercises

    session = CorosSession(CREDS)
    listed = session.list_strength_exercises()
    session.schedule_strength_workout(_day(), "Legs", strength_exercises())

    # COROS's strength sport type is 4; ids come back as text, missing fields as "", id-less items are left out.
    assert coros.exercise_calls == [4]
    assert listed == [
        {"id": "426109", "name": "T1061", "overview": "sid_strength_squats"},
        {"id": "426110", "name": "T1062", "overview": "sid_strength_push_ups"},
        {"id": "426111", "name": "", "overview": ""},
    ]
    assert [call["skip_mobile"] for call in coros.login_calls] == [True]

    assert list_strength_exercises(CREDS) == listed


@pytest.mark.parametrize("copies, message", [(2, "duplicate entries"), (0, "not found after adding")])
def test_a_strength_workout_that_does_not_land_exactly_once_is_reported(monkeypatch, copies, message):
    coros = FakeCorosCalendar(copies=copies)
    coros.install(monkeypatch)

    from backend.coros_client import CorosWriteError, schedule_strength_workout

    with pytest.raises(CorosWriteError, match=f"schedule_strength_workout: {message}"):
        schedule_strength_workout(CREDS, _day(), "Upper body", strength_exercises())


def test_a_strength_workouts_rounds_reach_coros(monkeypatch):
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import schedule_strength_workout

    schedule_strength_workout(CREDS, _day(), "Upper body", strength_exercises(), sets=3)

    assert [call["sets"] for call in coros.strength_calls] == [3]


def test_a_strength_workout_with_no_exercises_is_refused_before_any_coros_call(monkeypatch):
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import schedule_strength_workout

    with pytest.raises(ValueError, match="no exercises"):
        schedule_strength_workout(CREDS, _day(), "Upper body", [])

    assert coros.strength_calls == [] and coros.raw_calls == []


def test_removal_matches_only_cadences_exact_name_on_that_day(monkeypatch):
    # [A1] (P0) every Cadence copy of that name goes; near-names, others' and other days' stay
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run", 1800)
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run", 1800)  # a leftover second copy
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run long", 3600)
    coros.add_existing(DAYS_AHEAD, "Easy run", 1800)
    coros.add_existing(DAYS_AHEAD + 1, "Cadence · Easy run", 1800)
    coros.install(monkeypatch)

    from backend.coros_client import remove_scheduled_workout

    assert remove_scheduled_workout(CREDS, _day(), "Easy run") == 2
    assert sorted(coros.names()) == ["Cadence · Easy run", "Cadence · Easy run long", "Easy run"]
    assert [entry["happenDay"] for entry in coros.entries if entry["name"] == "Cadence · Easy run"] == [
        int((_day() + timedelta(days=1)).strftime("%Y%m%d"))
    ]


def test_a_name_already_carrying_cadences_prefix_is_not_prefixed_twice(monkeypatch):
    # [A2] (P0) callers may pass the full name; the rerun still finds the entry
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run", 1800)
    coros.install(monkeypatch)

    from backend.coros_client import remove_scheduled_workout, schedule_run

    entry = schedule_run(CREDS, _day(), "Cadence · Easy run", STEPS)

    assert coros.add_calls == []
    assert entry == {"date": _day().isoformat(), "name": "Cadence · Easy run", "planned_min": 30}
    assert remove_scheduled_workout(CREDS, _day(), "Cadence · Easy run") == 1
    assert coros.names() == []


def test_a_run_coros_does_not_show_after_adding_is_reported(monkeypatch):
    # [A3] (P1) e.g. COROS renamed or dropped it: a fixed-message error, not a crash or a fake success
    coros = FakeCorosCalendar(copies=0)
    coros.install(monkeypatch)

    from backend.coros_client import CorosWriteError, schedule_run

    with pytest.raises(CorosWriteError, match="not found after adding"):
        schedule_run(CREDS, _day(), "Easy run", STEPS)


def test_off_lambda_home_is_left_alone_and_region_defaults_to_us(monkeypatch, tmp_path):
    # [A4] (P1) on the Mac coros-mcp keeps its usual folder; [A5] (P1) region `us` when unset
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    from backend.coros_client import schedule_run

    schedule_run({**CREDS, "COROS_REGION": ""}, _day(), "Easy run", STEPS)

    assert coros.env_at_login["HOME"] == str(tmp_path)
    assert coros.login_calls[0]["region"] == "us"


def test_listing_returns_only_cadence_entries_in_the_window(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD - 1, "Cadence · Before the window · 30 min", 1800)
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run · 30 min", 1800)
    coros.add_existing(DAYS_AHEAD, "Runna Easy 5k", 1800)
    coros.add_existing(DAYS_AHEAD + 2, "Easy run", 2400)  # Jas's own, same words without the prefix
    coros.add_existing(DAYS_AHEAD + 6, "Cadence · Long run · 60 min", 3600)
    coros.add_existing(DAYS_AHEAD + 7, "Cadence · After the window · 30 min", 1800)
    coros.install(monkeypatch)

    from backend.coros_client import list_cadence_workouts

    entries = list_cadence_workouts(CREDS, _day(), _day() + timedelta(days=6))

    assert entries == [
        {"date": _day().isoformat(), "name": "Cadence · Easy run · 30 min", "planned_min": 30},
        {"date": (_day() + timedelta(days=6)).isoformat(), "name": "Cadence · Long run · 60 min", "planned_min": 60},
    ]
    assert coros.login_calls[0]["skip_mobile"] is True


def test_one_session_signs_in_once_for_a_list_an_add_and_a_remove(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_existing(DAYS_AHEAD, "Cadence · Easy run · 30 min", 1800)
    coros.add_existing(DAYS_AHEAD, "Runna Easy 5k", 1800)
    coros.install(monkeypatch)
    later = _day() + timedelta(days=1)

    from backend.coros_client import CorosSession

    session = CorosSession(CREDS)
    listed = session.list_cadence_workouts(_day(), later)
    added = session.schedule_run(later, "Easy run · 30 min", STEPS)
    removed = session.remove_scheduled_workout(_day(), "Easy run · 30 min")

    assert listed == [{"date": _day().isoformat(), "name": "Cadence · Easy run · 30 min", "planned_min": 30}]
    assert added == {"date": later.isoformat(), "name": "Cadence · Easy run · 30 min", "planned_min": 30}
    assert removed == 1
    assert [(e["happenDay"], e["name"]) for e in sorted(coros.entries, key=lambda e: e["name"])] == [
        (int(later.strftime("%Y%m%d")), "Cadence · Easy run · 30 min"),
        (int(_day().strftime("%Y%m%d")), "Runna Easy 5k"),
    ]
    assert [call["skip_mobile"] for call in coros.login_calls] == [True]



def test_a_session_reads_daily_records_for_the_days_asked_on_its_one_sign_in(monkeypatch):
    # [A10] The nightly adjustment reads the last 7 days' signals on the same sign-in as the calendar.
    coros = FakeCorosCalendar()
    coros.daily_records = [daily_record(_day(), sleep_hrv=48.0, baseline=52.0, interval_list=(44, 49, 55, 60),
                                        rhr=58, training_load=31, training_load_ratio=0.9)]
    coros.install(monkeypatch)
    first = _day() - timedelta(days=6)

    from backend.coros_client import CorosSession

    session = CorosSession(CREDS)
    session.list_cadence_workouts(first, _day())
    daily = session.list_daily_records(first, _day())

    assert coros.daily_calls == [(first.strftime("%Y%m%d"), _day().strftime("%Y%m%d"))]
    assert daily == [{"date": _day().isoformat(), "sleep_hrv": 48.0, "hrv_baseline": 52.0,
                      "hrv_range": [44, 49, 55, 60], "rhr": 58, "training_load": 31, "load_ratio": 0.9}]
    assert len(coros.login_calls) == 1

def test_listing_activities_pages_past_one_page_and_keeps_only_melbournes_day(monkeypatch):
    coros = FakeCorosCalendar()
    today = [coros.add_activity(0, minutes=20 + n % 5, hour=6 + n % 15) for n in range(35)]
    coros.add_activity(-1, hour=23)  # late yesterday in Melbourne: same UTC date as this morning
    coros.add_activity(1, hour=1)
    coros.install(monkeypatch)

    from backend.coros_client import list_activities

    activities = list_activities(CREDS, datetime.now(MELBOURNE).date())

    assert sorted(a["activity_id"] for a in activities) == sorted(today)
    assert {a["sport_type"] for a in activities} == {100}
    assert {page for _, _, page in coros.activity_calls} == {1, 2}


UNNAMED_SPORTS = [(100, "Running"), (101, "Indoor run"), (9999, "Workout"), (None, "Workout")]


def test_listed_activities_name_indoor_runs_and_fall_back_to_workout_for_unnamed_sports(monkeypatch):
    # coros-mcp has no name for 101 and calls unknown types `Sport <n>`; Cadence names them.
    coros = FakeCorosCalendar()
    for hour, (sport_type, _) in enumerate(UNNAMED_SPORTS, start=6):
        coros.add_activity(0, sport_type=sport_type, hour=hour, activity_id=f"act-{sport_type}")
    coros.install(monkeypatch)

    from backend.coros_client import list_activities

    activities = list_activities(CREDS, datetime.now(MELBOURNE).date())

    assert {a["activity_id"]: a["sport_name"] for a in activities} == {
        f"act-{sport_type}": name for sport_type, name in UNNAMED_SPORTS
    }


@pytest.mark.parametrize(
    "duration_seconds, duration_s",
    [(1860, 1860), (1860.6, 1861), ("1799.4", 1799), (None, None), ("", None), ("n/a", None), (float("inf"), None),
     (float("nan"), None)],
)
def test_listed_activities_carry_whole_seconds_or_none_when_coros_sends_no_number(
    monkeypatch, duration_seconds, duration_s
):
    # [A1] The nightly check saves these seconds as actual_duration_s; a bad value must not fail the read.
    coros = FakeCorosCalendar()
    coros.add_activity(0)
    coros.activities[0].duration_seconds = duration_seconds
    coros.install(monkeypatch)

    from backend.coros_client import list_activities

    [activity] = list_activities(CREDS, datetime.now(MELBOURNE).date())

    assert activity["duration_s"] == duration_s


def test_linked_activity_ids_come_from_todays_cadence_entries_only(monkeypatch):
    today = datetime.now(MELBOURNE).date()
    ymd, tomorrow = int(today.strftime("%Y%m%d")), int((today + timedelta(days=1)).strftime("%Y%m%d"))
    entities = [  # (idInPlan, happenDay, labelId or None for no key)
        ("1", ymd, 476193820551), ("2", ymd, "476193820552"), ("3", ymd, None), ("4", ymd, 0), ("5", ymd, ""),
        ("6", tomorrow, 476193820556),
        ("7", ymd, 476193820557),  # a second entry with entry 1's name: the first link wins
    ]
    names = {"1": "Cadence · Easy run · 30 min", "2": "Runna Easy 5k", "3": "Cadence · Strides · 10 min",
             "4": "Cadence · Walk · 40 min", "5": "Cadence · Hills · 25 min", "6": "Cadence · Long run · 60 min",
             "7": "Cadence · Easy run · 30 min"}
    coros = FakeCorosCalendar()
    coros.raw_schedule = {
        "id": FakeCorosCalendar.PLAN_ID,
        "entities": [
            {"happenDay": day, "idInPlan": pid, "planProgramId": pid, "planId": FakeCorosCalendar.PLAN_ID,
             "executeStatus": 0 if label in (None, 0, "") else 2, **({} if label is None else {"labelId": label})}
            for pid, day, label in entities
        ],
        "programs": [{"idInPlan": pid, "name": name, "duration": 1800} for pid, name in names.items()],
    }
    coros.install(monkeypatch)

    from backend.coros_client import CorosSession

    linked = CorosSession(CREDS).list_linked_activity_ids(today)

    assert linked == {"Cadence · Easy run · 30 min": "476193820551"}


# --- Reading for the planner (CorosReader) ---------------------------------------------


def _ymd(offset):
    return (melbourne_today() + timedelta(days=offset)).strftime("%Y%m%d")


def _read(coros, monkeypatch):
    from backend.coros_client import CorosReader

    coros.install(monkeypatch)
    return CorosReader(CREDS["COROS_EMAIL"], CREDS["COROS_PASSWORD"], "us").read(melbourne_today())


def test_reader_reads_28_days_and_next_7_without_mobile_login(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_activity(-3, minutes=30, distance_km=2.4, name="Morning run")
    coros.daily_records = [daily_record(melbourne_today() - timedelta(days=1), sleep_hrv=48.0, baseline=52.0,
                                        interval_list=None, rhr=58, training_load=31, training_load_ratio=0.9)]
    coros.add_existing(2, "Easy 30", 1800)
    coros.add_existing(20, "Later", 1800)  # outside the plan week

    data = _read(coros, monkeypatch)

    assert [(c["region"], c["skip_mobile"]) for c in coros.login_calls] == [("us", True)]
    assert coros.activity_calls == [(_ymd(-28), _ymd(-1), 1)]
    assert coros.daily_calls == [(_ymd(-28), _ymd(-1))]
    assert coros.raw_calls == [(_ymd(1), _ymd(7))]
    assert data == {
        "activities": [
            {"date": melbourne_day(-3),"sport_name": "Running", "minutes": 30, "distance_km": 2.4, "avg_hr": 135,
             "max_hr": 150, "training_load": 30, "name": "Morning run"}
        ],
        "daily": [{"date": melbourne_day(-1),"sleep_hrv": 48.0, "hrv_baseline": 52.0, "hrv_range": None, "rhr": 58,
                   "training_load": 31, "load_ratio": 0.9}],
        "planned": [{"date": melbourne_day(2),"name": "Easy 30", "planned_min": 30}],
        "sleep_available": False,
    }
    json.dumps(data)  # JSON-safe


def test_reader_names_indoor_runs_and_falls_back_to_workout_for_unnamed_sports(monkeypatch):
    coros = FakeCorosCalendar()
    for offset, (sport_type, _) in enumerate(UNNAMED_SPORTS, start=-len(UNNAMED_SPORTS)):
        coros.add_activity(offset, sport_type=sport_type, name=f"activity {sport_type}")

    data = _read(coros, monkeypatch)

    assert {a["name"]: a["sport_name"] for a in data["activities"]} == {
        f"activity {sport_type}": name for sport_type, name in UNNAMED_SPORTS
    }


def test_reader_follows_pages_until_total(monkeypatch):
    coros = FakeCorosCalendar()
    for _ in range(45):
        coros.add_activity(-3)
    data = _read(coros, monkeypatch)
    assert len(data["activities"]) == 45
    assert [page for _, _, page in coros.activity_calls] == [1, 2]


def test_reader_page_cap_stops_a_runaway_total(monkeypatch):
    coros = FakeCorosCalendar()
    for _ in range(400):
        coros.add_activity(-3)
    coros.reported_total = 10_000
    data = _read(coros, monkeypatch)
    assert len(data["activities"]) == 300
    assert len(coros.activity_calls) == 10


def test_reader_tolerates_missing_fields_and_sorts_by_date(monkeypatch):
    coros = FakeCorosCalendar()
    coros.add_activity(-2, name="run 1")
    coros.add_activity(-5, name="run 3")
    coros.add_activity(-1, name="run 2")
    coros.activities[-1].start_time = None
    data = _read(coros, monkeypatch)
    assert [a["name"] for a in data["activities"]] == ["run 2", "run 3", "run 1"]
    assert data["activities"][0]["date"] is None and data["activities"][0]["distance_km"] is None
    json.dumps(data)


def test_reader_calendar_window_join_and_estimated_time(monkeypatch):
    # Only entries in tomorrow..+6 are kept; str and int idInPlan join; estimatedTime is the fallback.
    coros = FakeCorosCalendar()
    coros.raw_schedule = {
        "entities": [
            {"happenDay": _ymd(7), "idInPlan": "7"},
            {"happenDay": int(_ymd(1)), "idInPlan": 5},
            {"happenDay": int(_ymd(0)), "idInPlan": 5},  # today: outside the plan week
            {"happenDay": int(_ymd(8)), "idInPlan": 5},  # +8: outside
            {"happenDay": int(_ymd(3)), "idInPlan": 99},  # no program
        ],
        "programs": [{"idInPlan": "5", "name": "Easy", "duration": 1500},
                     {"idInPlan": 7, "name": "Long", "estimatedTime": 2700}],
    }
    data = _read(coros, monkeypatch)
    assert data["planned"] == [
        {"date": melbourne_day(1), "name": "Easy", "planned_min": 25},
        {"date": melbourne_day(3), "name": None, "planned_min": None},
        {"date": melbourne_day(7), "name": "Long", "planned_min": 45},
    ]


@pytest.mark.parametrize("detail, expected", [
    (None, RUN_LAP_SPLITS),  # the real reply: cm and hundredths of a second, short last km
    ({"lapList": []}, []),
    ({}, []),  # [A6] a reply without lapList reads as no laps
    ({"lapList": [RUN_LAP_DETAIL["lapList"][1]]}, []),  # only the whole-run lap: no 1 km laps
    # [A1] the whole-run group first: the 1 km group is still the one read
    ({"lapList": list(reversed(RUN_LAP_DETAIL["lapList"]))}, RUN_LAP_SPLITS),
    # no 1 km laps (a structured workout's per-step laps, or miles): laps are cut into km, a lap a km
    # ends inside sharing its time by distance; the whole-run lap is never the one cut
    ({"lapList": [RUN_LAP_DETAIL["lapList"][1], {"lapDistance": 0, "type": 1, "lapItemList": [
        {"distance": 150000, "time": 90000}, {"distance": 70000, "time": 49000}]}]},
     [{"km": 1.0, "seconds": 600}, {"km": 1.0, "seconds": 650}, {"km": 0.2, "seconds": 140}]),
    # [A4] one long step lap spans several km, and a km's time comes from the laps it crosses
    ({"lapList": [{"lapDistance": 0, "type": 1, "lapItemList": [
        {"distance": 250000, "time": 150000}, {"distance": 30000, "time": 21000},
        {"distance": 70000, "time": 49000}]}]},
     [{"km": 1.0, "seconds": 600}, {"km": 1.0, "seconds": 600}, {"km": 1.0, "seconds": 650},
      {"km": 0.5, "seconds": 350}]),
    # [A1] a zero-length lap the watch closed at the stop is left out
    ({"lapList": [{"lapDistance": 100000, "type": 2, "lapItemList": [
        {"distance": 100000, "time": 62000}, {"distance": 0, "time": 300}]}]}, [{"km": 1.0, "seconds": 620}]),
])
def test_activity_splits_are_per_km_in_km_and_seconds_from_the_watchs_laps(monkeypatch, detail, expected):
    coros = FakeCorosCalendar()
    if detail is not None:
        coros.activity_details["act-1"] = detail
    coros.install(monkeypatch)

    from backend.coros_client import CorosSession

    assert CorosSession(CREDS).list_activity_splits("act-1", 101) == expected
    assert coros.detail_calls == [("act-1", 101)]
