"""The nightly adjustment (`backend/plan_adjustment.py`): ask Claude whether tonight's plan needs changing.
The preview prints the decision for example nights; `adjust_tonight` builds tonight's data from the database
and saves the checked changes.

Seam: `adjust_plan(creds, situation, client=...)`, `format_adjustment(result)` and
`adjust_tonight(database, creds, user_id, today, comparison, client=..., now=...)`. Only the system
boundaries are faked: the Claude client and Turso.
"""

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import db, plan_adjustment, plan_validation
from backend.plan_validation import check_adjustment
from backend.recovery_signals import EASABLE_SESSION_TYPES, RECOVERY_EASY_DAYS, save_daily_signals
from backend.workout_comparison import DayComparison, WorkoutOutcome
from backend.workout_planner import ADJUSTMENT_JSON_SCHEMA
from backend.workout_steps import block_seconds, coros_steps
from tests.support.core_rows import feedback_row, new_id, plan_row, running_check_in_row, seed_user_with_plan
from tests.support.core_rows import strength_workout_row
from tests.support.core_rows import JAS_BANDS, JAS_HEART_RATE, save_adjustment, set_heart_rate, user_row, workout_row
from tests.support.core_rows import save_pace_change
from tests.support.fake_claude_client import FakeClient, RunsDuringCall, SavesAdjustmentDuringCall, tagged_block
from tests.support.fake_coros_api import COROS_CREDS, easy_run_steps
from tests.support.frozen_clock import frozen_datetime
from tests.support.plan_replies import (
    change, easy_run_workout, sample_adjustment, sample_plan, sample_situation, walk_run_workout,
)

CREDS = {"CLAUDE_API_KEY": "sk-test-not-real"}

SITUATION = sample_situation()

MOVED = sample_adjustment()

NO_CHANGE = dict(sample_adjustment(no_change=True), summary="All on track.")


@pytest.mark.parametrize(
    "client_kwargs, ok, status, adjustment",
    [
        ({"text": json.dumps(MOVED)}, True, "ok", MOVED),
        ({"text": json.dumps(NO_CHANGE)}, True, "ok", NO_CHANGE),
        ({"stop_reason": "refusal", "content": []}, False, "refusal", None),
        ({"text": "{", "stop_reason": "max_tokens"}, False, "max_tokens", None),
        ({"text": "{not json"}, False, "malformed", None),
        ({"text": "[]"}, False, "malformed", None),
        ({"text": json.dumps(dict(MOVED, no_change=True))}, False, "invalid", None),
        ({"error": RuntimeError("boom")}, False, "api_error", None),
    ],
    ids=["moved", "no_change", "refusal", "max_tokens", "bad_json", "non_object", "rule_broken", "api_error"],
)
def test_adjust_plan_returns_the_decision_or_a_failure_status_and_prints_it_without_raising(
        client_kwargs, ok, status, adjustment):
    client = FakeClient(**client_kwargs)

    result = plan_adjustment.adjust_plan(CREDS, SITUATION, client=client)

    assert (result["ok"], result["status"]) == (ok, status), result
    assert isinstance(result["duration_ms"], int)
    # One request (two when a bad reply is retried), shaped by the adjustment schema, carrying tonight's data.
    assert len(client.calls) == (2 if status in ("malformed", "invalid") else 1)
    request = client.calls[0]
    assert request["output_config"]["format"]["schema"] == ADJUSTMENT_JSON_SCHEMA
    assert "<nightly_data>" in request["messages"][0]["content"]

    out = plan_adjustment.format_adjustment(result)
    if ok:
        assert result["adjustment"] == adjustment
        assert result["usage"] == {"input_tokens": 4200, "output_tokens": 1900}
        assert "Nothing was saved" in out
        if adjustment["no_change"]:
            assert "No change" in out and "All on track." in out
        else:
            change = adjustment["changes"][0]
            assert "move" in out and "missed" in out and change["from_date"] in out and change["date"] in out
            assert f"why: {change['reason']}" in out
    else:
        assert "adjustment" not in result
        assert status in out
        assert all(problem in out for problem in result.get("problems", []))


# [A6] A retry that ends on a stop (refusal, max_tokens) reports that stop, not the first reply's problems,
# with both calls' usage and no adjustment.
@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_adjust_plan_reports_a_stop_on_its_retry_and_returns_no_adjustment(stop):
    client = FakeClient(texts=[json.dumps(dict(MOVED, no_change=True)), "{"], stop_reasons=["end_turn", stop])

    result = plan_adjustment.adjust_plan(CREDS, SITUATION, client=client)

    assert (result["ok"], result["status"], len(client.calls)) == (False, stop, 2), result
    assert "adjustment" not in result
    assert result["usage"] == {"input_tokens": 8400, "output_tokens": 3800}


def test_adjust_plan_without_a_claude_key_is_an_api_error_not_a_crash():
    result = plan_adjustment.adjust_plan({}, SITUATION)

    assert (result["ok"], result["status"], result["error_type"]) == (False, "api_error", "KeyError")
    assert isinstance(result["duration_ms"], int)


def _eases_soon(night: dict) -> bool:
    """Whether the night holds something poor recovery eases within the nightly check's easy days."""
    last = date.fromisoformat(night["today"]) + timedelta(days=RECOVERY_EASY_DAYS)
    return any(item["session_type"] in EASABLE_SESSION_TYPES for item in night["upcoming"]
               if date.fromisoformat(item["date"]) <= last)


