import copy
import json

import pytest

from backend.workout_steps import coros_steps
from tests.support.core_rows import seed_user_with_plan
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, STORED_COROS, STORED_LOGIN_KEYS, store_logins_from
from tests.support.fake_coros_api import (
    BENCHMARK_EFFORT_CM,
    BENCHMARK_EFFORT_M,
    BENCHMARK_LAP_DETAIL,
    BENCHMARK_STEPS,
    BENCHMARK_STEPS_JSON,
    RUN_LAP_DETAIL,
    FakeCorosCalendar,
    melbourne_day,
)

CREDS = SECRET_WITH_OLD_LOGINS


def _laps(edit=None):
    """BENCHMARK_LAP_DETAIL's lap groups, with `edit(structured_group_laps)` applied to the per-step group."""
    groups = copy.deepcopy(BENCHMARK_LAP_DETAIL["lapList"])
    if edit:
        edit(groups[1]["lapItemList"])
    return groups


def _set_effort(**fields):
    return lambda laps: laps[2].update(fields)


_TWO_STEADY_STEPS = json.dumps(BENCHMARK_STEPS + [step for step in BENCHMARK_STEPS if step["name"] == "Steady run"])


# A repeat block before the steady step: 5 min walk, 2 × (1 min easy run, 2 min easy walk), steady 5 min, 5 min walk.
# Flattened that's 7 steps, with the effort 6th (index 5), not 3rd.
_REPEAT_STEPS = coros_steps([
    {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]},
    {"repeat": 2, "steps": [{"kind": "run", "effort": "easy", "duration_s": 60},
                            {"kind": "walk", "effort": "easy", "duration_s": 120}]},
    {"repeat": 1, "steps": [{"kind": "run", "effort": "steady", "duration_s": 300},
                            {"kind": "walk", "effort": "easy", "duration_s": 300}]},
], None)  # time-only steps (no heart-rate values): the benchmark is found by name and length alone
_REPEAT_LAPS = [
    {"lapDistance": 0, "type": 1, "lapItemList": [
        {"lapIndex": i + 1, "distance": cm, "time": t}
        for i, (cm, t) in enumerate([(40000, 30000), (20000, 6000), (15000, 12000), (20000, 6000),
                                      (15000, 12000), (90420, 30000), (40000, 30000)])
    ]},
    {"lapDistance": 270420, "type": -1, "lapItemList": [{"lapIndex": 1, "distance": 270420, "time": 126000}]},
]


@pytest.mark.parametrize(
    "lap_groups, steps_json, expected",
    [
        (_laps(), BENCHMARK_STEPS_JSON, BENCHMARK_EFFORT_M),  # 81260 cm → 813 m
        (_laps(_set_effort(time=29800)), BENCHMARK_STEPS_JSON, BENCHMARK_EFFORT_M),  # 298 s: within 2 s
        (_REPEAT_LAPS, json.dumps(_REPEAT_STEPS), 904),  # effort counted after the repeat is expanded
        (_laps(), json.dumps(coros_steps([{"repeat": 1, "steps": [
            {"kind": "run", "effort": "easy", "duration_s": 1260}]}], None)), None),  # no steady step
        (_laps(), _TWO_STEADY_STEPS, None),  # two steady steps
        (_laps(lambda laps: laps.pop()), BENCHMARK_STEPS_JSON, None),  # stopped before the cool-down
        (_laps(lambda laps: laps.insert(2, {"lapIndex": 9, "distance": 1000, "time": 600})),
         BENCHMARK_STEPS_JSON, None),  # a lap button press: one lap too many
        (_laps(_set_effort(time=29000)), BENCHMARK_STEPS_JSON, None),  # effort lap of 290 s
        (_laps(_set_effort(distance=0)), BENCHMARK_STEPS_JSON, None),  # no distance
        (copy.deepcopy(RUN_LAP_DETAIL["lapList"]), BENCHMARK_STEPS_JSON, None),  # only 1 km and whole-run laps
        # [A1] the ±2 s edges: exactly 302 s counts, a hundredth past either edge doesn't
        (_laps(_set_effort(time=30200)), BENCHMARK_STEPS_JSON, BENCHMARK_EFFORT_M),
        (_laps(_set_effort(time=30201)), BENCHMARK_STEPS_JSON, None),
        (_laps(_set_effort(time=29799)), BENCHMARK_STEPS_JSON, None),
        # [A2] a second per-step-like group (auto-laps set in miles): not exactly one candidate group
        (_laps() + [{"lapDistance": 160934, "type": 2, "lapItemList": [
            {"lapIndex": 1, "distance": 160934, "time": 90000}]}], BENCHMARK_STEPS_JSON, None),
        # [A3] a benchmark row with no or unreadable steps, and a reply with no laps at all
        (_laps(), None, None),
        (_laps(), "not json", None),
        ([], BENCHMARK_STEPS_JSON, None),
    ],
    ids=["matching layout", "within tolerance", "repeat before the effort", "no steady step",
         "two steady steps", "fewer laps than steps", "extra lap", "effort too short", "zero distance",
         "ordinary run layout", "exactly 302 s", "just over 302 s", "just under 298 s", "two step groups",
         "no steps", "unreadable steps", "no lap groups"],
)
def test_the_5_minute_distance_is_read_from_the_effort_lap_only_when_the_layout_matches_the_plan_exactly(
    lap_groups, steps_json, expected
):
    from backend.benchmark_results import benchmark_distance_m

    assert benchmark_distance_m(lap_groups, steps_json) == expected