@pytest.mark.parametrize("today", [date(2026, 11, 23) + timedelta(days=offset) for offset in range(7)],
                         ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_example_situations_cover_each_rule_and_only_the_cycle_nights_carry_cycle_data(today):
    nights = plan_adjustment.example_situations(today)

    assert set(nights) == {"normal", "missed_run", "period_soon", "low_recovery", "sunday_review",
                           "skipped_too_busy", "skipped_not_up_to_it", "skipped_injury", "back_after_break",
                           "missed_hard_friday", "period_soon_low_hrv", "low_sleep_hrv_two_nights"}
    assert {name for name, night in nights.items() if "cycle" in night} == {
        "period_soon", "period_soon_low_hrv", "missed_hard_friday"}
    for name, night in nights.items():
        first = date.fromisoformat(night["today"])
        sunday = first.weekday() == 6
        missed = any(outcome["status"] in ("missed", "skipped") for outcome in night["today_outcomes"])
        # Poor recovery flags the night only with a hard session or long run to ease in the next 3 days.
        easable = night["recovery"]["poor"] and _eases_soon(night)
        assert night["is_sunday"] is sunday, name
        # Every rule's night is one the nightly check sends to the planner: a Sunday, a miss, a skip, a long break
        # or poor recovery with something to ease.
        if name != "normal":
            assert sunday or missed or easable or "return_from_break" in night, name
        assert all(night["today"] < item["date"] for item in night["upcoming"]), name
        assert all(outcome["workout_id"] for outcome in night["today_outcomes"]), name
        # [A2] The coming week is tomorrow + 6 days, each item carries its week, and it keeps a rest day.
        first = date.fromisoformat(night["today"])
        days = [date.fromisoformat(item["date"]) for item in night["upcoming"]]
        assert all(first < day <= first + timedelta(days=7) for day in days), name
        assert all("week" in item for item in night["upcoming"]), name
        assert len(set(days)) < 7, name
        assert night["recovery"]["poor"] is (
            name in ("low_recovery", "period_soon_low_hrv", "low_sleep_hrv_two_nights")), name
    # [A2] The cycle and recovery nights hold a hard session for the rule to ease.
    for name in ("period_soon", "low_recovery"):
        assert {"intervals", "fartlek"} & {item["session_type"] for item in nights[name]["upcoming"]}, name
    assert nights["period_soon"]["is_sunday"] and nights["sunday_review"]["is_sunday"]
    assert any(outcome["status"] == "missed" for outcome in nights["missed_run"]["today_outcomes"])
    assert any(outcome["status"] == "missed" for outcome in nights["low_recovery"]["today_outcomes"])
    # One skip night per reason, each with intervals ahead for the easing rules.
    for reason in ("too-busy", "not-up-to-it", "injury"):
        night = nights[f"skipped_{reason.replace('-', '_')}"]
        assert [(o["status"], o["skip_reason"]) for o in night["today_outcomes"]] == [("skipped", reason)]
        assert "intervals" in {item["session_type"] for item in night["upcoming"]}
    back = nights["back_after_break"]
    assert back["return_from_break"]["days_off"] >= 14 and "intervals" in {i["session_type"] for i in back["upcoming"]}
    # The low recovery night holds intervals within the days it must keep easy.
    low = nights["low_recovery"]
    assert low["recovery"]["signs"] == ["hrv_low", "load_ratio_high"]
    assert _eases_soon(low)

    def on(night: dict, weekday: int) -> list[tuple[str, int]]:
        """The night's upcoming (session type, plan week) on the first `weekday` after its today."""
        first = date.fromisoformat(night["today"])
        day = first + timedelta(days=(weekday - first.weekday()) % 7 or 7)
        return [(item["session_type"], item["week"]) for item in night["upcoming"] if item["date"] == day.isoformat()]

    # A hard session missed on a Friday in the follicular phase, with the long run on Sunday and Saturday free
    # for a move; next Wednesday's intervals sit in the next Mon–Sun plan week.
    friday = nights["missed_hard_friday"]
    assert date.fromisoformat(friday["today"]).weekday() == 4
    assert [(o["status"], o["session_type"]) for o in friday["today_outcomes"]] == [("missed", "intervals")]
    assert friday["cycle"]["phase"] == "follicular" and not friday["recovery"]["poor"]
    assert on(friday, 5) == []
    assert on(friday, 6) == [("long_easy_run", 3)]
    assert on(friday, 2) == [("intervals", 4)]
    # Period due in 2 days, late luteal, HRV down 3 nights: a Wednesday with intervals on Friday.
    period = nights["period_soon_low_hrv"]
    assert date.fromisoformat(period["today"]).weekday() == 2
    assert period["cycle"] == {"phase": "luteal", "period_expected_in_days": 2}
    assert period["recovery"]["signs"] == ["hrv_low"]
    assert [session for session, _ in on(period, 4)] == ["intervals"]
    # Low sleep HRV on the last two nights only: poor on HRV alone, intervals within the next 3 days.
    sleep = nights["low_sleep_hrv_two_nights"]
    assert "cycle" not in sleep
    assert sleep["recovery"]["signs"] == ["hrv_low"]
    assert _eases_soon(sleep)


# [A1] Each new example night lets the checks pass the coach's right answer and refuse a wrong one, so the paid
# preview shows the coach's judgement rather than "Nothing was saved".
_NIGHTS = plan_adjustment.example_situations(date(2026, 11, 23))  # Fri 27 Nov, Wed 25 Nov, Mon 23 Nov
_EASY_RUN = easy_run_workout(date(2026, 11, 27), 3, 20)


@pytest.mark.parametrize("name, reply, passes", [
    ("missed_hard_friday", sample_adjustment(change("move", "w-today", "2026-11-27", "2026-11-28")), True),
    # Monday puts two hard sessions in the next Mon–Sun week and three run days in a row.
    ("missed_hard_friday", sample_adjustment(change("move", "w-today", "2026-11-27", "2026-11-30")), False),
    ("period_soon_low_hrv", sample_adjustment(
        change("modify", "w-2", "2026-11-27", "2026-11-27", workout=_EASY_RUN, kind="period")), True),
    ("period_soon_low_hrv", sample_adjustment(no_change=True), False),
    ("low_sleep_hrv_two_nights", sample_adjustment(
        change("modify", "w-2", "2026-11-25", "2026-11-25", workout=dict(_EASY_RUN, date="2026-11-25"),
               kind="fatigue")), True),
    ("low_sleep_hrv_two_nights", sample_adjustment(no_change=True), False),
], ids=["friday-to-saturday", "friday-to-monday", "period-eased", "period-unchanged", "sleep-eased",
        "sleep-unchanged"])
def test_new_example_nights_accept_the_expected_coach_answer_and_refuse_a_wrong_one(name, reply, passes):
    assert (check_adjustment(reply, _NIGHTS[name]) == []) is passes, check_adjustment(reply, _NIGHTS[name])


@pytest.fixture
def fake_claude(env_claude_key, monkeypatch):
    """main with CLAUDE_API_KEY from the environment, and adjust_plan recorded instead of sent."""
    calls, replies = [], []
    monkeypatch.setattr(plan_adjustment, "adjust_plan",
                        lambda creds, situation: calls.append((creds, situation)) or replies.pop(0))
    return calls, replies


@pytest.mark.parametrize("argv", [[], ["nope"]], ids=["no_argument", "unknown"])
def test_main_without_a_scenario_lists_them_and_calls_nothing(fake_claude, capsys, argv):
    calls, _ = fake_claude

    assert plan_adjustment.main(argv) == 2

    assert calls == []
    out = capsys.readouterr().out
    assert "missed_run" in out and "all" in out


@pytest.mark.parametrize("second_ok, code", [(True, 0), (False, 1)], ids=["all_ok", "one_failed"])
def test_main_all_asks_once_per_example_and_exits_by_result(fake_claude, capsys, second_ok, code):
    calls, replies = fake_claude
    ok = {"ok": True, "status": "ok", "adjustment": NO_CHANGE, "usage": {}, "duration_ms": 1}
    failed = {"ok": False, "status": "refusal", "error_type": "refusal", "usage": {}, "duration_ms": 1}
    nights = len(plan_adjustment.example_situations(date.today()))
    replies += [ok, ok if second_ok else failed] + [ok] * (nights - 2)

    assert plan_adjustment.main(["all"]) == code

    assert len(calls) == nights
    assert {creds["CLAUDE_API_KEY"] for creds, _ in calls} == {"sk-from-env"}
    assert capsys.readouterr().out.count("Nothing was saved") == (nights if second_ok else nights - 1)


EASY_30 = {
    "date": "2026-11-27", "week": 1, "session_type": "easy_run", "title": "Easy run 30 min", "duration_min": 30,
    "hr_target": "below 140 bpm",
    "blocks": [{"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]}],
    "why_today": "Your period is due soon, so this stays easy.",
}


# [A1] An add or modify prints the new workout (minutes, HR target, title) and a "-" when there's no from date.
def test_format_adjustment_prints_the_new_workout_for_an_add_or_modify():
    adjustment = {"no_change": False, "summary": "Eased the week.", "changes": [
        {"action": "modify", "kind": "period", "workout_id": "w-2", "from_date": "2026-11-27", "date": "2026-11-27",
         "workout": EASY_30, "reason": EASY_30["why_today"]},
        {"action": "add", "kind": "reschedule", "workout_id": "", "from_date": "", "date": "2026-11-28",
         "workout": dict(EASY_30, date="2026-11-28"), "reason": "A short easy run keeps the week ticking."},
    ]}

    out = plan_adjustment.format_adjustment({"ok": True, "adjustment": adjustment, "usage": {}, "duration_ms": 1})

    assert "modify period 2026-11-27 → 2026-11-27  w-2" in out
    assert "add reschedule - → 2026-11-28" in out
    assert "Fri 11-27" in out and "Sat 11-28" in out
    assert out.count("below 140 bpm") == 2 and out.count("Easy run 30 min") == 2
    assert "No change" not in out and "Summary: Eased the week." in out


# [A3] One night by name: one call, for that night, dated from Melbourne's today (not UTC's).
def test_main_with_one_name_asks_once_for_that_night_dated_in_melbourne(fake_claude, monkeypatch):
    calls, replies = fake_claude
    replies.append({"ok": True, "status": "ok", "adjustment": NO_CHANGE, "usage": {}, "duration_ms": 1})
    # 14:30 UTC on Saturday 28 Nov is already Sunday 29 Nov in Melbourne.
    monkeypatch.setattr(plan_adjustment, "datetime", frozen_datetime(datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc)))

    assert plan_adjustment.main(["missed_run"]) == 0

    (_, situation), = calls
    assert situation == plan_adjustment.example_situations(date(2026, 11, 29))["missed_run"]
    assert (situation["today"], situation["is_sunday"]) == ("2026-11-29", True)


def _nightly_data(request: dict) -> dict:
    content = request["messages"][0]["content"]
    return json.loads(tagged_block(content, "nightly_data"))


def test_adjust_tonight_asks_the_coach_with_tonights_data_and_saves_each_change_replacing_old_runs(
        backend_db):
    # Tuesday 24 Nov, plan week 2 (the plan starts Mon 16 Nov): today's easy run was missed, and she ran 30 min
    # from another entry. The coach moves today's run to Wednesday and Thursday's run to Friday.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    today_run, thursday_run = new_id(), new_id()
    steps = json.dumps(easy_run_steps(30))
    database.batch([
        workout_row(user_id, plan_id, day="2026-11-24", status="missed", workout_id=today_run, title="Easy run",
                    steps_json=steps, planned_duration_s=1800, session_type="easy_run",
                    coros_name="Cadence · Easy run · 30 min"),
        workout_row(user_id, plan_id, day="2026-11-26", workout_id=thursday_run, title="Easy run",
                    steps_json=steps, planned_duration_s=1800, session_type="easy_run",
                    coros_name="Cadence · Easy run · 30 min"),
    ])
    # Saved nights: two low-HRV nights in the window, and one from before it that's left out.
    save_daily_signals(database, user_id, [
        {"date": day, "sleep_hrv": 46, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0}
        for day in ("2026-11-17", "2026-11-23", "2026-11-24")], datetime(2026, 11, 24, 11, 0, tzinfo=timezone.utc))
    comparison = DayComparison(
        outcomes=[WorkoutOutcome(today_run, "Easy run", "missed", None, 30.0, None, None)],
        extras=[{"date": "2026-11-24", "sport_name": "Running", "minutes": 30, "distance_km": 3.1, "avg_hr": 141,
                 "max_hr": 155, "training_load": 30, "name": "Runna Easy", "activity_id": "act-77",
                 "sport_type": 100, "duration_s": 1800}],
    )
    moved_reason = "Shifted from yesterday — no stress, the week still works."
    rest_reason = "Keeps a rest day after Wednesday."
    reply = {"no_change": False, "summary": "Moved the missed run.", "changes": [
        dict(change("move", today_run, "2026-11-24", "2026-11-25"), reason=moved_reason),
        dict(change("move", thursday_run, "2026-11-26", "2026-11-27"), reason=rest_reason),
    ]}
    client = FakeClient(text=json.dumps(reply))

    outcome = plan_adjustment.adjust_tonight(
        database, dict(COROS_CREDS, **CREDS), user_id, date(2026, 11, 24), comparison,
        client=client, now=datetime(2026, 11, 24, 11, 0, tzinfo=timezone.utc))  # 22:00 in Melbourne

    assert (outcome.ok, outcome.status, len(outcome.changes)) == (True, "ok", 2), outcome

    # Tonight's data: how today went, the coming week with plan weeks, recent health signals and the extra run
    # (date, sport and minutes only: no heart rate or activity id). No cycle source yet.
    (request,) = client.calls
    data = _nightly_data(request)
    assert (data["today"], data["is_sunday"], data["plan_start_date"]) == ("2026-11-24", False, "2026-11-16")
    (today_outcome,) = data["today_outcomes"]
    assert {key: today_outcome.get(key) for key in ("workout_id", "date", "status", "session_type", "duration_min")} \
        == {"workout_id": today_run, "date": "2026-11-24", "status": "missed", "session_type": "easy_run",
            "duration_min": 30}
    (upcoming,) = data["upcoming"]
    assert {key: upcoming.get(key) for key in ("workout_id", "date", "week", "session_type", "duration_min")} == {
        "workout_id": thursday_run, "date": "2026-11-26", "week": 2, "session_type": "easy_run", "duration_min": 30}
    # Recovery is the plain-code summary of the saved last 7 days, never the raw days.
    assert "daily" not in data
    assert data["recovery"] == {"poor": True, "signs": ["hrv_low"], "hrv_low_nights": 2, "hrv_nights_with_data": 2,
                                "rhr_above_average_bpm": None, "load_ratio": 1.0, "easy_days": 3}
    assert data["unplanned_runs"] == [{"date": "2026-11-24", "sport_name": "Running", "minutes": 30}]
    assert "cycle" not in data and "act-77" not in request["messages"][0]["content"]
    # The signed-off rule: a missed run she ran about as long anyway counts as done.
    assert "ran anyway" in request["system"]

    # Saved, replacing rather than editing: today's row stays missed, Thursday's is replaced, and each moved run
    # is a new row carrying its own adjustment, with the change's reason as WHY TODAY.
    rows = database.execute(
        "SELECT scheduled_date, status, title, steps_json, session_type, why_today, adjustment_id, plan_id"
        " FROM workouts WHERE user_id = ? ORDER BY scheduled_date", (user_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-11-24", "missed"), ("2026-11-25", "planned"), ("2026-11-26", "replaced"), ("2026-11-27", "planned")]
    adjustments = {a["id"]: a for a in database.execute(
        "SELECT id, plan_id, source, kind, reason, used_ai FROM adjustments WHERE user_id = ?", (user_id,))}
    assert len(adjustments) == 2
    for row, why in ((rows[1], moved_reason), (rows[3], rest_reason)):
        assert (row["title"], row["steps_json"], row["session_type"], row["plan_id"], row["why_today"]) == (
            "Easy run", steps, "easy_run", plan_id, why)
        saved = adjustments[row["adjustment_id"]]
        assert (saved["plan_id"], saved["source"], saved["kind"], saved["reason"], saved["used_ai"]) == (
            plan_id, "nightly", "missed", why, 1)
    assert rows[1]["adjustment_id"] != rows[3]["adjustment_id"]


# The plan starts Mon 16 Nov (core_rows.plan_row). Tuesday 24 Nov is plan week 2; 22:00 there is 11:00 UTC.
TUESDAY = date(2026, 11, 24)
TUESDAY_NIGHT = datetime(2026, 11, 24, 11, 0, tzinfo=timezone.utc)
EASY_STEPS = json.dumps(easy_run_steps(30))
_PLAN_RUN = sample_plan()["workouts"][0]  # 20 min: walk 5, run 10, walk 5


def _seeded(backend_db, *workouts, plan_status="active"):
    """A migrated database with one user and plan, plus `workouts`: (key, day, status[, session_type[, plan]])
    with plan None for an ad-hoc row. Returns (database, user_id, plan_id, {key: workout id})."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, status=plan_status)
    ids, rows = {}, []
    for key, day, status, *rest in workouts:
        session_type = rest[0] if rest else "easy_run"
        in_plan = rest[1] if len(rest) > 1 else True
        ids[key] = new_id()
        rows.append(workout_row(user_id, plan_id if in_plan else None, day=day, status=status, workout_id=ids[key],
                                steps_json=EASY_STEPS, planned_duration_s=1800, session_type=session_type,
                                coros_name="Cadence · Easy run · 30 min" if in_plan else None))
    if rows:
        database.batch(rows)
    return database, user_id, plan_id, ids


def _missed(workout_id):
    return DayComparison(outcomes=[WorkoutOutcome(workout_id, "Easy run", "missed", None, 30.0, None, None)], extras=[])


def _workouts(database, user_id):
    return [(r["scheduled_date"], r["status"]) for r in database.execute(
        "SELECT scheduled_date, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date, status", (user_id,))]


def _adjust(database, user_id, comparison, client, today=TUESDAY, now=TUESDAY_NIGHT):
    return plan_adjustment.adjust_tonight(database, dict(COROS_CREDS, **CREDS), user_id, today, comparison,
                                          client=client, now=now)


def _new_run(day, session_type="easy_run", title="Easy run"):
    """A planner workout for `day` whose why_today is change()'s reason, as the prompt asks."""
    return dict(_PLAN_RUN, date=day, week=2, session_type=session_type,
                title=title, why_today=change("add")["reason"])


def test_adjust_tonight_saves_a_remove_a_modify_and_an_add_replacing_never_editing(backend_db):
    # [A2] Thursday's run is dropped, Saturday's becomes a long easy run, and Wednesday gains a run.
    database, user_id, plan_id, ids = _seeded(
        backend_db, ("today", "2026-11-24", "missed"), ("thu", "2026-11-26", "planned"),
        ("sat", "2026-11-28", "planned"))
    long_run = _new_run("2026-11-28", "long_easy_run", "Long easy run")
    reply = sample_adjustment(
        change("remove", ids["thu"], "2026-11-26", "2026-11-26"),
        change("modify", ids["sat"], "2026-11-28", "2026-11-28", workout=long_run),
        change("add", date="2026-11-25", workout=_new_run("2026-11-25")))
    client = FakeClient(text=json.dumps(reply))
    set_heart_rate(database, user_id)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, [c["action"] for c in outcome.changes]) == (True, ["remove", "modify", "add"]), outcome
    assert _workouts(database, user_id) == [
        ("2026-11-24", "missed"), ("2026-11-25", "planned"), ("2026-11-26", "replaced"),
        ("2026-11-28", "planned"), ("2026-11-28", "replaced")]
    new = {r["scheduled_date"]: r for r in database.execute(
        "SELECT scheduled_date, type, title, steps_json, planned_duration_s, session_type, why_today, adjustment_id"
        " FROM workouts WHERE user_id = ? AND adjustment_id IS NOT NULL", (user_id,))}
    saturday = new["2026-11-28"]
    # The modified run's watch steps and length come from its blocks (bands from her values, which the coach got
    # too); its type from the session.
    assert _nightly_data(client.calls[0])["heart_rate"] == JAS_HEART_RATE
    assert (saturday["type"], saturday["session_type"], saturday["title"]) == ("long", "long_easy_run", "Long easy run")
    assert json.loads(saturday["steps_json"]) == coros_steps(long_run["blocks"], JAS_BANDS)
    assert saturday["planned_duration_s"] == block_seconds(long_run["blocks"]) == 1200
    assert (new["2026-11-25"]["type"], new["2026-11-25"]["why_today"]) == ("run", change("add")["reason"])
    adjustments = database.execute("SELECT id, kind, source, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert len(adjustments) == 3 and {(a["kind"], a["source"], a["used_ai"]) for a in adjustments} == {
        ("missed", "nightly", 1)}
    assert {r["adjustment_id"] for r in new.values()} < {a["id"] for a in adjustments}


def test_adjust_tonight_saves_a_chain_of_moves_onto_days_the_same_reply_frees(backend_db):
    # [A3] Wednesday's run moves to Thursday while Thursday's moves to Friday: old rows go first, so the
    # one-live-workout-per-day index lets both new rows in.
    database, user_id, _, ids = _seeded(
        backend_db, ("today", "2026-11-24", "missed"), ("wed", "2026-11-25", "planned"),
        ("thu", "2026-11-26", "planned"))
    reply = sample_adjustment(change("move", ids["wed"], "2026-11-25", "2026-11-26"),
                              change("move", ids["thu"], "2026-11-26", "2026-11-27"))

    outcome = _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=json.dumps(reply)))

    assert outcome.ok, outcome
    assert _workouts(database, user_id) == [
        ("2026-11-24", "missed"), ("2026-11-25", "replaced"), ("2026-11-26", "planned"), ("2026-11-26", "replaced"),
        ("2026-11-27", "planned")]


def test_adjust_tonight_tells_the_coach_each_skip_and_its_reason_and_saves_a_move_of_todays_skip(
        backend_db):
    # Tuesday 24 Nov: today's run was skipped (too busy), Saturday's was skipped for an injury, Friday's is
    # already skipped ahead, and yesterday's run was a silent miss. An old plan's skip is left out. The coach
    # moves today's skipped run to Wednesday.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    old_plan_id = new_id()
    ids = {key: new_id() for key in ("today", "past_injury", "missed", "thu", "future", "old_plan")}

    def run(key, day, status, plan=plan_id, **extra):
        return workout_row(user_id, plan, day=day, status=status, workout_id=ids[key], steps_json=EASY_STEPS,
                           planned_duration_s=1800, session_type="easy_run",
                           coros_name="Cadence · Easy run · 30 min", **extra)

    database.batch([
        plan_row(old_plan_id, user_id, status="finished"),
        run("old_plan", "2026-11-22", "skipped", plan=old_plan_id, skip_reason="injury"),
        run("past_injury", "2026-11-21", "skipped", skip_reason="injury"),
        run("missed", "2026-11-23", "missed"),
        run("today", "2026-11-24", "skipped", skip_reason="too-busy"),
        run("thu", "2026-11-26", "planned"),
        run("future", "2026-11-27", "skipped", skip_reason="not-up-to-it"),
    ])
    reply = sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25", kind="skip"))
    client = FakeClient(text=json.dumps(reply))

    outcome = _adjust(database, user_id, DayComparison(outcomes=[], extras=[]), client)

    assert (outcome.ok, len(outcome.changes)) == (True, 1), outcome

    # Today's skip is a movable outcome with its reason; other skips (last 6 days and the coming week) are
    # background the coach can't change. No other plan's skips.
    (request,) = client.calls
    data = _nightly_data(request)
    (today_outcome,) = data["today_outcomes"]
    assert {key: today_outcome.get(key) for key in ("workout_id", "date", "status", "skip_reason")} == {
        "workout_id": ids["today"], "date": "2026-11-24", "status": "skipped", "skip_reason": "too-busy"}
    assert sorted((r["date"], r["week"], r["session_type"], r["reason"]) for r in data["skipped_runs"]) == [
        ("2026-11-21", 1, "easy_run", "injury"), ("2026-11-27", 2, "easy_run", "not-up-to-it")]
    assert [u["workout_id"] for u in data["upcoming"]] == [ids["thu"]]
    assert ids["old_plan"] not in request["messages"][0]["content"]
    # The signed-off rules: each reason is named, and a skipped run she ran anyway isn't made up.
    for reason in ("too-busy", "not-up-to-it", "injury"):
        assert f"`{reason}`" in request["system"], reason
    assert "about the same length as today's skipped one, she ran anyway" in request["system"]

    # Saved replacing, not editing: today's row stays skipped with its reason; the copy is planned Wednesday,
    # under a `skip` adjustment.
    today_row, = database.execute("SELECT status, skip_reason FROM workouts WHERE id = ?", (ids["today"],))
    assert today_row == {"status": "skipped", "skip_reason": "too-busy"}
    moved, = database.execute(
        "SELECT w.status, w.session_type, a.kind, a.source FROM workouts w JOIN adjustments a"
        " ON a.id = w.adjustment_id WHERE w.user_id = ? AND w.scheduled_date = '2026-11-25'", (user_id,))
    assert moved == {"status": "planned", "session_type": "easy_run", "kind": "skip", "source": "nightly"}


@pytest.mark.parametrize("client_kwargs, ok, status, calls", [
    ({"text": json.dumps(sample_adjustment(no_change=True))}, True, "ok", 1),
    ({"text": "{not json"}, False, "malformed", 2),
    ({"error": RuntimeError("boom")}, False, "api_error", 1),
], ids=["no_change", "bad_reply_twice", "api_error"])
def test_adjust_tonight_saves_nothing_for_no_change_or_a_failed_planner(backend_db, client_kwargs, ok,
                                                                        status, calls):
    # [A4]
    database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"), ("thu", "2026-11-26", "planned"))
    client = FakeClient(**client_kwargs)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, outcome.changes, len(client.calls)) == (ok, status, [], calls)
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]
    assert database.execute("SELECT id FROM adjustments") == []


def test_adjust_tonight_runs_once_a_night_and_again_the_next_night(backend_db):
    # [A5] A rerun the same Melbourne night asks nothing and saves nothing; the next night asks again.
    database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"), ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    assert _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=move)).ok

    rerun = FakeClient(text=move)
    later = TUESDAY_NIGHT + timedelta(minutes=50)  # 22:50 the same night
    outcome = _adjust(database, user_id, _missed(ids["today"]), rerun, now=later)
    assert (outcome.ok, outcome.status, rerun.calls) == (True, "skipped", [])
    assert len(database.execute("SELECT id FROM adjustments")) == 1

    # Just after midnight in Melbourne (13:00 UTC) is a new night.
    assert plan_adjustment.adjusted_tonight(database, user_id, datetime(2026, 11, 24, 12, 59, tzinfo=timezone.utc))
    assert not plan_adjustment.adjusted_tonight(database, user_id, datetime(2026, 11, 24, 13, 1, tzinfo=timezone.utc))


def test_adjust_tonight_ignores_other_sources_for_the_rerun_guard(backend_db):
    # [A5] A resume or app edit saved today isn't the nightly check's adjustment: tonight still asks.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    database.execute("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
                     " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'x', 0, ?)",
                     (new_id(), user_id, plan_id, TUESDAY_NIGHT.isoformat(timespec="seconds")))
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    assert _adjust(database, user_id, _missed(ids["today"]), client).status == "ok"
    assert len(client.calls) == 1