def _by_run(lines):
    """The command's output lines under each `run: <title>` heading, by title."""
    runs = {}
    for line in lines:
        if line.startswith("run: "):
            title = line.removeprefix("run: ")
            runs[title] = []
        elif runs:
            runs[title].append(line)
    return runs


def test_the_command_prints_a_days_lap_layout_without_distances_and_saves_only_a_benchmarks_result(
    backend_db, monkeypatch, capsys
):
    # An ordinary run: its layout, then nothing saved. A benchmark: --dry-run writes nothing, a save writes the
    # value, a rerun writes the same one, and a later run of the command that finds no match keeps it.
    database, backend_name, _, _ = backend_db
    from backend import benchmark_results

    day = melbourne_day(-1)
    coros = FakeCorosCalendar()
    coros.add_activity(-1, activity_id="easy", hour=7)
    coros.add_activity(-1, activity_id="bench", hour=17)
    coros.activity_details["bench"] = BENCHMARK_LAP_DETAIL
    coros.install(monkeypatch)
    user_id, _ = seed_user_with_plan(
        database,
        dict(workout_id="easy", day=day, status="done", coros_activity_id="easy", plan_id=None),
        dict(workout_id="bench", day=day, status="done", coros_activity_id="bench", title="5-min benchmark",
             session_type="benchmark", steps_json=BENCHMARK_STEPS_JSON),
    )
    monkeypatch.setattr(benchmark_results, "connect", lambda secrets: database)
    monkeypatch.setattr(benchmark_results, "get_secrets", lambda: dict(CREDS))
    store_logins_from(database, STORED_LOGIN_KEYS)  # not the secret's old login, so the test can tell them apart

    def run(*flags):
        benchmark_results.main(["--date", day, "--user-id", user_id, *flags])
        out = capsys.readouterr().out
        for digits in (str(BENCHMARK_EFFORT_M), str(BENCHMARK_EFFORT_CM), "812.6", "2410", "2200"):
            assert digits not in out
        return out.splitlines()

    def saved():
        rows = database.execute("SELECT id, benchmark_distance_m AS m FROM workouts WHERE user_id = ?", (user_id,))
        return {r["id"]: r["m"] for r in rows}

    out = _by_run(run("--dry-run"))
    assert out["Easy run"] == [
        "type=2 lapDistance=1 km laps=3 keys=avgHr,avgPace,distance,lapIndex,pauseTime,time,totalDistance",
        "  5 min: no no no",
        "type=-1 lapDistance=other laps=1 keys=avgHr,distance,lapIndex,pauseTime,time",
        "  5 min: no",
        "not a benchmark: nothing saved",
    ], backend_name
    assert out["5-min benchmark"] == [
        "type=2 lapDistance=1 km laps=3 keys=distance,lapIndex,time",
        "  5 min: no no no",
        "type=1 lapDistance=0 laps=5 keys=distance,lapIndex,time",
        "  5 min: yes no yes no yes",
        "type=-1 lapDistance=other laps=1 keys=distance,lapIndex,time",
        "  5 min: no",
        "planned steps: 5",
        "5-min steady step: step 3",
        "benchmark: would save",
    ]
    assert saved() == {"easy": None, "bench": None}
    assert {c["email"] for c in coros.login_calls} == {STORED_COROS["email"]}  # [A6] never the secret's login

    for _ in range(2):  # a rerun saves the same value
        assert _by_run(run())["5-min benchmark"][-1] == "benchmark: saved"
        assert saved() == {"easy": None, "bench": BENCHMARK_EFFORT_M}

    coros.activity_details["bench"] = RUN_LAP_DETAIL  # no per-step laps any more: nothing found, nothing cleared
    assert _by_run(run())["5-min benchmark"][-1] == "benchmark: no 5-minute lap"
    assert saved() == {"easy": None, "bench": BENCHMARK_EFFORT_M}

    coros.activity_details["bench"] = {"lapList": [None]}  # a reply shaped unexpectedly: named by type, value kept
    assert _by_run(run())["5-min benchmark"] == ["laps: not available (AttributeError)"]
    assert saved() == {"easy": None, "bench": BENCHMARK_EFFORT_M}