MORNING = datetime(2026, 11, 23, 20, 0, tzinfo=timezone.utc)  # 07:00 Tuesday in Melbourne


def test_adjust_tonight_still_asks_the_coach_after_a_morning_check_in(backend_db):
    # A check-in this morning never saw recovery or her cycle: it doesn't hold the night.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    save_adjustment(database, user_id, plan_id, "check_in", MORNING)
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    client = FakeClient(text=move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, len(client.calls)) == (True, "ok", 1)
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == 1


def test_planner_skip_reason_counts_only_nightly_changes(backend_db):
    database, user_id, plan_id, _ = _seeded(backend_db)
    save_adjustment(database, user_id, plan_id, "check_in", MORNING)
    assert plan_adjustment.planner_skip_reason(database, user_id, TUESDAY_NIGHT) is None

    save_adjustment(database, user_id, plan_id, "nightly", MORNING)
    assert plan_adjustment.planner_skip_reason(database, user_id, TUESDAY_NIGHT) == "already adjusted tonight"


def test_adjust_tonight_saves_nothing_when_a_check_in_saved_while_the_coach_answered(backend_db):
    # One change a night: the first one saved wins.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    client = SavesAdjustmentDuringCall(database, user_id, plan_id, "check_in", TUESDAY_NIGHT + timedelta(minutes=2),
                                      move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, len(client.calls)) == (True, "skipped", 1)
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]


def test_adjust_tonight_saves_nothing_when_she_adds_a_strength_day_next_to_its_run_while_the_coach_answered(
        backend_db):
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))

    def strength_day_added():
        database.batch([strength_workout_row(user_id, plan_id, day="2026-11-26", strength_id="added")])

    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))

    outcome = _adjust(database, user_id, _missed(ids["today"]), RunsDuringCall(strength_day_added, move))

    assert (outcome.ok, outcome.status, outcome.skipped_reason) == (
        True, "skipped", plan_adjustment.SAVE_CONFLICT_REASON)
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]


@pytest.mark.parametrize("day, focus, title, row_status, status", [
    ("2026-11-25", "upper_core", "Upper body & core strength", "planned", "skipped"),  # on the run's day: any focus
    ("2026-11-26", "upper_core", "Upper body & core strength", "planned", "ok"),  # next to it: upper/core allowed
    ("2026-11-26", "legs", "Leg strength", "planned", "skipped"),  # next to it: a leg day needs the gap
    ("2026-11-24", "legs", "Leg strength", "planned", "skipped"),  # the day before the run counts too
    ("2026-11-27", "legs", "Leg strength", "planned", "ok"),  # two days away: the gap is one day
    ("2026-11-26", "legs", "Leg strength", "skipped", "ok"),  # a skipped leg day isn't live
    ("2026-11-25", "legs", "Leg strength", "replaced", "ok"),  # nor is a replaced one
], ids=["upper_core_on_its_day", "upper_core_next_to_it", "legs_next_to_it", "legs_the_day_before",
        "legs_two_days_after", "skipped_legs_next_to_it", "replaced_legs_on_its_day"])
def test_adjust_tonight_holds_the_leg_gap_only_for_a_strength_day_she_adds_while_the_coach_answers(
        backend_db, day, focus, title, row_status, status):
    # The coach moves today's miss to Wednesday while she adds a strength day in the app.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))

    def strength_day_added():
        database.batch([strength_workout_row(user_id, plan_id, day=day, focus=focus, title=title,
                                             status=row_status, strength_id="added")])

    client = RunsDuringCall(strength_day_added, move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert outcome.status == status, outcome
    nightly_rows = database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")
    assert len(nightly_rows) == (1 if status == "ok" else 0)
    if status == "skipped":
        assert outcome.skipped_reason == plan_adjustment.SAVE_CONFLICT_REASON
        assert _workouts(database, user_id) == [("2026-11-24", "missed")]


def test_adjust_tonight_saves_nothing_when_a_leg_day_lands_between_its_last_check_and_its_save(
        backend_db, monkeypatch):
    # Only a guard inside the save can see a leg day added just before it.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    real_statements = plan_adjustment.adjustment_statements

    def leg_day_added_first(*args, **kwargs):
        database.batch([strength_workout_row(user_id, plan_id, day="2026-11-26")])
        return real_statements(*args, **kwargs)

    monkeypatch.setattr(plan_adjustment, "adjustment_statements", leg_day_added_first)
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))

    outcome = _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=move))

    assert (outcome.ok, outcome.status, outcome.skipped_reason) == (
        True, "skipped", plan_adjustment.SAVE_CONFLICT_REASON)
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]


def test_adjust_tonight_still_saves_when_a_leg_day_it_saw_already_sits_next_to_a_run_it_modifies(backend_db):
    # The leg day was in the week the coach read, so the save's guard doesn't count it as her new edit.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-27")])
    modify = json.dumps(sample_adjustment(change("modify", ids["thu"], "2026-11-26", "2026-11-26",
                                                 workout=_new_run("2026-11-26"))))

    outcome = _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=modify))

    assert outcome.status == "ok", outcome
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == 1


def test_adjust_tonight_saves_nothing_when_a_check_in_saves_between_its_last_check_and_its_save(
        backend_db, monkeypatch):
    # The race the re-check can't close: a check-in saves just after it, so the guard inside the save refuses.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    real_statements = plan_adjustment.adjustment_statements

    def check_in_saves_first(*args, **kwargs):
        save_adjustment(database, user_id, plan_id, "check_in", TUESDAY_NIGHT + timedelta(minutes=2))
        return real_statements(*args, **kwargs)

    monkeypatch.setattr(plan_adjustment, "adjustment_statements", check_in_saves_first)
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))

    outcome = _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=move))

    assert (outcome.ok, outcome.status, outcome.skipped_reason) == (
        True, "skipped", plan_adjustment.SAVE_CONFLICT_REASON)
    assert [a["source"] for a in database.execute("SELECT source FROM adjustments")] == ["check_in"]
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]


@pytest.mark.parametrize("saved_after_s, status, nightly_rows", [(0, "skipped", 0), (-1, "ok", 1)],
                         ids=["same_second_as_the_read", "a_second_before_the_read"])
def test_adjust_tonight_counts_a_check_in_as_a_conflict_only_from_the_second_it_read_the_week(
        backend_db, saved_after_s, status, nightly_rows):
    # [A1] A check-in stamped in the second the nightly read the week is treated as saved mid-answer (cautious);
    # one stamped a second earlier was already in the week the coach saw, so the nightly change is saved.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    client = SavesAdjustmentDuringCall(database, user_id, plan_id, "check_in",
                                      TUESDAY_NIGHT + timedelta(seconds=saved_after_s), move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.status, len(client.calls)) == (status, 1)
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == nightly_rows


@pytest.mark.parametrize("saved, status", [("this_morning", "ok"), ("while_it_answers", "skipped"),
                                           ("just_before_its_save", "skipped")])
def test_adjust_tonight_is_held_by_a_pace_change_only_when_one_saves_while_the_coach_answers(
        backend_db, monkeypatch, saved, status):
    # [A8] Like a check-in: a pace change from this morning doesn't hold the night (the coach sees the new plan),
    # but one saved while the coach answers wins, even after its last re-check (the guard inside the save).
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    client = FakeClient(text=move)
    if saved == "this_morning":
        save_pace_change(database, user_id, plan_id, MORNING, status="done")
    elif saved == "while_it_answers":
        client = RunsDuringCall(lambda: save_pace_change(database, user_id, plan_id, TUESDAY_NIGHT), move)
    else:
        real_statements = plan_adjustment.adjustment_statements

        def pace_change_saves_first(*args, **kwargs):
            save_pace_change(database, user_id, plan_id, TUESDAY_NIGHT + timedelta(minutes=2))
            return real_statements(*args, **kwargs)

        monkeypatch.setattr(plan_adjustment, "adjustment_statements", pace_change_saves_first)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert outcome.status == status, outcome
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == (status == "ok")


def test_adjust_tonight_saves_nothing_when_she_skipped_a_run_the_coach_moves_while_it_answered(backend_db):
    # She skips Thursday in the app while the coach is moving it to Friday: her skip wins, no run comes back.
    database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                        ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["thu"], "2026-11-26", "2026-11-27")))
    client = RunsDuringCall(lambda: database.execute(
        "UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = ?", (ids["thu"],)), move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, len(client.calls)) == (True, "skipped", 1), outcome
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "skipped")]


def test_adjust_tonight_saves_nothing_when_she_moved_a_run_the_coach_changes_while_it_answered(backend_db):
    # She moves Thursday to Saturday in the app while the coach moves today's miss to Wednesday and Thursday to
    # Friday: no doubled run, and the reply's other change isn't saved either (all or nothing).
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))

    def her_move():
        database.batch([
            ("UPDATE workouts SET status = 'replaced' WHERE id = ?", (ids["thu"],)),
            workout_row(user_id, plan_id, day="2026-11-28", status="planned", workout_id=new_id(),
                        steps_json=EASY_STEPS, planned_duration_s=1800, session_type="easy_run",
                        coros_name="Cadence · Easy run · 30 min"),
        ])

    reply = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25"),
                                         change("move", ids["thu"], "2026-11-26", "2026-11-27")))
    client = RunsDuringCall(her_move, reply)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status) == (True, "skipped"), outcome
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [
        ("2026-11-24", "missed"), ("2026-11-26", "replaced"), ("2026-11-28", "planned")]


def test_adjust_tonight_skips_when_the_plan_is_paused_while_the_coach_answers(backend_db):
    # She pauses at 22:00:30 while the coach answers: no crash, nothing saved, the night goes on.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    move = json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25")))
    client = RunsDuringCall(lambda: database.execute(
        "UPDATE plans SET status = 'paused', paused_on = '2026-11-24' WHERE id = ?", (plan_id,)), move)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, outcome.skipped_reason) == (True, "skipped", plan_adjustment.PAUSED_MEANWHILE_REASON), outcome
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [("2026-11-24", "missed"), ("2026-11-26", "planned")]


def test_adjust_tonight_still_asks_after_a_long_break_next_night_when_she_skipped_the_run_it_eases_meanwhile(
        backend_db):
    # The coach's answer wasn't saved, so the long-break question isn't used up: it's asked again next night.
    from backend.plan_pause import resume_plan

    database = backend_db[0]
    steps = json.dumps(easy_run_steps(30))
    user_id, plan_id = seed_user_with_plan(
        database,
        dict(day="2026-10-30", workout_id=new_id(), status="done", planned_duration_s=1800, steps_json=steps),
        dict(day="2026-11-05", workout_id=new_id(), session_type="easy_run", planned_duration_s=1800, steps_json=steps),
        dict(day="2026-11-07", workout_id=new_id(), session_type="easy_run", planned_duration_s=1800, steps_json=steps),
        start_date="2026-10-05", weeks_total=16)
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-11-04' WHERE id = ?", (plan_id,))
    resume_plan(database, user_id, TUESDAY, TUESDAY + timedelta(days=1))
    [second] = database.execute("SELECT id, scheduled_date FROM workouts WHERE status = 'planned'"
                                " ORDER BY scheduled_date LIMIT 1 OFFSET 1")
    ease = json.dumps(sample_adjustment(change("remove", second["id"], second["scheduled_date"],
                                               second["scheduled_date"])))
    client = RunsDuringCall(lambda: database.execute(
        "UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = ?", (second["id"],)), ease)

    outcome = _adjust(database, user_id, DayComparison([], []), client)

    assert "return_from_break" in client.calls[0]["messages"][0]["content"]
    assert (outcome.ok, outcome.status) == (True, "skipped"), outcome
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert database.execute("SELECT coach_asked_at FROM adjustments WHERE kind = 'pause'") == [{"coach_asked_at": None}]


@pytest.mark.parametrize("action, skipped, saved", [
    ("modify", "thu", False),
    ("remove", "thu", False),
    ("modify", "sat", True),
    ("remove", "sat", True),
], ids=["modify_her_skip", "remove_her_skip", "modify_beside_her_skip", "remove_beside_her_skip"])
def test_adjust_tonight_refuses_only_a_change_to_the_run_she_skipped_while_the_coach_answered(
        backend_db, action, skipped, saved):
    # [A1] Every replacing action is held to the run still being planned; [A2] her skip of a run the coach
    # doesn't touch never throws the coach's change away.
    database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                        ("thu", "2026-11-26", "planned"), ("sat", "2026-11-28", "planned"))
    workout = _new_run("2026-11-26") if action == "modify" else None
    reply = json.dumps(sample_adjustment(change(action, ids["thu"], "2026-11-26", "2026-11-26", workout=workout)))
    client = RunsDuringCall(lambda: database.execute(
        "UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = ?", (ids[skipped],)), reply)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    nightly = database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")
    thursday = database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"]
    if saved:
        assert (outcome.status, len(nightly), thursday) == ("ok", 1, "replaced"), outcome
    else:
        assert (outcome.ok, outcome.status, outcome.skipped_reason) == (
            True, "skipped", plan_adjustment.SAVE_CONFLICT_REASON), outcome
        assert (nightly, thursday) == ([], "skipped")
        assert database.execute("SELECT id FROM workouts WHERE adjustment_id IS NOT NULL") == []


def test_adjust_tonight_saves_nothing_when_she_moved_a_run_onto_the_day_the_coach_moves_one_to(backend_db):
    # [A3] She moves Wednesday's run to Friday in the app while the coach moves Thursday's to Friday. The coach's
    # Friday row would make two runs that day, so the batch rolls back: her move wins and the night goes on
    # (skipped, as ok) so the watch sync and GM2 push still run, rather than raising out of the night.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("wed", "2026-11-25", "planned"), ("thu", "2026-11-26", "planned"))

    def her_move():
        database.batch([
            ("UPDATE workouts SET status = 'replaced' WHERE id = ?", (ids["wed"],)),
            workout_row(user_id, plan_id, day="2026-11-27", status="planned", workout_id=new_id(),
                        steps_json=EASY_STEPS, planned_duration_s=1800, session_type="easy_run",
                        coros_name="Cadence · Easy run · 30 min"),
        ])

    reply = json.dumps(sample_adjustment(change("move", ids["thu"], "2026-11-26", "2026-11-27")))

    outcome = _adjust(database, user_id, _missed(ids["today"]), RunsDuringCall(her_move, reply))

    assert (outcome.ok, outcome.status, outcome.skipped_reason) == (
        True, "skipped", plan_adjustment.SAVE_CONFLICT_REASON), outcome
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _workouts(database, user_id) == [
        ("2026-11-24", "missed"), ("2026-11-25", "replaced"), ("2026-11-26", "planned"), ("2026-11-27", "planned")]


def test_adjust_tonight_raises_when_its_own_reply_lands_on_a_run_the_coach_saw(backend_db, monkeypatch):
    # A refusal the reply caused itself (a check that let it through) is a real failure, never "she changed it".
    database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                        ("wed", "2026-11-25", "planned"), ("thu", "2026-11-26", "planned"))
    monkeypatch.setattr(plan_validation, "check_adjustment", lambda reply, situation: [])
    reply = json.dumps(sample_adjustment(change("move", ids["thu"], "2026-11-26", "2026-11-25")))

    with pytest.raises((sqlite3.IntegrityError, db.TursoSqlError)):
        _adjust(database, user_id, _missed(ids["today"]), FakeClient(text=reply))
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []


def test_adjust_tonight_still_handles_the_night_while_a_check_in_is_running(backend_db):
    # The check-in may still fail: tonight's miss mustn't depend on it, so the nightly check asks and saves.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"),
                                              ("thu", "2026-11-26", "planned"))
    database.execute(*running_check_in_row(user_id, plan_id, TUESDAY_NIGHT - timedelta(minutes=2)))
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25"))))

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, len(client.calls)) == (True, "ok", 1)
    assert [row["source"] for row in database.execute("SELECT source FROM adjustments")] == ["nightly"]


@pytest.mark.parametrize("plan_status", ["paused", None], ids=["paused_plan", "no_plan"])
def test_adjust_tonight_asks_nothing_without_an_active_plan(backend_db, plan_status):
    # [A6]
    if plan_status:
        database, user_id, _, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"), plan_status=plan_status)
        comparison = _missed(ids["today"])
    else:
        database = backend_db[0]
        db.apply_migrations(database)
        user_id = new_id()
        database.execute(*user_row(user_id))
        comparison = DayComparison(outcomes=[], extras=[])
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    outcome = _adjust(database, user_id, comparison, client)

    assert (outcome.ok, outcome.status, client.calls) == (True, "skipped", [])


def test_tonights_data_holds_only_this_plans_runs_this_plan_week_todays_life_events_and_her_cycle_without_dates(
    backend_db
):
    # [A8] Tuesday 24 Nov, plan week 2 (from Mon 23). Today's run was cut short. Ad-hoc runs, missed runs, last
    # week's runs and runs beyond tomorrow + 6 days stay out; a row with no session type falls back to its type.
    # Her cycle goes in as phase and days only; a period life event (its dates are cycle data) stays out.
    from backend.menstrual_cycle import add_period_start

    database, user_id, plan_id, ids = _seeded(
        backend_db,
        ("last_week", "2026-11-22", "done"), ("monday", "2026-11-23", "done", "intervals"),
        ("monday_missed", "2026-11-23", "missed", "fartlek"),
        ("adhoc_today", "2026-11-24", "done", "easy_run", False), ("today", "2026-11-24", "done"),
        ("thu", "2026-11-26", "planned", None), ("adhoc", "2026-11-27", "planned", "easy_run", False),
        ("last_day", "2026-12-01", "planned"), ("too_far", "2026-12-02", "planned"))
    database.batch([(
        "INSERT INTO life_events (id, user_id, kind, start_date, end_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, '2026-11-19T10:00:00+00:00')", (new_id(), user_id, kind, start, end))
        for kind, start, end in (("sick", "2026-11-23", None), ("injury", "2026-11-20", "2026-11-23"),
                                 ("period", "2026-11-24", "2026-11-26"), ("sick", "2026-11-25", None))])
    add_period_start(database, user_id, date(2026, 10, 30), datetime(2026, 10, 30, tzinfo=timezone.utc))  # 25 days ago
    comparison = DayComparison(outcomes=[
        WorkoutOutcome(ids["today"], "Easy run", "partial", "act-1", 30.0, 18, None),
        WorkoutOutcome(ids["adhoc_today"], "Easy run", "completed", "act-2", 30.0, 30, None)], extras=[])
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    assert _adjust(database, user_id, comparison, client).ok
    data = _nightly_data(client.calls[0])

    assert [(o["workout_id"], o["status"], o["actual_min"], o["week"]) for o in data["today_outcomes"]] == [
        (ids["today"], "done", 18, 2)]
    assert data["week_so_far"] == [{"date": "2026-11-23", "week": 2, "session_type": "intervals", "duration_min": 30, "run_min": 30}]
    assert [(u["workout_id"], u["week"], u["session_type"]) for u in data["upcoming"]] == [
        (ids["thu"], 2, "run"), (ids["last_day"], 3, "easy_run")]
    assert sorted((e["kind"], e["start_date"]) for e in data["life_events"]) == [("sick", "2026-11-23")]
    assert data["cycle"] == {"phase": "luteal", "period_expected_in_days": 3, "easy_days": 3}
    # A missed-runs check-in never gets her cycle.
    check_in = plan_adjustment.build_situation(database, user_id, date(2026, 11, 24), comparison, check_in={
        "reason": "busy", "missed_in_a_row": 2, "missed_runs": []})
    assert "cycle" not in check_in


def test_a_move_that_makes_three_run_days_in_a_row_across_a_plan_week_boundary_is_refused(backend_db):
    # [A9] Monday 23 Nov is day 1 of plan week 2. She ran Sunday (week 1) and Monday (cut short), so moving
    # Thursday's run to Tuesday makes Sun, Mon, Tue: three run days in a row. Nothing may be saved.
    database, user_id, _, ids = _seeded(
        backend_db, ("sunday", "2026-11-22", "done"), ("today", "2026-11-23", "done"), ("thu", "2026-11-26", "planned"))
    comparison = DayComparison(outcomes=[WorkoutOutcome(ids["today"], "Easy run", "partial", "a", 30.0, 15, None)],
                               extras=[])
    reply = json.dumps(sample_adjustment(change("move", ids["thu"], "2026-11-26", "2026-11-24")))
    client = FakeClient(text=reply)

    outcome = _adjust(database, user_id, comparison, client, today=date(2026, 11, 23),
                      now=datetime(2026, 11, 23, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, outcome.status) == (False, "invalid"), outcome
    assert _workouts(database, user_id) == [("2026-11-22", "done"), ("2026-11-23", "done"), ("2026-11-26", "planned")]


def test_a_sunday_move_onto_the_windows_last_day_next_to_next_weeks_monday_run_is_refused(backend_db):
    # Sunday 6 Dec, the last day of plan week 1 (from Mon 30 Nov): the coming 7 days are all of week 2, so its rest is
    # empty, yet Monday 14 Dec's run still counts. Moving Tuesday's run to Sunday 13 Dec makes Sat, Sun, Mon: three
    # run days in a row. Nothing may be saved.
    database, user_id, plan_id, ids = _seeded(
        backend_db, ("mon", "2026-12-07", "planned"), ("tue", "2026-12-08", "planned"),
        ("thu", "2026-12-10", "planned"), ("sat", "2026-12-12", "planned"), ("next_mon", "2026-12-14", "planned"))
    database.execute("UPDATE plans SET start_date = '2026-11-30' WHERE id = ?", (plan_id,))
    before = _workouts(database, user_id)
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["tue"], "2026-12-08", "2026-12-13"))))

    outcome = _adjust(database, user_id, DayComparison(outcomes=[], extras=[]), client, today=date(2026, 12, 6),
                      now=datetime(2026, 12, 6, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, outcome.status) == (False, "invalid"), outcome
    assert "2026-12-12: three run days in a row" in json.dumps(client.calls[1]["messages"])  # the retry's problems
    assert _nightly_data(client.calls[0])["later_in_plan_week"] == [
        {"date": "2026-12-14", "week": 3, "session_type": "easy_run", "duration_min": 30, "run_min": 30}]
    assert _workouts(database, user_id) == before


# Every cross-day rule at both edges of the days each path's coach may change, with the neighbours the rule needs just
# outside them (three run days in a row: RULE_REACH_DAYS = 2; a leg day: 1). A run moved onto the edge must be refused.
# Plan weeks run Mon to Sun from Mon 16 Nov. Per path: (today, a check-in?, first run back after a long break).
_EDGE_PATHS = {
    "nightly": (date(2026, 11, 24), False, None),  # Tue: Wed 25 Nov to Tue 1 Dec
    "nightly_sunday": (date(2026, 11, 29), False, None),  # the Sunday review: Mon 30 Nov to Sun 6 Dec, one plan week
    "check_in": (date(2026, 11, 24), True, None),  # during the day: today's run isn't a result yet
    "check_in_sunday": (date(2026, 11, 29), True, None),
    "return_from_break": (date(2026, 11, 26), False, date(2026, 11, 30)),  # Thu, back Mon 30: Fri 27 to Sun 6 Dec
}
_EDGE_CASES = [(path, rule, edge) for path in _EDGE_PATHS for rule in ("three_in_a_row", "leg_day")
               for edge in ("first", "last")
               # A run in the 2 days before tomorrow would end the long break: there's nothing to hold there.
               if (path, rule, edge) != ("return_from_break", "three_in_a_row", "first")]


@pytest.mark.parametrize("path, rule, edge", _EDGE_CASES, ids=["-".join(case) for case in _EDGE_CASES])
def test_a_run_moved_onto_either_edge_of_the_coachs_days_is_held_to_the_days_just_outside_them(
        backend_db, path, rule, edge):
    from backend.plan_validation import check_check_in

    today, is_check_in, back = _EDGE_PATHS[path]
    first = today + timedelta(days=1)
    last = max(today + timedelta(days=7), back + timedelta(days=6)) if back else today + timedelta(days=7)
    day, mover = (first, first + timedelta(days=3)) if edge == "first" else (last, last - timedelta(days=3))
    if rule == "three_in_a_row":
        outside = [today - timedelta(days=1), today] if edge == "first" else [last + timedelta(days=1),
                                                                             last + timedelta(days=2)]
        problem = f"{min(outside[0], day)}: three run days in a row"
    else:
        outside = [today if edge == "first" else last + timedelta(days=1)]
        problem = f"{outside[0]}: leg strength next to a run day"

    def status(run_day):  # today's run is a result at night, still planned during a check-in
        return "done" if run_day < today or (run_day == today and not is_check_in) else "planned"

    runs = [("mover", mover.isoformat(), "planned")]
    if back and mover != back:
        runs.append(("back", back.isoformat(), "planned"))
    if rule == "three_in_a_row":
        runs += [(f"outside-{index}", run_day.isoformat(), status(run_day)) for index, run_day in enumerate(outside)]
    database, user_id, plan_id, ids = _seeded(backend_db, *runs)
    if rule == "leg_day":
        database.batch([strength_workout_row(user_id, plan_id, day=outside[0].isoformat())])
    if back:  # resumed after the plan's first 14 days without a run: every run from the first one back moved
        resume_id = new_id()
        database.execute("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
                         " VALUES (?, ?, ?, 'app_edit', 'pause', 'x', 0, '2026-11-25T00:00:00+00:00')",
                         (resume_id, user_id, plan_id))
        database.execute("UPDATE workouts SET adjustment_id = ? WHERE scheduled_date >= ?", (resume_id, back.isoformat()))
    done_today = [WorkoutOutcome(ids[key], "Easy run", "completed", "a", 30.0, 30, None)
                  for key, run_day, run_status in runs if run_day == today.isoformat() and run_status == "done"]
    move = change("move", ids["mover"], mover.isoformat(), day.isoformat())

    if is_check_in:  # check_in.py passes no results: it runs during the day
        situation = plan_adjustment.build_situation(database, user_id, today, DayComparison([], []), check_in={
            "reason": "busy", "missed_in_a_row": 2, "missed_runs": []})
        problems = check_check_in(dict(sample_adjustment(move), goal_shift_days=0, restart_workouts=[]), situation)
    else:
        situation = plan_adjustment.build_situation(database, user_id, today, DayComparison(done_today, []))
        assert ("return_from_break" in situation) is bool(back)
        problems = check_adjustment(sample_adjustment(move), situation)

    assert any(problem in found for found in problems), problems


# The same for a check-in's restart weeks (from Mon 30 Nov, for a 7- or 14-day goal shift): a restart run on their first
# or last day is held to the runs and leg days either side; the runs from Mon 30 move behind them.
@pytest.mark.parametrize("rule, edge, shift", [
    ("three_in_a_row", "first", 7), ("leg_day", "first", 7),
    ("three_in_a_row", "last", 7), ("leg_day", "last", 7), ("three_in_a_row", "last", 14), ("leg_day", "last", 14),
], ids=lambda value: str(value))
def test_a_restart_run_on_either_edge_of_the_restart_weeks_is_held_to_the_days_just_outside_them(
        backend_db, rule, edge, shift):
    from backend.plan_validation import check_check_in

    restart_from = date(2026, 11, 30)
    last = restart_from + timedelta(days=shift - 1)
    day = restart_from if edge == "first" else last
    # Wed 25 Nov sets this week's longest run (30 min); runs on Mon 30 and Tue 1 move `shift` days later.
    runs = [("wed", "2026-11-25", "planned")]
    if rule == "three_in_a_row":
        runs += ([("sat", "2026-11-28", "planned"), ("sun", "2026-11-29", "planned")] if edge == "first"
                 else [("mon", "2026-11-30", "planned"), ("tue", "2026-12-01", "planned")])
        problem = f"{'2026-11-28' if edge == 'first' else last}: three run days in a row"
    else:
        leg_day = restart_from - timedelta(days=1) if edge == "first" else last + timedelta(days=1)
        problem = f"{leg_day}: leg strength next to a run day"
    database, user_id, plan_id, _ = _seeded(backend_db, *runs)
    database.execute("UPDATE plans SET target_date = '2027-01-10' WHERE id = ?", (plan_id,))
    if rule == "leg_day":
        database.batch([strength_workout_row(user_id, plan_id, day=leg_day.isoformat())])
    start = date(2026, 11, 16)
    # The edge run, plus a Wednesday run in any other restart week (each needs one).
    restart_days = [day] + [restart_from + timedelta(days=offset + 2) for offset in range(0, shift, 7)
                            if not restart_from + timedelta(days=offset) <= day < restart_from + timedelta(days=offset + 7)]
    restart = [easy_run_workout(run_day, (run_day - start).days // 7 + 1, 15) for run_day in restart_days]
    situation = plan_adjustment.build_situation(database, user_id, date(2026, 11, 24), DayComparison([], []),
                                                check_in={"reason": "busy", "missed_in_a_row": 2, "missed_runs": []})

    problems = check_check_in(dict(sample_adjustment(no_change=True), goal_shift_days=shift,
                                   restart_workouts=restart), situation)

    assert any(problem in found for found in problems), problems


def test_yesterdays_hard_session_from_last_plan_week_doesnt_count_in_this_weeks_cap(backend_db):
    # [A11] Monday 23 Nov is day 1 of plan week 2; Sunday's intervals were week 1. Swapping Friday's easy run for
    # intervals is this week's first hard session, so it's saved.
    database, user_id, _, ids = _seeded(
        backend_db, ("sunday", "2026-11-22", "done", "intervals"), ("today", "2026-11-23", "missed"),
        ("fri", "2026-11-27", "planned"))
    intervals = dict(_new_run("2026-11-27", "intervals", "Intervals"), week=2)
    reply = json.dumps(sample_adjustment(change("modify", ids["fri"], "2026-11-27", "2026-11-27", workout=intervals)))
    client = FakeClient(text=reply)

    outcome = _adjust(database, user_id, _missed(ids["today"]), client, today=date(2026, 11, 23),
                      now=datetime(2026, 11, 23, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, len(client.calls)) == (True, 1), outcome
    assert _nightly_data(client.calls[0])["week_so_far"] == [
        {"date": "2026-11-22", "week": 1, "session_type": "intervals", "duration_min": 30, "run_min": 30}]


def test_a_move_after_an_unplanned_run_yesterday_and_a_run_today_making_three_in_a_row_is_refused(
        backend_db):
    # [A12] Yesterday she ran from Runna's entry (saved as a done one-off, no plan) and ran today's planned run.
    # Moving Thursday's run to tomorrow makes three run days in a row; nothing may be saved.
    database, user_id, _, ids = _seeded(
        backend_db, ("sunday_missed", "2026-11-22", "missed"), ("sunday_ran", "2026-11-22", "done", "easy_run", False),
        ("today", "2026-11-23", "done"), ("thu", "2026-11-26", "planned"))
    comparison = DayComparison(outcomes=[WorkoutOutcome(ids["today"], "Easy run", "completed", "a", 30.0, 30, None)],
                               extras=[])
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["thu"], "2026-11-26", "2026-11-24"))))

    outcome = _adjust(database, user_id, comparison, client, today=date(2026, 11, 23),
                      now=datetime(2026, 11, 23, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, outcome.status) == (False, "invalid"), outcome
    assert ("2026-11-24", "planned") not in _workouts(database, user_id)


def test_tonights_data_carries_her_ratings_and_notes_for_done_runs_in_the_last_7_days(backend_db):
    # Tuesday 24 Nov: the last 7 days are Wed 18 to Tue 24 Nov. A done one-off counts (a hard unplanned run still
    # matters); a rating older than the window or on a run that isn't done stays out.
    database, user_id, _, ids = _seeded(
        backend_db, ("too_old", "2026-11-17", "done"), ("first_day", "2026-11-18", "done", "intervals"),
        ("missed", "2026-11-20", "missed"), ("one_off", "2026-11-22", "done", None, False),
        ("today", "2026-11-24", "done"))
    database.batch([
        feedback_row(user_id, ids["too_old"], "hard"),
        feedback_row(user_id, ids["first_day"], "hard", note="Legs felt heavy from the start."),
        feedback_row(user_id, ids["missed"], "easy"),
        feedback_row(user_id, ids["one_off"], "easy"),
        feedback_row(user_id, ids["today"], "just_right"),
    ])
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    assert _adjust(database, user_id, DayComparison(outcomes=[], extras=[]), client).ok

    assert _nightly_data(client.calls[0])["recent_feedback"] == [
        {"date": "2026-11-18", "session_type": "intervals", "felt": "hard", "note": "Legs felt heavy from the start."},
        {"date": "2026-11-22", "session_type": "run", "felt": "easy", "note": None},
        {"date": "2026-11-24", "session_type": "easy_run", "felt": "just_right", "note": None},
    ]


NEXT_MONDAY = {"date": "2026-12-07", "week": 4, "session_type": "easy_run", "duration_min": 30, "run_min": 30}
NEXT_TUESDAY = {"date": "2026-12-08", "week": 4, "session_type": "easy_run", "duration_min": 30, "run_min": 30}


@pytest.mark.parametrize("today, later", [
    # The coming 7 days end Tue 1 Dec, mid plan week 3 (Mon 30 Nov to Sun 6 Dec): Wednesday's run is past them, and
    # the rest of the week already holds the 2 days three run days in a row reach.
    (TUESDAY, [{"date": "2026-12-02", "week": 3, "session_type": "easy_run", "duration_min": 30, "run_min": 30}]),
    # They end Sun 6 Dec, the last day of plan week 3: the 2 days after it are past them.
    (date(2026, 11, 29), [NEXT_MONDAY, NEXT_TUESDAY]),
], ids=["window_ends_mid_week", "window_ends_on_the_last_day"])
def test_tonights_data_carries_the_plans_split_and_the_rest_of_the_plan_week_past_the_coming_7_days(
        backend_db, today, later):
    # Ad-hoc runs stay out; next plan week's runs count (in their own week 4) only within 2 days of the last day a run
    # can move to, for three run days in a row. Strength days run one day past the plan week (a leg day on
    # Mon 7 Dec rules out a run on Sun 6, the last day a run can move to when the window ends there); a skipped one
    # and one two days past stay out.
    database, user_id, plan_id, _ = _seeded(
        backend_db, ("wed", "2026-12-02", "planned"), ("adhoc", "2026-12-03", "planned", "easy_run", False),
        ("next_mon", "2026-12-07", "planned"), ("next_tue", "2026-12-08", "planned"),
        ("next_wed", "2026-12-09", "planned"))
    database.execute("UPDATE plans SET days_per_week = 3, strength_days_per_week = 1 WHERE id = ?", (plan_id,))
    database.batch([strength_workout_row(user_id, plan_id, day="2026-12-04"),
                    strength_workout_row(user_id, plan_id, day="2026-12-05", status="skipped"),
                    strength_workout_row(user_id, plan_id, day="2026-12-07"),
                    strength_workout_row(user_id, plan_id, day="2026-12-08")])
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    assert _adjust(database, user_id, DayComparison(outcomes=[], extras=[]), client, today=today).ok
    data = _nightly_data(client.calls[0])

    assert (data["weekly_split"], data["later_in_plan_week"]) == ({"run_days": 3, "strength_days": 1}, later)
    assert data["heart_rate"] is None  # no values saved: the coach writes effort targets
    assert data["strength_days"] == [
        {"date": "2026-12-04", "week": 3, "session_type": "strength", "title": "Legs and glutes"},
        {"date": "2026-12-07", "week": 4, "session_type": "strength", "title": "Legs and glutes"}]


def test_a_check_ins_data_carries_her_strength_days_through_the_day_after_the_longest_restart(backend_db):
    # Tue 24 Nov: restart weeks may fill Mon 30 Nov to Sun 13 Dec (a 14-day shift), and a shift doesn't move
    # strength days, so they run to Mon 14 Dec; one on Tue 15 Dec stays out.
    database, user_id, plan_id, _ = _seeded(backend_db)
    database.batch([strength_workout_row(user_id, plan_id, day=day) for day in ("2026-12-13", "2026-12-14",
                                                                                "2026-12-15")])

    situation = plan_adjustment.build_situation(database, user_id, TUESDAY, DayComparison(outcomes=[], extras=[]),
                                                check_in={"reason": "busy", "missed_in_a_row": 2, "missed_runs": []})

    assert situation["check_in"]["restart_from"] == "2026-11-30"
    assert [day["date"] for day in situation["strength_days"]] == ["2026-12-13", "2026-12-14"]


def test_a_check_ins_data_carries_her_strength_days_through_the_day_after_a_shift_moves_her_last_run(backend_db):
    # Tue 24 Nov: Sun 6 Dec's run would move to Sun 20 Dec with a 14-day shift, and strength days don't move, so
    # the coach and checks see them to Mon 21 Dec; one on Tue 22 Dec stays out.
    database, user_id, plan_id, _ = _seeded(backend_db, ("sun", "2026-12-06", "planned"))
    database.batch([strength_workout_row(user_id, plan_id, day=day) for day in ("2026-12-21", "2026-12-22")])

    situation = plan_adjustment.build_situation(database, user_id, TUESDAY, DayComparison(outcomes=[], extras=[]),
                                                check_in={"reason": "busy", "missed_in_a_row": 2, "missed_runs": []})

    assert situation["check_in"]["runs_from_restart"] == [{"date": "2026-12-06", "duration_min": 30, "run_min": 30}]
    assert [day["date"] for day in situation["strength_days"]] == ["2026-12-21"]


def test_the_coach_gets_each_planned_runs_running_minutes_from_its_saved_steps_walks_left_out(backend_db):
    # Tue 24 Nov, plan week 2: this week's Wed 25 and next week's Wed 2 Dec are 30-min walk/runs saved as Cadence
    # writes them (5 min walk, 6 × (1 min run, 140 s walk), 5 min walk): 6 running minutes each. Every coach-change
    # time rule counts them, so the coach sees them in `upcoming`, `runs_from_restart` and the restart caps.
    database, user_id, plan_id, _ = _seeded(backend_db)
    steps = json.dumps(coros_steps(walk_run_workout(date(2026, 11, 25), 2, 30, 6)["blocks"], None))
    database.batch([workout_row(user_id, plan_id, day=day, steps_json=steps, planned_duration_s=1800,
                                session_type="walk_run") for day in ("2026-11-25", "2026-12-02")])

    situation = plan_adjustment.build_situation(database, user_id, TUESDAY, DayComparison(outcomes=[], extras=[]),
                                                check_in={"reason": "busy", "missed_in_a_row": 2, "missed_runs": []})

    assert [(item["date"], item["duration_min"], item["run_min"]) for item in situation["upcoming"]] == [
        ("2026-11-25", 30, 6)]
    assert situation["check_in"]["runs_from_restart"] == [{"date": "2026-12-02", "duration_min": 30, "run_min": 6}]
    assert situation["check_in"]["restart_rules"] == {"run_days": 4, "longest_run_min": 30, "week_total_min": 30,
                                                      "longest_run_run_min": 6, "week_total_run_min": 6}


def test_a_move_that_puts_a_plan_week_over_its_run_days_twice_is_a_failed_night_with_nothing_saved(
        backend_db):
    # Plan week 2 holds Mon (done), Thu, Sat and Sun: the plan's 4 run days. Today's missed run moved to
    # Wednesday makes 5, on the first reply and the retry.
    database, user_id, _, ids = _seeded(
        backend_db, ("monday", "2026-11-23", "done"), ("today", "2026-11-24", "missed"),
        ("thu", "2026-11-26", "planned"), ("sat", "2026-11-28", "planned"), ("sun", "2026-11-29", "planned"))
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-24", "2026-11-25"))))

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, len(client.calls)) == (False, "invalid", 2), outcome
    assert "week 2: 5 run days; the plan has 4" in json.dumps(client.calls[1]["messages"])
    assert _workouts(database, user_id) == [("2026-11-23", "done"), ("2026-11-24", "missed"),
                                            ("2026-11-26", "planned"), ("2026-11-28", "planned"),
                                            ("2026-11-29", "planned")]
    assert database.execute("SELECT id FROM adjustments") == []


def test_a_plan_whose_split_cant_work_is_a_situation_error_without_asking_the_planner(backend_db):
    # [A4] 5 run days fits the database but not the weekly split's rules: the night stops before any planner call.
    database, user_id, plan_id, ids = _seeded(backend_db, ("today", "2026-11-24", "missed"))
    database.execute("UPDATE plans SET days_per_week = 5 WHERE id = ?", (plan_id,))
    client = FakeClient(text=json.dumps(sample_adjustment(no_change=True)))

    outcome = _adjust(database, user_id, _missed(ids["today"]), client)

    assert (outcome.ok, outcome.status, outcome.error_type, client.calls) == (
        False, "situation_error", "WeeklySplitError", [])


def test_a_run_she_added_and_did_today_is_a_run_day_so_moving_a_missed_run_to_tomorrow_making_three_is_refused(
        backend_db):
    # [A10] Monday 23 Nov: she ran Sunday's plan run, missed today's plan run but did the run she added for today
    # from its watch entry. Moving today's missed run to tomorrow makes Sun, Mon, Tue three run days in a row: a done
    # added run counts like any run she did, so nothing may be saved.
    database, user_id, _, ids = _seeded(
        backend_db, ("sunday", "2026-11-22", "done"), ("today", "2026-11-23", "missed"),
        ("added", "2026-11-23", "done", "easy_run", False))
    database.execute("UPDATE workouts SET coros_name = 'Cadence · Added run · 30 min', title = 'Added run'"
                     " WHERE id = ?", (ids["added"],))
    comparison = DayComparison(outcomes=[
        WorkoutOutcome(ids["today"], "Easy run", "missed", None, 30.0, None, None),
        WorkoutOutcome(ids["added"], "Added run", "completed", "a", 30.0, 30, None, ad_hoc=True)], extras=[])
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["today"], "2026-11-23", "2026-11-24"))))

    outcome = _adjust(database, user_id, comparison, client, today=date(2026, 11, 23),
                      now=datetime(2026, 11, 23, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, outcome.status) == (False, "invalid"), outcome
    assert ("2026-11-24", "planned") not in _workouts(database, user_id)


def test_a_run_she_added_and_missed_today_cant_be_moved_by_the_planner(backend_db):
    # [A11] A missed added run is a one-off: it never reaches the planner, so a reply moving it is refused and
    # nothing is saved, while today's missed plan run still can be.
    database, user_id, _, ids = _seeded(
        backend_db, ("today", "2026-11-23", "missed"), ("added", "2026-11-23", "missed", "easy_run", False))
    comparison = DayComparison(outcomes=[
        WorkoutOutcome(ids["today"], "Easy run", "missed", None, 30.0, None, None),
        WorkoutOutcome(ids["added"], "Added run", "missed", None, 30.0, None, None, ad_hoc=True)], extras=[])
    client = FakeClient(text=json.dumps(sample_adjustment(change("move", ids["added"], "2026-11-23", "2026-11-25"))))

    outcome = _adjust(database, user_id, comparison, client, today=date(2026, 11, 23),
                      now=datetime(2026, 11, 23, 11, 0, tzinfo=timezone.utc))

    assert (outcome.ok, outcome.status) == (False, "invalid"), outcome
    assert ("2026-11-25", "planned") not in _workouts(database, user_id)


@pytest.mark.parametrize("columns, expected", [
    ({"progression": "habit", "max_run_min": 45}, {"name": "habit", "max_run_min": 45}),
    ({"progression": "goal_date", "max_run_min": None}, {"name": "goal_date", "max_run_min": None}),
    ({}, {"name": "balanced", "max_run_min": None}),  # a plan made before progression: balanced, no cap
], ids=["habit_capped", "goal_date", "older_plan"])
def test_the_coachs_data_carries_the_plans_progression_and_run_cap(backend_db, columns, expected):
    database, user_id, plan_id, _ = _seeded(backend_db, ("thu", "2026-11-26", "planned"))
    for column, value in columns.items():
        database.execute(f"UPDATE plans SET {column} = ? WHERE id = ?", (value, plan_id))

    situation = plan_adjustment.build_situation(database, user_id, TUESDAY, DayComparison(outcomes=[], extras=[]))

    assert situation["progression"] == expected
