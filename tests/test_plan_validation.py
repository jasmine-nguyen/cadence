"""Planner reply checks (`backend/plan_validation.py`): a new plan or a nightly adjustment is checked for
shape, then for the coaching rules, before anything can use it.

Seam: `check_new_plan(reply, goal)` and `check_adjustment(reply, situation)`, which return a list of
problems (empty when the reply passes).
"""

import json
import sqlite3
from datetime import date, timedelta

import pytest

from backend.plan_validation import (
    _missing_leg_day_problems, check_adjustment, check_check_in, check_new_plan, check_pace_change, check_reschedule,
    check_strength_workout,
    estimate_strength_seconds, is_light_leg_workout,
    strength_focus,
)
from backend.exercise_catalog import ALWAYS_ALLOWED, NAME_WORD_ACCESSORY
from backend.planned_workouts import SKIP_REASONS
from backend.strength_days import light_legs_sql
from backend.weekly_split import WeeklySplit, first_week_split
from tests.support.plan_goals import sample_goal
from tests.support.health_summaries import LUTEAL_CYCLE, POOR_RECOVERY
from tests.support.strength_replies import (
    sample_strength_reply, sample_upper_core_reply, strength_request,
)
from tests.support.plan_replies import (
    HABIT_RUN_MINUTES, RUN_MINUTES, FIFTEEN_PERCENT_IN_WEEK_2, change, plan_with, plan_with_strength, plan_with_workout,
    pace_change_reply, plan_with_workouts, plan_without_week_field, easy_run_workout,
    sample_adjustment, sample_plan, sample_situation, walk_run_workout,
)

LAST = len(sample_plan()["workouts"]) - 1
WEEK_8_MONDAY = next(i for i, w in enumerate(sample_plan()["workouts"]) if w["week"] == 8)
EASY_RUN = dict(sample_plan()["workouts"][0], date="2026-11-27")  # 20 min, 10 of them running


def _minutes(week, per_run):
    minutes = list(RUN_MINUTES)
    minutes[week - 1] = per_run
    return sample_plan(run_minutes=tuple(minutes))


PLAN_CASES = {
    # Good: 8 min a week while weeks are short, and the rebound after each deload.
    "valid": (sample_plan(), True),
    "upper_body_strength_next_to_a_long_run": (plan_with_strength("2026-11-28", "Upper body and core"), True),
    # Tue 24 Nov sits between easy runs, so that week's only strength day must work the legs; the last week needn't.
    "no_leg_day_in_a_week_with_room_for_one": (plan_with_strength("2026-11-24", "Upper body and core"), False),
    "unknown_session_type": (plan_with_workout(0, session_type="tempo"), False),
    "string_for_an_array": (plan_with(workouts="none"), False),
    "week_without_a_title": (plan_without_week_field(2, "title"), False),
    # Coaching rules.
    "weeks_total_not_the_goal": (plan_with(weeks_total=9), False),
    "week_wrong_for_its_date": (plan_with_workout(0, week=2), False),
    "intervals_and_fartlek_in_one_week": (plan_with_workout(WEEK_8_MONDAY, session_type="fartlek"), False),
    # The plan's leg days are written light: between Mon's and Wed's easy runs is fine, beside Sun's long run isn't.
    "leg_strength_between_easy_runs": (plan_with_strength("2026-11-24", "Legs and glutes"), True),
    "full_body_strength_next_to_a_long_run": (plan_with_strength("2026-11-28", "Full body and core"), False),
    "leg_strength_next_to_a_long_run": (plan_with_strength("2026-11-28", "Legs and glutes"), False),
    "over_15_percent": (_minutes(6, 19), False),  # 64 → 76 min; each run is only 3 min longer
    "over_8_min_in_a_short_week": (_minutes(2, 13), False),  # 40 → 52 min
}

ADJUSTMENT_CASES = {
    "move_missed_run_from_today": (sample_adjustment(), True),
    "no_change": (sample_adjustment(no_change=True), True),
    "date_on_today": (sample_adjustment(change("move", "w-2", "2026-11-26", "2026-11-24")), False),
    "date_beyond_the_week": (sample_adjustment(change("move", "w-2", "2026-11-26", "2026-12-02")), False),
    "move_carrying_a_workout": (
        sample_adjustment(change("move", "w-2", "2026-11-26", "2026-11-27", workout=EASY_RUN)), False),
    "remove_with_a_different_date": (sample_adjustment(change("remove", "w-2", "2026-11-26", "2026-11-27")), False),
    "workout_date_not_the_change_date": (  # a modify of w-2 on the 26th whose workout says the 27th
        sample_adjustment(change("modify", "w-2", "2026-11-26", "2026-11-26", workout=EASY_RUN)), False),
    "same_workout_changed_twice": (sample_adjustment(change("move", "w-2", "2026-11-26", "2026-11-27"),
                                                     change("remove", "w-2", "2026-11-26", "2026-11-26")), False),
}


@pytest.mark.parametrize(
    "check, reply, context, passes",
    # Room for one strength day, so the strength cases test placement, not the split.
    [(check_new_plan, reply, sample_goal(strength_days=1), passes) for reply, passes in PLAN_CASES.values()]
    + [(check_adjustment, reply, sample_situation(), passes) for reply, passes in ADJUSTMENT_CASES.values()],
    ids=[f"plan-{name}" for name in PLAN_CASES] + [f"adjustment-{name}" for name in ADJUSTMENT_CASES],
)
def test_replies_that_break_the_shape_or_a_coaching_rule_get_problems_and_good_ones_get_none(
        check, reply, context, passes):
    problems = check(reply, context)

    assert isinstance(problems, list) and all(isinstance(problem, str) for problem in problems)
    if passes:
        assert problems == []
    else:
        assert problems, "a broken reply must be reported"


def _upcoming(workout_id, day, week, session_type, minutes=30, run_min=None):
    """A coming-week item of `minutes`, `run_min` of them running (all of them unless given)."""
    title = {"intervals": "Intervals", "fartlek": "Fartlek"}.get(session_type, "Easy run")
    return {"workout_id": workout_id, "date": day, "week": week, "session_type": session_type, "title": title,
            "duration_min": minutes, "run_min": minutes if run_min is None else run_min}


# Saturday 28 Nov: plan week 1 ends Sunday 29 Nov, week 2 starts Monday 30 Nov.
WEEK_EDGE = dict(sample_situation(), today="2026-11-28", today_outcomes=[], upcoming=[
    _upcoming("w-a", "2026-11-29", 1, "intervals"), _upcoming("w-e", "2026-11-30", 2, "easy_run"),
    _upcoming("w-b", "2026-12-01", 2, "intervals"),
])
FARTLEK_ON_MONDAY = dict(sample_plan()["workouts"][0], date="2026-11-30", week=2, session_type="fartlek",
                         title="Fartlek", duration_min=30)

COMING_WEEK_CASES = {
    # [A9] from_date must be the workout's current date.
    "from_date_not_its_current_date": (sample_adjustment(change("move", "w-e", "2026-12-02", "2026-12-03")), False),
    # [A10] A modify that makes a second hard session in a week.
    "modify_makes_a_second_hard_session": (
        sample_adjustment(change("modify", "w-e", "2026-11-30", "2026-11-30", workout=FARTLEK_ON_MONDAY)), False),
    # [A11] Moving Sunday's intervals (week 1) to a free Wednesday puts two hard sessions in plan week 2.
    "move_hard_session_into_a_week_that_has_one": (
        sample_adjustment(change("move", "w-a", "2026-11-29", "2026-12-02")), False),
    # [A12] A move onto a date that already has a workout makes two workouts on one date.
    "move_onto_a_date_that_has_a_workout": (
        sample_adjustment(change("move", "w-e", "2026-11-30", "2026-12-01")), False),
}


@pytest.mark.parametrize("reply, passes", COMING_WEEK_CASES.values(), ids=COMING_WEEK_CASES)
def test_adjustment_changes_are_checked_against_the_coming_week_across_a_plan_week_boundary(reply, passes):
    problems = check_adjustment(reply, WEEK_EDGE)

    assert (problems == []) is passes, problems


def _easy_run_of(day, week, stated_min, block_s):
    """An easy run whose reply says `stated_min` minutes while its blocks (what is saved and sent) last `block_s`."""
    return dict(sample_plan()["workouts"][0], date=day, week=week, duration_min=stated_min,
                blocks=[{"repeat": 1, "steps": [{"kind": "run", "effort": "easy", "duration_s": block_s}]}])


# WEEK_EDGE plans 60 min in plan week 2, so it may hold 61 (a rounding minute): a change never adds running time.
BLOCK_LENGTH_CASES = {
    # Monday's 30-min run stated as 30 but with 45 min of blocks: 105 min reach the watch.
    "modify_with_longer_blocks": (change("modify", "w-e", "2026-11-30", "2026-11-30",
                                         workout=_easy_run_of("2026-11-30", 2, 30, 2700)), False),
}


@pytest.mark.parametrize("one_change, passes", BLOCK_LENGTH_CASES.values(), ids=BLOCK_LENGTH_CASES)
def test_an_adjustments_minutes_count_an_added_or_changed_run_by_its_blocks_not_its_stated_minutes(one_change, passes):
    problems = check_adjustment(sample_adjustment(one_change), WEEK_EDGE)

    if passes:
        assert problems == []
    else:
        assert any("a change never adds running time" in problem for problem in problems), problems


# The plan already rises up to 10% a week, so a change that adds minutes, even within 10% of the planned week,
# could take a week past the rule: the nightly coach and a check-in add none.
ADDED_TIME_CASES = {
    # (reply, situation, the problem it must report, or None when it passes)
    # Monday's 30-min run made 38: plan week 2 holds 68 min after 60 planned.
    "nightly_run_made_longer": (
        sample_adjustment(change("modify", "w-e", "2026-11-30", "2026-11-30",
                                 workout=_easy_run_of("2026-11-30", 2, 38, 2280))),
        WEEK_EDGE, "plan week 2: 68 min after 60 planned; a change never adds running time"),
    "nightly_run_added": (
        sample_adjustment(change("add", date="2026-12-03", workout=_easy_run_of("2026-12-03", 2, 8, 480))),
        WEEK_EDGE, "plan week 2: 68 min after 60 planned"),
    "nightly_same_minutes_pass": (
        sample_adjustment(change("modify", "w-e", "2026-11-30", "2026-11-30",
                                 workout=_easy_run_of("2026-11-30", 2, 31, 1860))),
        WEEK_EDGE, None),
}


@pytest.mark.parametrize("reply, situation, problem", ADDED_TIME_CASES.values(), ids=ADDED_TIME_CASES)
def test_an_adjustment_never_adds_running_time_to_the_planned_coming_week(reply, situation, problem):
    problems = check_adjustment(reply, situation)

    if problem is None:
        assert problems == []
    else:
        assert any(problem in found for found in problems), problems


def _strength_day(day, title):
    return {"date": day, "week": 2, "session_type": "strength", "title": title}


SAVED_STRENGTH_CASES = {
    # Monday's run moved to Wed 2 Dec sits the day before Thursday's saved leg day.
    "move_next_to_a_saved_leg_day": ("Legs and glutes", "2026-12-02", False),
    "move_onto_a_saved_strength_day": ("Upper body and core", "2026-12-03", False),
    "move_next_to_a_saved_upper_core_day": ("Upper body and core", "2026-12-02", True),
    "move_two_days_clear_of_a_saved_leg_day": ("Legs and glutes", "2026-12-05", True),
}


@pytest.mark.parametrize("title, new_date, passes", SAVED_STRENGTH_CASES.values(), ids=SAVED_STRENGTH_CASES)
def test_an_adjustment_keeps_runs_off_and_away_from_her_saved_strength_days(title, new_date, passes):
    situation = dict(WEEK_EDGE, weekly_split={"run_days": 4, "strength_days": 1},
                     strength_days=[_strength_day("2026-12-03", title)])

    problems = check_adjustment(sample_adjustment(change("move", "w-e", "2026-11-30", new_date)), situation)

    assert (problems == []) is passes, problems


def _reordered(plan, field, i, j):
    plan[field][i], plan[field][j] = plan[field][j], plan[field][i]
    return plan


MORE_PLAN_CASES = {
    "extra_field": plan_with(notes="extra"),  # [A3]
    "not_a_date": plan_with_workout(0, date="23/11/2026"),  # [A4]
    "workouts_out_of_date_order": _reordered(sample_plan(), "workouts", 0, 1),  # [A5]
    "too_few_weeks_listed": plan_with(weeks=sample_plan()["weeks"][:9]),  # [A5]
    "block_repeated_zero_times": plan_with_workout(LAST, blocks=[
        {"repeat": 0, "steps": [{"kind": "run", "effort": "easy", "duration_s": 600}]}]),
    "block_with_no_steps": plan_with_workout(LAST, blocks=[{"repeat": 1, "steps": []}]),
    "zero_second_step": plan_with_workout(LAST, blocks=[
        {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 0}]}]),
}


@pytest.mark.parametrize("reply", MORE_PLAN_CASES.values(), ids=MORE_PLAN_CASES)
def test_a_plan_with_an_unknown_field_a_bad_date_or_out_of_order_entries_gets_problems(reply):
    assert check_new_plan(reply, sample_goal())


# Jas's usual Tue/Thu/Sat/Sun runs, plan starting Mon 23 Nov. Saturday 28 Nov: no workout sits on a Monday, so
# the coming week alone can't tell whether week 2 starts on Mon 30 Nov or Tue 1 Dec.
TUE_THU_SAT_SUN = dict(sample_situation(), today="2026-11-28", today_outcomes=[], upcoming=[
    _upcoming("w-a", "2026-11-29", 1, "intervals"), _upcoming("w-b", "2026-12-01", 2, "intervals"),
    _upcoming("w-c", "2026-12-03", 2, "easy_run"), _upcoming("w-d", "2026-12-05", 2, "easy_run"),
])


TUE_THU_SAT_SUN_CASES = {
    # [A13] Sunday's intervals moved to Monday sit in the same 7 days as Tuesday's, back to back: when the
    # week a date falls in can't be told, the cap must still hold rather than let both through.
    "hard_session_moved_onto_the_unsettled_monday": (
        sample_adjustment(change("move", "w-a", "2026-11-29", "2026-11-30")), False),
}


@pytest.mark.parametrize("reply, passes", TUE_THU_SAT_SUN_CASES.values(), ids=TUE_THU_SAT_SUN_CASES)
def test_a_moved_hard_session_is_capped_in_every_week_it_could_fall_in_without_false_alarms(reply, passes):
    problems = check_adjustment(reply, TUE_THU_SAT_SUN)

    assert (problems == []) is passes, problems


def _today(workout_id, status, session_type="easy_run", day="2026-11-24"):
    """One of today's outcomes, shaped like the nightly data: status done or missed, with its session and minutes."""
    return {"workout_id": workout_id, "date": day, "title": "Intervals" if session_type == "intervals" else "Easy run",
            "status": status, "session_type": session_type, "duration_min": 30, "run_min": 30,
            "actual_min": 30 if status == "done" else None}


def _tonight(today_outcomes, upcoming, today="2026-11-24", week_so_far=()):
    """A night in plan week 1 (the plan starts Mon 23 Nov), with the plan's start and this plan week so far."""
    return dict(sample_situation(), today=today, plan_start_date="2026-11-23", today_outcomes=today_outcomes,
                upcoming=upcoming, week_so_far=list(week_so_far), unplanned_runs=[])


TONIGHT_CASES = {
    # Only a missed workout from today can move: a done one already happened.
    "move_of_a_done_run_from_today": (
        _tonight([_today("w-1", "done")], [_upcoming("w-2", "2026-11-27", 1, "easy_run")]),
        sample_adjustment(change("move", "w-1", "2026-11-24", "2026-11-26")), False),
    # Wed, Thu (today's missed run moved there) and Fri.
    "move_makes_three_run_days_in_a_row": (
        _tonight([_today("w-1", "missed")],
                 [_upcoming("w-2", "2026-11-25", 1, "easy_run"), _upcoming("w-3", "2026-11-27", 1, "easy_run")]),
        sample_adjustment(change("move", "w-1", "2026-11-24", "2026-11-26")), False),
    # She missed today's run but ran from Runna's entry: Mon (done), Tue (that run) and Wed (Friday's run moved).
    "move_next_to_todays_unplanned_run_makes_three_in_a_row": (
        dict(_tonight([_today("w-1", "missed")], [_upcoming("w-3", "2026-11-27", 1, "easy_run")],
                      week_so_far=[{"date": "2026-11-23", "week": 1, "session_type": "easy_run"}]),
             unplanned_runs=[{"date": "2026-11-24", "sport_name": "Run", "minutes": 30}]),
        sample_adjustment(change("move", "w-3", "2026-11-27", "2026-11-25")), False),
}


@pytest.mark.parametrize("situation, reply, passes", TONIGHT_CASES.values(), ids=TONIGHT_CASES)
def test_an_adjustment_counts_todays_outcomes_and_this_plan_week_for_the_weekly_rules(situation, reply, passes):
    problems = check_adjustment(reply, situation)

    assert (problems == []) is passes, problems


_SKIPPED_TODAY = dict(_today("w-1", "skipped"), skip_reason="too-busy")
_SKIPPED_FRIDAY = {"date": "2026-11-27", "week": 1, "session_type": "easy_run", "reason": "injury"}


def _skip_night(upcoming):
    return dict(_tonight([_SKIPPED_TODAY], upcoming), skipped_runs=[_SKIPPED_FRIDAY])


SKIP_CASES = {
    "move_onto_a_date_she_skipped": (
        _skip_night([_upcoming("w-2", "2026-11-29", 1, "easy_run")]),
        sample_adjustment(change("move", "w-2", "2026-11-29", "2026-11-27", kind="skip")), False),
    # [A4] A swap (same minutes, same run count), so only the skipped date can turn it down.
    "add_onto_a_date_she_skipped": (
        _skip_night([_upcoming("w-2", "2026-11-29", 1, "easy_run")]),
        sample_adjustment(change("remove", "w-2", "2026-11-29", "2026-11-29", kind="skip"),
                          change("add", date="2026-11-27", kind="skip", workout=dict(EASY_RUN, date="2026-11-27"))),
        False),
    # [A3] A run already on a skipped date (a resume shifts planned runs, never skipped rows) can still be
    # eased in place: that doesn't put a run on the skipped day.
    "ease_a_run_already_on_a_skipped_date_in_place": (
        _skip_night([_upcoming("w-2", "2026-11-27", 1, "intervals")]),
        sample_adjustment(change("modify", "w-2", "2026-11-27", "2026-11-27", kind="skip",
                                 workout=dict(EASY_RUN, date="2026-11-27"))), True),
}


@pytest.mark.parametrize("situation, reply, passes", SKIP_CASES.values(), ids=SKIP_CASES)
def test_todays_skipped_run_can_move_but_no_change_lands_on_a_skipped_date_and_no_problem_names_the_reason(
        situation, reply, passes):
    problems = check_adjustment(reply, situation)

    assert (problems == []) is passes, problems
    # Problems go into retry prompts and error output: never the skip's reason.
    assert [p for p in problems for reason in SKIP_REASONS if reason in p] == []


def _missed_today(day, minutes, status="missed", session_type="easy_run"):
    return dict(_today("w-1", status, session_type, day=day), duration_min=minutes, run_min=minutes)


# Per plan week, a coach change never makes the week's planned running time larger than it was planned, except that
# today's missed or skipped run may move to another day in its own plan week (its minutes were already that week's).
# Moving it into a later plan week counts as added time for that week. The plan starts Mon 23 Nov.
MOVED_FROM_TODAY_CASES = {
    # Sunday review: the missed 60-min long run moved to Tue 1 Dec, Monday's 30 removed: week 2 goes 156 -> 186.
    "sunday_long_run_moved_into_next_week": (
        _tonight([_missed_today("2026-11-29", 60, session_type="long_easy_run")],
                 [_upcoming("w-2", "2026-11-30", 2, "easy_run"), _upcoming("w-3", "2026-12-02", 2, "easy_run"),
                  _upcoming("w-4", "2026-12-04", 2, "easy_run", 36),
                  _upcoming("w-5", "2026-12-06", 2, "long_easy_run", 60)], today="2026-11-29"),
        sample_adjustment(change("move", "w-1", "2026-11-29", "2026-12-01"),
                          change("remove", "w-2", "2026-11-30", "2026-11-30")),
        "plan week 2: 186 min after 156 planned"),
    # Wednesday's missed 45 min moved to Mon 30 Nov, Tuesday's 30 dropped: week 2 gains 15.
    "wednesday_miss_moved_into_next_week": (
        _tonight([_missed_today("2026-11-25", 45)],
                 [_upcoming("w-2", "2026-11-27", 1, "easy_run"), _upcoming("w-3", "2026-11-29", 1, "easy_run"),
                  _upcoming("w-4", "2026-12-01", 2, "easy_run"), _upcoming("w-5", "2026-12-02", 2, "easy_run")],
                 today="2026-11-25"),
        sample_adjustment(change("move", "w-1", "2026-11-25", "2026-11-30"),
                          change("remove", "w-4", "2026-12-01", "2026-12-01")),
        "plan week 2: 75 min after 60 planned"),
}


@pytest.mark.parametrize("situation, reply, problem", MOVED_FROM_TODAY_CASES.values(), ids=MOVED_FROM_TODAY_CASES)
def test_todays_missed_or_skipped_run_may_move_within_its_own_plan_week_but_adds_time_to_a_later_one(
        situation, reply, problem):
    problems = check_adjustment(reply, situation)

    if problem is None:
        assert problems == []
    else:
        assert [p for p in problems if problem in p and "a change never adds running time" in p], problems


def _plan_without_workout(*indexes):
    plan = sample_plan()
    for index in sorted(indexes, reverse=True):
        del plan["workouts"][index]
    return plan


WEEK_10_WEDNESDAY = LAST - 2
WEEK_2_WEDNESDAY = 5  # moved to Tue 1 Dec: Sun 29 Nov, Mon 30 Nov and Tue 1 Dec run in a row

SPLIT_CASES = {
    "a_full_week_one_run_short": (_plan_without_workout(WEEK_10_WEDNESDAY), sample_goal(), False),
    # Target Wednesday 27 Jan: week 10 is a part week, so its Mon and Wed runs are enough.
    "a_part_week_at_the_end_with_fewer_runs": (
        _plan_without_workout(LAST - 1, LAST), sample_goal(target_date="2027-01-27"), True),
    "three_run_days_in_a_row": (plan_with_workout(WEEK_2_WEDNESDAY, date="2026-12-01"), sample_goal(), False),
    "strength_day_beyond_the_split": (plan_with_strength("2026-11-24", "Upper body and core"), sample_goal(), False),
}


@pytest.mark.parametrize("reply, goal, passes", SPLIT_CASES.values(), ids=SPLIT_CASES)
def test_a_new_plan_must_follow_the_goals_weekly_split_and_never_run_three_days_in_a_row(reply, goal, passes):
    problems = check_new_plan(reply, goal)

    assert (problems == []) is passes, problems


# She starts on Wed 25 Nov: week 1 is Wed to Sun, so its share of a 4-run split is 3 runs and no strength
# (`weekly_split.first_week_split`). The check works that share out from the first day: the goal's stored
# `first_week_split` (here a stale 2) is for the prompt only and never decides what week 1 may hold.
SHORT_WEEK_GOAL = sample_goal(first_day="2026-11-25", first_week_split={"run_days": 2, "strength_days": 0})


def _short_week_1_plan(week_2_per_run, drop_wednesday=False, add_thursday=False, sunday_run_min=None,
                       strength_on=None):
    """The sample plan with week 2's runs at `week_2_per_run` minutes, week 1 cut to Wed, Fri and Sun (Wednesday left
    out when dropped, a Thursday easy run added when asked), Sunday's run `sunday_run_min` long when given, and an
    upper-body strength day on `strength_on` when given."""
    plan = _minutes(2, week_2_per_run)
    if sunday_run_min is not None:
        plan["workouts"][3] = dict(easy_run_workout(date(2026, 11, 29), 1, sunday_run_min),
                                   session_type="long_easy_run")
    plan["workouts"] = plan["workouts"][2 if drop_wednesday else 1:]
    if add_thursday:
        plan["workouts"].append(easy_run_workout(date(2026, 11, 26), 1, 10))
    if strength_on is not None:
        [strength] = [w for w in plan_with_strength(strength_on, "Upper body and core")["workouts"]
                      if w["session_type"] == "strength"]
        plan["workouts"].append(strength)
    plan["workouts"].sort(key=lambda workout: workout["date"])
    return plan


SHORT_WEEK_1_CASES = {
    "week_2_over_the_full_week_rise": (_short_week_1_plan(13), "week 2: 52 run min after 40"),
    # A 15-min Sunday makes week 1 35: as a full week 35 + 1 × 10 = 45, so week 2 may hold 53 (+1 for rounding).
    "a_long_run_in_week_1_counts_once": (_short_week_1_plan(13, sunday_run_min=15), None),
    "a_long_run_in_week_1_doesnt_lift_week_2_further": (_short_week_1_plan(14, sunday_run_min=15),
                                                        "week 2: 56 run min after 45"),
    "a_run_before_the_first_day": (sample_plan(), "outside the weeks to plan (2026-11-25"),
}


@pytest.mark.parametrize("reply, problem", SHORT_WEEK_1_CASES.values(), ids=SHORT_WEEK_1_CASES)
def test_a_plan_starting_mid_week_holds_its_short_week_1_to_the_share_its_first_day_gives_and_rises_from_it_as_a_full_week(
        reply, problem):
    problems = check_new_plan(reply, SHORT_WEEK_GOAL)

    assert (problems == []) if problem is None else any(problem in p for p in problems), problems


def test_a_strength_day_over_a_short_week_1s_share_is_refused():
    # 4 runs + 1 strength a week, but Wed to Sun's share is 3 runs and no strength day.
    goal = dict(SHORT_WEEK_GOAL, strength_days=1)

    assert check_new_plan(_short_week_1_plan(12), goal) == []
    assert any("week 1: 1 strength days; at most 0" in p
               for p in check_new_plan(_short_week_1_plan(12, strength_on="2026-11-26"), goal))


@pytest.mark.parametrize("new_date, passes", [("2026-11-23", False), ("2026-11-25", True)])
def test_the_coach_never_moves_a_run_before_the_plans_first_day(new_date, passes):
    # Sunday 22 Nov, the review before a plan that starts on Tue 24 Nov (week 1 from Mon 23 Nov).
    situation = dict(_tonight([], [_upcoming("w-2", "2026-11-26", 1, "easy_run")], today="2026-11-22"),
                     is_sunday=True, plan_first_day="2026-11-24")

    problems = check_adjustment(sample_adjustment(change("move", "w-2", "2026-11-26", new_date)), situation)

    assert (problems == []) is passes, problems


def test_the_coach_never_gives_a_short_week_1_more_runs_than_its_share():
    # [A9] Sunday 22 Nov, the review before a plan starting Thu 26 Nov: week 1 (Thu to Sun) holds 2 of the 4 runs a
    # week (`first_week_split`), Thu and Sat. A third run on Sun 29 is over week 1's share, though under the full split.
    situation = dict(_tonight([], [_upcoming("w-2", "2026-11-26", 1, "easy_run"),
                                   _upcoming("w-3", "2026-11-28", 1, "easy_run")], today="2026-11-22"),
                     is_sunday=True, plan_first_day="2026-11-26")
    added = dict(sample_plan()["workouts"][0], date="2026-11-29", week=1)

    problems = check_adjustment(sample_adjustment(change("add", "", "", "2026-11-29", workout=added)), situation)

    assert any("week 1: 3 run days; the plan has 2" in p for p in problems), problems


def _held(day, session_type="easy_run", week=1):
    """A workout from this plan week so far, or later in a plan week than the coming 7 days."""
    return {"date": day, "week": week, "session_type": session_type}


WEEKLY_SPLIT_CASES = {
    # Mon (so far), Tue (today, done), Thu and Sun already make plan week 1's 4 run days: a Friday run is a 5th.
    "add_puts_week_over_its_run_days": (
        _tonight([_today("w-0", "done")], [_upcoming("w-2", "2026-11-26", 1, "easy_run", 60),
                                          _upcoming("w-3", "2026-11-29", 1, "easy_run", 60)],
                 week_so_far=[_held("2026-11-23")]),
        sample_adjustment(change("add", date="2026-11-27", workout=dict(EASY_RUN, duration_min=10))), False),
    # Thursday 26 Nov: a done planned run and a done one-off on Monday are one run day, so moving today's
    # missed run within the week keeps week 1 at 4 run days.
    "two_runs_on_one_date_count_as_one_run_day": (
        _tonight([_today("w-1", "missed", day="2026-11-26")], [_upcoming("w-2", "2026-11-28", 1, "easy_run")],
                 today="2026-11-26", week_so_far=[_held("2026-11-23"), _held("2026-11-23", "run"),
                                                  _held("2026-11-24")]),
        sample_adjustment(change("move", "w-1", "2026-11-26", "2026-11-27")), True),
}


@pytest.mark.parametrize("situation, reply, passes", WEEKLY_SPLIT_CASES.values(), ids=WEEKLY_SPLIT_CASES)
def test_an_adjustment_cannot_put_a_plan_week_over_the_plans_run_days(situation, reply, passes):
    problems = check_adjustment(reply, situation)

    assert (problems == []) is passes, problems


def _check_in_night(reason="injury", upcoming=(), allowed=(0,)):
    """sample_situation() (Tue 24 Nov, an easy 30 min run on Thu 26) as a check-in with `reason`."""
    situation = sample_situation()
    return dict(situation, upcoming=situation["upcoming"] + list(upcoming), check_in={
        "reason": reason, "missed_in_a_row": 2, "missed_runs": [], "allowed_goal_shift_days": list(allowed)})


def _check_in_reply(*changes, goal_shift_days=0, restart_workouts=()):
    return dict(sample_adjustment(*changes, no_change=not changes), goal_shift_days=goal_shift_days,
                restart_workouts=list(restart_workouts))


# Her planned runs from Mon 30 Nov: 30 min on Mon, Wed, Fri and Sun of plan weeks 2 and 3 (120 min a week).
PLANNED_FROM_RESTART = {f"2026-{day}": 30 for day in ("11-30", "12-02", "12-04", "12-06",
                                                      "12-07", "12-09", "12-11", "12-13")}


def _restart_night(reason="busy", upcoming=(), skipped=(), before=(), longest=30, strength_days=(), week_total=120,
                   moving=PLANNED_FROM_RESTART, longest_running=None, week_running=None, moving_running=None):
    """A check-in in plan week 1 (the plan starts Mon 23 Nov) that may add restart weeks from Mon 30 Nov, for a
    4-run plan whose longest run this week is `longest` minutes of `week_total`, with her saved `strength_days` and
    her planned runs from Mon 30 Nov on (`moving`, date to minutes, which a shift moves). Running minutes
    (`longest_running`, `week_running`, each moving run's `moving_running`) are all of the minutes unless given."""
    situation = _check_in_night(reason, upcoming, allowed=(0, 7, 14))
    situation["plan_start_date"] = "2026-11-23"
    situation["strength_days"] = list(strength_days)
    situation["check_in"].update(
        restart_from="2026-11-30",
        restart_rules={"run_days": 4, "longest_run_min": longest, "week_total_min": week_total,
                       "longest_run_run_min": longest if longest_running is None else longest_running,
                       "week_total_run_min": week_total if week_running is None else week_running},
        skipped_dates_in_restart=list(skipped),
        runs_before_restart=[{"workout_id": f"w-{day}", "date": day, "session_type": "easy_run"} for day in before],
        runs_from_restart=[{"date": day, "session_type": "easy_run", "duration_min": minutes,
                            "run_min": minutes if moving_running is None else moving_running}
                           for day, minutes in moving.items()])
    return situation


def _with_long_run_before(situation):
    """`_restart_night` with every run just before the restart a long one."""
    for run in situation["check_in"]["runs_before_restart"]:
        run["session_type"] = "long_easy_run"
    return situation


def _restart_runs(*days, session_type="easy_run"):
    """Restart runs on the given days of Dec (30 = Mon 30 Nov), each 25 min in all, in plan week 2 to Sun 6 Dec."""
    return [dict(easy_run_workout(date(2026, 11 if day == 30 else 12, day), 2 if day in (30, *range(1, 7)) else 3,
                                  15), session_type=session_type)
            for day in days]


SHORTER_EASY_RUN = dict(EASY_RUN, date="2026-11-26")  # 20 min, replacing 30
CHECK_IN_CASES = {
    # (reply, situation, the problem it must report, or None when it passes)
    "injury_remove_passes": (_check_in_reply(change("remove", "w-2", "2026-11-26", "2026-11-26")),
                             _check_in_night(), None),
    "injury_shorter_easy_run_passes": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26", workout=SHORTER_EASY_RUN)),
        _check_in_night(), None),
    "injury_add": (_check_in_reply(change("add", date="2026-11-27", workout=EASY_RUN)), _check_in_night(),
                   "after an injury, add no runs"),
    "injury_more_minutes": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26",
                               workout=dict(SHORTER_EASY_RUN, duration_min=35))),
        _check_in_night(), "keep minutes the same or lower"),
    "injury_easy_into_benchmark": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26",
                               workout=dict(SHORTER_EASY_RUN, session_type="benchmark"))),
        _check_in_night(), "no benchmark sessions"),
    "injury_leaves_a_hard_session": (
        _check_in_reply(change("remove", "w-2", "2026-11-26", "2026-11-26")),
        _check_in_night(upcoming=[_upcoming("w-3", "2026-11-28", 1, "intervals")]),
        "turn this intervals session into an easy run or rest"),
    "busy_may_keep_a_hard_session": (
        _check_in_reply(change("remove", "w-2", "2026-11-26", "2026-11-26")),
        _check_in_night("busy", upcoming=[_upcoming("w-3", "2026-11-28", 1, "intervals")]), None),
    "shift_not_allowed": (_check_in_reply(goal_shift_days=7), _check_in_night(),
                          "goal_shift_days 7 must be one of 0"),
    "shift_not_a_whole_week": (_check_in_reply(goal_shift_days=10), _check_in_night(allowed=(0, 7, 14)),
                               "10 is not one of"),
    "restart_workouts_without_a_shift": (_check_in_reply(restart_workouts=[SHORTER_EASY_RUN]), _check_in_night(),
                                         "restart_workouts must be empty"),
    # A restart week may hold fewer runs than her run days, but at least one and never more.
    "two_run_restart_week_passes": (_check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
                                    _restart_night(), None),
    "restart_week_without_a_run": (_check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3)),
                                   _restart_night(), "restart week 2: no runs"),
    "restart_week_over_her_run_days": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 1, 3, 4, 6)),
        _restart_night(), "restart week 1: 5 run days; the plan has 4"),
    "restart_run_on_a_skipped_date": (_check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
                                      _restart_night(skipped=["2026-12-03"]), "was skipped"),
    # [V1] Four 45-min runs make 180 min after this week's 120: each run is within the longest, the week isn't.
    "restart_week_over_this_weeks_total": (
        _check_in_reply(goal_shift_days=7, restart_workouts=[easy_run_workout(date(2026, 11, 30), 2, 35),
                                                             easy_run_workout(date(2026, 12, 2), 2, 35),
                                                             easy_run_workout(date(2026, 12, 4), 2, 35),
                                                             easy_run_workout(date(2026, 12, 6), 2, 35)]),
        _restart_night(longest=45), "restart week 1: 180 min after 120 this week; over the 10% rule"),
    # Three 40-min runs: 120 min, within this week's total and the 120 planned for restart week 1. None falls in
    # the coming 7 days (to Tue 1 Dec), which keep Thursday's 30 and lose Monday's 30 to the shift.
    "restart_week_within_this_weeks_total_passes": (
        _check_in_reply(goal_shift_days=7, restart_workouts=[easy_run_workout(date(2026, 12, 2), 2, 30),
                                                             easy_run_workout(date(2026, 12, 4), 2, 30),
                                                             easy_run_workout(date(2026, 12, 6), 2, 30)]),
        _restart_night(longest=45), None),
    # A shift moves Tue 1 Dec's run to Tue 8 Dec, but not her strength days: next to Wednesday's leg day it's refused,
    # and onto Wednesday's upper-body day (from Wed 2 Dec) too. A 14-day shift lands it clear of the leg day.
    "a_shift_moves_a_run_next_to_a_leg_day": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night(strength_days=[_strength_day("2026-12-09", "Legs and glutes")], moving={"2026-12-01": 30}),
        "2026-12-09: leg strength next to a run day (2026-12-08)"),
    "a_shift_moves_an_easy_run_to_the_day_after_a_light_leg_day": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night(strength_days=[dict(_strength_day("2026-12-09", "Legs and glutes"), light=True)],
                       moving={"2026-11-30": 30, "2026-12-03": 30, "2026-12-06": 30}), None),
    # Sunday's long run before Monday's light leg day is fine until a restart run lands on Tuesday.
    "a_restart_run_after_a_leg_day_with_a_long_run_before_it": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(1, 3)),
        _with_long_run_before(_restart_night(
            strength_days=[dict(_strength_day("2026-11-30", "Legs and glutes"), light=True)], before=["2026-11-29"])),
        "2026-11-30: leg strength next to a run day (2026-11-29): long_easy_run"),
    "a_shift_moves_a_run_onto_a_strength_day": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night(strength_days=[_strength_day("2026-12-09", "Upper body and core")], moving={"2026-12-02": 30}),
        "2026-12-09: more than one workout on one date"),
    "a_longer_shift_clear_of_the_leg_day_passes": (
        _check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3, 7, 11)),
        _restart_night(strength_days=[_strength_day("2026-12-09", "Legs and glutes")],
                       moving={**PLANNED_FROM_RESTART, "2026-12-01": 30}), None),
    # Busy: Thursday's 30-min run made 34 is within the old 10% of the coming week, but a change adds no time.
    "check_in_run_made_longer": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26",
                               workout=dict(SHORTER_EASY_RUN, duration_min=34))),
        _check_in_night("busy"), "plan week 1: 34 min after 30 planned; a change never adds running time"),
    # A check-in never adds running time to a plan week: each one it touches (the rest of this one, each restart
    # week) holds no more after the shift than it had planned, restart runs in and moved runs out.
    # Tuesday's busy check-in: a 7-day shift moves next week's Mon 20, Tue 20, Thu 40 and Sat 40 away, and 30-min
    # restart runs on Mon, Tue, Thu and Sat put 120 in restart week 1: heavier in its first days than they had
    # planned, but within the week's 120 planned, so it passes.
    "restart_week_heavier_early_but_within_its_planned_total_passes": (
        _check_in_reply(goal_shift_days=7, restart_workouts=[easy_run_workout(date(2026, 11, 30), 2, 20),
                                                             easy_run_workout(date(2026, 12, 1), 2, 20),
                                                             easy_run_workout(date(2026, 12, 3), 2, 20),
                                                             easy_run_workout(date(2026, 12, 5), 2, 20)]),
        _restart_night(moving={"2026-11-30": 20, "2026-12-01": 20, "2026-12-03": 40, "2026-12-05": 40}), None),
    # The rest of this plan week counts on its own: Thursday's 30 made 40 isn't hidden by a restart week lighter
    # in its first days.
    "shift_with_a_longer_run_this_plan_week": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26",
                               workout=dict(SHORTER_EASY_RUN, duration_min=40)),
                        goal_shift_days=7, restart_workouts=_restart_runs(2, 4, 6)),
        _restart_night(),
        "this plan week (2026-11-25 to 2026-11-29): 40 min after 30 planned; a change never adds running time"),
    # Restart week 1 within this week's 120 +10% but over the 90 it had planned.
    "restart_week_over_its_planned_total": (
        _check_in_reply(goal_shift_days=7, restart_workouts=[easy_run_workout(date(2026, 12, 2), 2, 30),
                                                             easy_run_workout(date(2026, 12, 4), 2, 30),
                                                             easy_run_workout(date(2026, 12, 6), 2, 30)]),
        _restart_night(longest=45, moving={"2026-11-30": 30, "2026-12-02": 30, "2026-12-04": 30}),
        "restart week 1 (2026-11-30 to 2026-12-06): 120 min after 90 planned"),
    "restart_weeks_under_both_caps_pass": (  # 25-min runs: 50 a week, under 120 planned and this week's 120
        _check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3, 9, 11)), _restart_night(), None),
    # A 14-day shift: restart week 2 (Mon 7 to Sun 13 Dec) planned 60, and three 25-min runs put 75 there.
    "second_restart_week_over_its_planned_total": (
        _check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3, 8, 10, 12)),
        _restart_night(moving={**{day: 30 for day in ("2026-11-30", "2026-12-02", "2026-12-04", "2026-12-06")},
                               "2026-12-07": 30, "2026-12-10": 30}),
        "restart week 2 (2026-12-07 to 2026-12-13): 75 min after 60 planned"),
    # Without a shift a check-in follows the nightly coach's plan week rule.
    "no_shift_follows_the_plan_week_rule": (
        _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26",
                               workout=dict(SHORTER_EASY_RUN, duration_min=34))),
        _restart_night(), "plan week 1: 34 min after 30 planned; a change never adds running time"),
    "restart_run_longer_than_this_weeks_longest": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night(longest=20), "at most 20"),
    "restart_hard_session": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3, session_type="fartlek")),
        _restart_night(), "easy runs only"),
    "restart_run_outside_the_inserted_weeks": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 7)), _restart_night(),
        "must be from 2026-11-30 to 2026-12-06"),
    "three_runs_in_a_row_across_the_restart": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 1)),
        _restart_night(before=["2026-11-29"]), "three run days in a row"),
    # On Sunday's check-in, today's run from outside a Cadence entry isn't saved until 22:00: it's held too.
    "three_runs_in_a_row_across_the_restart_with_todays_unplanned_run": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 1)),
        dict(_restart_night(), unplanned_runs=[{"date": "2026-11-29", "sport_name": "Running", "minutes": 30}]),
        "three run days in a row"),
    # A goal shift doesn't move her saved strength days: a restart run never lands on one or next to a leg day,
    # in the second restart week too.
    "restart_run_on_a_saved_strength_day": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night(strength_days=[_strength_day("2026-12-03", "Upper body and core")]),
        "2026-12-03: more than one workout on one date"),
    "restart_run_next_to_a_saved_leg_day_in_the_second_restart_week": (
        _check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3, 8)),
        _restart_night(strength_days=[_strength_day("2026-12-09", "Legs and glutes")]),
        "2026-12-09: leg strength next to a run day"),
    "restart_runs_clear_of_a_saved_leg_day_pass": (
        _check_in_reply(goal_shift_days=14, restart_workouts=_restart_runs(30, 3, 8)),
        _restart_night(strength_days=[_strength_day("2026-12-05", "Legs and glutes")]), None),
    "a_shift_leaves_the_moving_runs_alone": (
        _check_in_reply(change("remove", "w-4", "2026-11-30", "2026-11-30"), goal_shift_days=7,
                        restart_workouts=_restart_runs(1, 3)),
        _restart_night(upcoming=[_upcoming("w-4", "2026-11-30", 2, "easy_run")]),
        "change only dates before 2026-11-30"),
    # [A8] After an injury a shift moves next Tuesday's intervals a week on, out of the coming week, and the coach
    # may not touch it: the restart weeks are the conservative change, so the reply passes.
    "injury_shift_moves_next_weeks_hard_session_away": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _restart_night("injury", upcoming=[_upcoming("w-5", "2026-12-01", 2, "intervals")]), None),
    # With poor recovery on Sat 28 Nov, Tuesday's intervals are within the 3 easy days, but the shift moves them a
    # week on: the check-in's own restart checks hold them, so the reply passes.
    "poor_recovery_shift_moves_the_hard_session_away": (
        _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        dict(_restart_night(upcoming=[_upcoming("w-5", "2026-12-01", 2, "intervals")]), today="2026-11-28",
             recovery={"poor": True, "signs": ["hrv_low"], "easy_days": 3}), None),
}


@pytest.mark.parametrize("reply, situation, problem", CHECK_IN_CASES.values(), ids=CHECK_IN_CASES)
def test_a_check_in_reply_keeps_the_goal_shift_allowed_and_eases_off_after_an_injury(reply, situation, problem):
    problems = check_check_in(reply, situation)

    if problem is None:
        assert problems == []
    else:
        assert any(problem in found for found in problems), problems


def _back_after_break(eased_tonight=True, late_intervals=False):
    """sample_situation() (Tue 24 Nov, an easy 30 min run on Thu 26) with intervals on Sat 28: a night before her
    first run back (Thu 26) after a long break, whose first week back tonight's plain code eased (`eased_until`, Wed
    2 Dec), or the same night without a break. `late_intervals` adds intervals on Wed 2 Dec: the first week back's
    last day, past the coming 7 days."""
    situation = sample_situation()
    situation["upcoming"] = situation["upcoming"] + [_upcoming("w-3", "2026-11-28", 1, "intervals")]
    if late_intervals:
        situation["upcoming"].append(_upcoming("w-4", "2026-12-02", 2, "intervals"))
    if eased_tonight:
        situation["eased_until"] = "2026-12-02"
    return situation


_EASED = (change("modify", "w-2", "2026-11-26", "2026-11-26", workout=SHORTER_EASY_RUN, kind="pause"),
          change("modify", "w-3", "2026-11-28", "2026-11-28", workout=dict(EASY_RUN, date="2026-11-28"), kind="pause"))
BACK_AFTER_BREAK_CASES = {
    # (reply, situation, the problem it must report, or None when it passes)
    "eased_first_run_and_hard_session_turned_easy_passes": (sample_adjustment(*_EASED), _back_after_break(), None),
    "add": (sample_adjustment(*_EASED, change("add", date="2026-11-29", workout=dict(EASY_RUN, date="2026-11-29"),
                                              kind="pause")),
            _back_after_break(), "in the eased days, add no runs"),
    "longer_first_run": (
        sample_adjustment(change("modify", "w-2", "2026-11-26", "2026-11-26", kind="pause",
                                 workout=dict(SHORTER_EASY_RUN, duration_min=35)), _EASED[1]),
        _back_after_break(), "in the eased days, keep minutes the same or lower"),
    # The saved run's length comes from its blocks (`planner_workout_insert`), not its `duration_min`.
    "first_run_blocks_longer_than_its_minutes_say": (
        sample_adjustment(change("modify", "w-2", "2026-11-26", "2026-11-26", kind="pause", workout=dict(
            SHORTER_EASY_RUN, blocks=[{"repeat": 1, "steps": [{"kind": "run", "effort": "easy", "duration_s": 2700}]}],
        )), _EASED[1]),
        _back_after_break(), "in the eased days, keep minutes the same or lower"),
    "first_run_made_the_benchmark": (
        sample_adjustment(change("modify", "w-2", "2026-11-26", "2026-11-26", kind="pause",
                                 workout=dict(SHORTER_EASY_RUN, session_type="benchmark")), _EASED[1]),
        _back_after_break(), "in the eased days, no benchmark sessions"),
    "leaves_the_intervals": (sample_adjustment(_EASED[0]), _back_after_break(),
                             "in the eased days, turn this intervals session into an easy run or rest"),
    "leaves_intervals_on_the_first_weeks_last_day": (
        sample_adjustment(*_EASED), _back_after_break(late_intervals=True),
        "2026-12-02: in the eased days, turn this intervals session into an easy run or rest"),
    "eases_intervals_on_the_first_weeks_last_day_passes": (
        sample_adjustment(*_EASED, change("modify", "w-4", "2026-12-02", "2026-12-02", kind="pause",
                                          workout=dict(EASY_RUN, date="2026-12-02"))),
        _back_after_break(late_intervals=True), None),
    "no_break_may_keep_the_intervals": (sample_adjustment(change("remove", "w-2", "2026-11-26", "2026-11-26")),
                                        _back_after_break(eased_tonight=False), None),
}


@pytest.mark.parametrize("reply, situation, problem", BACK_AFTER_BREAK_CASES.values(), ids=BACK_AFTER_BREAK_CASES)
def test_in_a_first_week_back_eased_tonight_the_coach_keeps_easy_runs_no_longer_than_planned_and_adds_none(
    reply, situation, problem
):
    problems = check_adjustment(reply, situation)

    if problem is None:
        assert problems == []
    else:
        assert any(problem in found for found in problems), problems


def _december_items(days: list[tuple[int, tuple[str, str]]]) -> list[dict]:
    """`check_reschedule` items from (day of December 2026, (session_type, title)): plan week 4 is Mon 7 - Sun 13."""
    return [{"date": f"2026-12-{day:02d}", "week": 3 if day < 7 else 4 if day < 14 else 5,
             "session_type": session_type, "title": title} for day, (session_type, title) in days]


EASY = ("easy_run", "Easy run")
INTERVALS = ("intervals", "Intervals")
RESCHEDULE_CASES = {
    # (the week's days before the move, the move {from day: to day}, rule codes reported)
    "a_new_three_in_a_row": ({7: EASY, 8: EASY, 11: EASY}, {11: 9}, ["three_in_a_row"]),
    "three_in_a_row_across_the_monday_edge": ({6: EASY, 7: EASY, 10: EASY}, {10: 8}, ["three_in_a_row"]),
    "three_in_a_row_across_the_sunday_edge": ({10: EASY, 14: EASY, 15: EASY}, {10: 13}, ["three_in_a_row"]),
    "a_three_in_a_row_the_week_already_had": ({7: EASY, 8: EASY, 9: EASY, 12: EASY}, {12: 13}, []),
    "a_run_moved_next_to_upper_body_strength": (
        {7: EASY, 9: ("strength", "Upper body strength"), 12: EASY}, {12: 10}, []),
}


@pytest.mark.parametrize("week, move, codes", RESCHEDULE_CASES.values(), ids=RESCHEDULE_CASES)
def test_a_moved_run_is_refused_only_for_a_week_rule_the_move_newly_breaks(week, move, codes):
    # [A2] Only the problems the move adds count, each with its rule code.
    before = _december_items(list(week.items()))
    after = _december_items([(move.get(day, day), session) for day, session in week.items()])

    assert [code for code, _ in check_reschedule(before, after, WeeklySplit(run_days=4, strength_days=1))] == codes


@pytest.mark.parametrize("week1_split, codes", [(None, []), ("short", ["split"])], ids=["full_split", "short_share"])
def test_a_run_added_to_a_short_week_1_is_held_to_its_share_not_the_full_split(week1_split, codes):
    # A Wednesday 2 Dec start: week 1 is Wed-Sun, its share of a 4-run split is 3 runs (`first_week_split`).
    split = WeeklySplit(run_days=4, strength_days=0)
    share = first_week_split(split, date(2026, 12, 2)) if week1_split else None
    before = [{"date": f"2026-12-{day:02d}", "week": 1, "session_type": "easy_run", "title": "Easy run"}
              for day in (2, 5, 6)]
    after = before + [{"date": "2026-12-03", "week": 1, "session_type": "easy_run", "title": "Easy run"}]

    assert [code for code, _ in check_reschedule(before, after, split, share)] == codes


LEGS = ("strength", "Legs and glutes")
UPPER = ("strength", "Upper body and core")
FARTLEK = ("fartlek", "Fartlek")
# (rule code, the days before, the days after): each "before" already breaks the rule, each "after" breaks it again.
REPEATED_BREAK_RESCHEDULES = {
    "a_run_on_the_other_side_of_a_flanked_leg_day": (
        "strength_next_to_run", [(8, EASY), (9, LEGS), (12, EASY)], [(8, EASY), (9, LEGS), (10, EASY)]),
    "a_third_workout_on_a_date_holding_two": (
        "one_per_date", [(7, EASY), (7, UPPER), (10, EASY)], [(7, EASY), (7, UPPER), (7, EASY)]),
    "a_third_hard_session_in_a_week_holding_two": (
        "hard_sessions", [(7, INTERVALS), (9, FARTLEK), (12, EASY)], [(7, INTERVALS), (9, FARTLEK), (12, INTERVALS)]),
    "a_second_three_in_a_row": (
        "three_in_a_row", [(7, EASY), (8, EASY), (9, EASY), (12, EASY)], [(7, EASY), (8, EASY), (9, EASY), (10, EASY)]),
}


@pytest.mark.parametrize("code, before, after", REPEATED_BREAK_RESCHEDULES.values(), ids=REPEATED_BREAK_RESCHEDULES)
def test_a_move_that_breaks_a_rule_again_is_refused_even_when_the_week_already_broke_it(code, before, after):
    # After a resume runs shift and strength days don't, so a week often starts with a break: a second one of the
    # same kind must still count as new.
    broken = check_reschedule(_december_items(before), _december_items(after), WeeklySplit(run_days=4, strength_days=1))

    assert code in [found for found, _ in broken], broken


def _with_light(items: list[dict], light_by_day: dict[int, bool | None]) -> list[dict]:
    """`items` with each listed day's strength item marked `light` (None: the item carries no `light` at all)."""
    for item in items:
        day = int(item["date"][-2:])
        if day in light_by_day and light_by_day[day] is not None:
            item["light"] = light_by_day[day]
    return items


def _run_moved_beside_wednesdays_leg_day(kind, light):
    """Week 4 (Mon 7 - Sun 13): Tue 8 easy, Wed 9 leg day (`light`), Fri 11 upper & core, Sat 12 and Sun 13 easy;
    Monday's run of `kind` moves to Thu 10, beside the leg day. (before, after, light by day)"""
    week = [(8, EASY), (9, LEGS), (11, UPPER), (12, EASY), (13, EASY)]
    return [(7, (kind, "Run")), *week], [(10, (kind, "Run")), *week], {9: light}


# Tue 8's light leg day already has easy runs beside it (Mon 7, Wed 9); Sunday's easy run moved to Sat 12 puts one
# beside Fri 11's light leg day too.
_SECOND_LEG_DAY_BESIDE_A_RUN = ([(7, EASY), (8, LEGS), (9, EASY), (11, LEGS), (13, EASY)],
                                [(7, EASY), (8, LEGS), (9, EASY), (11, LEGS), (12, EASY)], {8: True, 11: True})

LONG = ("long_easy_run", "Long run")
# The day after a light leg day takes an easy run only (strides and walk-runs are easy); the day before takes a hard or
# long run too when no run follows. Any run beside a full-size leg day (or one not marked light), a second leg day with
# a run the day after in one plan week, and leg days two days in a row are refused.
LEG_DAY_NEIGHBOUR_MOVES = {
    "easy_run_beside_a_light_leg_day": (_run_moved_beside_wednesdays_leg_day("easy_run", True), []),
    "walk_run_beside_a_light_leg_day": (_run_moved_beside_wednesdays_leg_day("walk_run", True), []),
    **{f"{kind}_beside_a_light_leg_day": (_run_moved_beside_wednesdays_leg_day(kind, True), ["strength_next_to_run"])
       for kind in ("long_easy_run", "intervals", "fartlek", "benchmark", "tempo")},
    "strides_beside_a_light_leg_day": (_run_moved_beside_wednesdays_leg_day("strides", True), []),
    "long_run_before_a_light_leg_day_with_rest_after": (
        ([(7, LONG), (9, LEGS), (12, EASY)], [(8, LONG), (9, LEGS), (12, EASY)], {9: True}), []),
    "long_run_before_a_light_leg_day_with_a_run_after": (
        ([(7, LONG), (9, LEGS), (10, EASY)], [(8, LONG), (9, LEGS), (10, EASY)], {9: True}), ["strength_next_to_run"]),
    "unknown_run_before_a_light_leg_day_with_rest_after": (
        ([(7, ("tempo", "Run")), (9, LEGS)], [(8, ("tempo", "Run")), (9, LEGS)], {9: True}), ["strength_next_to_run"]),
    "leg_days_two_days_in_a_row": (
        ([(7, EASY), (9, LEGS), (11, LEGS)], [(7, EASY), (10, ("strength", "Full body strength")), (11, LEGS)],
         {9: True, 10: True, 11: True}), ["strength_next_to_run"]),
    "easy_run_beside_a_full_size_leg_day": (
        _run_moved_beside_wednesdays_leg_day("easy_run", False), ["strength_next_to_run"]),
    "easy_run_beside_a_leg_day_not_marked_light": (
        _run_moved_beside_wednesdays_leg_day("easy_run", None), ["strength_next_to_run"]),
    "a_second_light_leg_day_with_a_run_after_it_in_one_week": (_SECOND_LEG_DAY_BESIDE_A_RUN, ["strength_next_to_run"]),
}


@pytest.mark.parametrize("week, codes", LEG_DAY_NEIGHBOUR_MOVES.values(), ids=LEG_DAY_NEIGHBOUR_MOVES)
def test_a_run_moved_beside_a_leg_day_is_allowed_only_when_easy_and_the_leg_day_light(week, codes):
    before, after, light_by_day = week

    broken = check_reschedule(_with_light(_december_items(before), light_by_day),
                              _with_light(_december_items(after), light_by_day), WeeklySplit(run_days=4, strength_days=2))

    assert [code for code, _ in broken] == codes, broken


# WEEK_EDGE (Sat 28 Nov: intervals Sun 29, easy Mon 30, intervals Tue 1 Dec) with more of the coming week, each
# already breaking one rule, and a reply breaking it again.
REPEATED_BREAK_ADJUSTMENTS = {
    # Thursday's leg day already has Friday's run beside it; Monday's run moved to Wednesday puts one on its other side.
    "a_run_on_the_other_side_of_a_flanked_leg_day": (
        [_upcoming("w-f", "2026-12-04", 2, "easy_run")], [_strength_day("2026-12-03", "Legs and glutes")],
        change("move", "w-e", "2026-11-30", "2026-12-02"), "leg strength next to a run day (2026-12-02)"),
    # A run a resume shifted onto Thursday's strength day; Monday's run moved there makes three.
    "a_third_workout_on_a_date_holding_two": (
        [_upcoming("w-t", "2026-12-03", 2, "easy_run")], [_strength_day("2026-12-03", "Upper body and core")],
        change("move", "w-e", "2026-11-30", "2026-12-03"), "at least 3"),
    "a_third_hard_session_in_a_week_holding_two": (
        [_upcoming("w-c", "2026-12-03", 2, "fartlek")], [],
        change("move", "w-a", "2026-11-29", "2026-12-05"), "interval/fartlek session (at least 3)"),
    # Sun 29 to Tue 1 is already three in a row; Saturday's run moved to Wednesday makes Mon 30 to Wed 2 another.
    "a_second_three_in_a_row": (
        [_upcoming("w-t", "2026-12-03", 2, "easy_run"), _upcoming("w-s", "2026-12-05", 2, "easy_run")], [],
        change("move", "w-s", "2026-12-05", "2026-12-02"), "2026-11-30: three run days in a row"),
}


@pytest.mark.parametrize("check", ["nightly", "check_in"])
@pytest.mark.parametrize("upcoming, strength_days, one_change, problem", REPEATED_BREAK_ADJUSTMENTS.values(),
                         ids=REPEATED_BREAK_ADJUSTMENTS)
def test_an_adjustment_that_breaks_a_rule_again_is_refused_even_when_the_week_already_broke_it(
        upcoming, strength_days, one_change, problem, check):
    situation = dict(WEEK_EDGE, upcoming=WEEK_EDGE["upcoming"] + upcoming, strength_days=strength_days,
                     weekly_split={"run_days": 5, "strength_days": 1})
    reply = sample_adjustment(one_change)
    if check == "check_in":
        situation["check_in"] = {"reason": "busy", "missed_in_a_row": 2, "missed_runs": [],
                                 "allowed_goal_shift_days": [0]}
        reply = dict(reply, goal_shift_days=0, restart_workouts=[])

    problems = (check_check_in if check == "check_in" else check_adjustment)(reply, situation)

    assert any(problem in found for found in problems), problems


def _poor_recovery_night(poor=True):
    """sample_situation() (Tue 24 Nov) with intervals tomorrow (Wed 25), an easy 30 min run on Thu 26 and
    intervals on Mon 30 (6 days ahead, past the 3 days to keep easy), on a night with poor recovery or not."""
    situation = sample_situation()
    situation["upcoming"] = [_upcoming("w-3", "2026-11-25", 1, "intervals"), *situation["upcoming"],
                             _upcoming("w-5", "2026-11-30", 2, "intervals")]
    situation["recovery"].update(poor=poor, signs=["hrv_low"] if poor else [])
    return situation


def _hard_on(day):
    """A poor-recovery Tue 24 Nov with only intervals on `day` and the easy run on Thu 26."""
    return dict(_poor_recovery_night(), upcoming=[*sample_situation()["upcoming"], _upcoming("w-4", day, 1, "intervals")])


_EASED_FOR_FATIGUE = change("modify", "w-3", "2026-11-25", "2026-11-25", kind="fatigue",
                            workout=dict(EASY_RUN, date="2026-11-25"))
POOR_RECOVERY_CASES = {
    # (reply, situation, refused)
    "intervals_tomorrow_turned_easy_passes": (sample_adjustment(_EASED_FOR_FATIGUE), _poor_recovery_night(), False),
    "intervals_tomorrow_rested_passes": (sample_adjustment(change("remove", "w-3", "2026-11-25", "2026-11-25",
                                                                  kind="fatigue")), _poor_recovery_night(), False),
    "intervals_tomorrow_left_in_place": (sample_adjustment(no_change=True), _poor_recovery_night(), True),
    "intervals_tomorrow_made_fartlek": (
        sample_adjustment(change("modify", "w-3", "2026-11-25", "2026-11-25", kind="fatigue",
                                 workout=dict(EASY_RUN, date="2026-11-25", session_type="fartlek"))),
        _poor_recovery_night(), True),
    "easy_run_made_longer": (
        sample_adjustment(_EASED_FOR_FATIGUE, change("modify", "w-2", "2026-11-26", "2026-11-26", kind="fatigue",
                                                     workout=easy_run_workout(date(2026, 11, 26), 1, 35))),
        _poor_recovery_night(), True),
    "run_added_6_days_ahead": (
        sample_adjustment(_EASED_FOR_FATIGUE, change("add", date="2026-11-29", kind="fatigue",
                                                     workout=dict(EASY_RUN, date="2026-11-29"))),
        _poor_recovery_night(), True),
    "fine_recovery_may_keep_the_intervals": (sample_adjustment(no_change=True), _poor_recovery_night(poor=False),
                                             False),
    # [A3] The 3 days end on Fri 27: intervals left there are refused, on Sat 28 they may stay.
    "intervals_left_on_the_3rd_day": (sample_adjustment(no_change=True), _hard_on("2026-11-27"), True),
    "intervals_left_on_the_4th_day_pass": (sample_adjustment(no_change=True), _hard_on("2026-11-28"), False),
    # [A4] A hard session moved into the 3 days is refused, even with tomorrow's eased.
    "intervals_moved_into_the_3_days": (
        sample_adjustment(_EASED_FOR_FATIGUE, change("move", "w-5", "2026-11-30", "2026-11-27", kind="fatigue")),
        _poor_recovery_night(), True),
}


@pytest.mark.parametrize("reply, situation, refused", POOR_RECOVERY_CASES.values(), ids=POOR_RECOVERY_CASES)
def test_with_poor_recovery_the_next_3_days_must_be_eased_and_no_run_added_or_made_longer(reply, situation, refused):
    # Intervals 6 days ahead may stay: only the next 3 days must be easy or rest. Never harder, anywhere.
    problems = check_adjustment(reply, situation)

    if refused:
        assert any("poor recovery" in problem for problem in problems), problems
    else:
        assert problems == []


_EASED_FOR_PERIOD = dict(_EASED_FOR_FATIGUE, kind="period")
CYCLE_CASES = {
    # (reply, cycle, refused)
    "intervals_tomorrow_turned_easy_passes": (sample_adjustment(_EASED_FOR_PERIOD), LUTEAL_CYCLE, False),
    "intervals_tomorrow_left_in_place": (sample_adjustment(no_change=True), LUTEAL_CYCLE, True),
    "easy_run_made_longer": (
        sample_adjustment(_EASED_FOR_PERIOD, change("modify", "w-2", "2026-11-26", "2026-11-26", kind="period",
                                                    workout=easy_run_workout(date(2026, 11, 26), 1, 35))),
        LUTEAL_CYCLE, True),
    "outside_the_eased_days_the_intervals_may_stay": (
        sample_adjustment(no_change=True), {"phase": "luteal", "period_expected_in_days": 8}, False),
}


@pytest.mark.parametrize("reply, cycle, refused", CYCLE_CASES.values(), ids=CYCLE_CASES)
def test_around_her_period_the_next_3_days_must_be_eased_and_no_run_made_longer_but_a_check_in_isnt_held_to_it(
    reply, cycle, refused
):
    situation = dict(_poor_recovery_night(poor=False), cycle=cycle)

    problems = check_adjustment(reply, situation)

    if refused:
        assert any("in the eased days" in problem for problem in problems), problems
    else:
        assert problems == []
    # A check-in keeps its own checks: the same cycle never holds its week easy.
    check_in = dict(_check_in_night("busy", upcoming=[_upcoming("w-3", "2026-11-25", 1, "intervals")]), cycle=cycle)
    assert not any("eased days" in problem for problem in check_check_in(_check_in_reply(), check_in))


@pytest.mark.parametrize("recovery_easy_days, cycle_checked", [(3, False), (1, True)], ids=["as_many", "fewer"])
def test_poor_recovery_stands_in_for_the_period_check_only_when_it_holds_as_many_easy_days(
    recovery_easy_days, cycle_checked
):
    situation = dict(_poor_recovery_night(), cycle=LUTEAL_CYCLE)
    situation["recovery"]["easy_days"] = recovery_easy_days

    problems = check_adjustment(sample_adjustment(no_change=True), situation)

    assert any("in the eased days" in problem for problem in problems) == cycle_checked, problems


@pytest.mark.parametrize("session_type, refused", [("easy_run", False), ("intervals", True)],
                         ids=["kept_easy_passes", "made_intervals_again_is_refused"])
def test_the_sunday_coach_never_makes_a_run_eased_tonight_hard_again(session_type, refused):
    # Tonight's plain code eased tomorrow's intervals to an easy run (`eased_until`, with no recovery or cycle reason
    # left in the situation): the Sunday coach may change it, never back into a hard session.
    situation = _poor_recovery_night(poor=False)
    situation["upcoming"][0] = _upcoming("w-3", "2026-11-25", 1, "easy_run")
    situation["eased_until"] = "2026-11-27"
    reply = sample_adjustment(change("modify", "w-3", "2026-11-25", "2026-11-25", kind="skip",
                                     workout=dict(EASY_RUN, date="2026-11-25", session_type=session_type)))

    problems = check_adjustment(reply, situation)

    assert any("in the eased days" in problem for problem in problems) is refused, problems


def _walk_run(situation, workout_id="w-2"):
    """`situation` with its coming `workout_id` a 30-min walk-run: 6 of its minutes running."""
    return dict(situation, upcoming=[dict(item, run_min=6) if item["workout_id"] == workout_id else item
                                     for item in situation["upcoming"]])


_EASY_30 = easy_run_workout(date(2026, 11, 26), 1, 20)  # Thursday's walk-run made an easy run: 30 min, 20 running
_WALK_RUN_30 = walk_run_workout(date(2026, 11, 26), 1, 30, 6)  # the same 30 min, 6 running


def _thursday(workout, kind="missed"):
    return change("modify", "w-2", "2026-11-26", "2026-11-26", workout=workout, kind=kind)


def _restart_weeks(*runs):
    """A 7-day shift's reply with `runs` as (day of Nov/Dec 2026, workout maker): 30 = Mon 30 Nov, plan week 2."""
    return _check_in_reply(goal_shift_days=7, restart_workouts=[
        make(date(2026, 11 if day == 30 else 12, day), 2) for day, make in runs])


def _easy(run_min):
    return lambda day, week: easy_run_workout(day, week, run_min)


def _walk_run_of(run_min, total_min=30):
    return lambda day, week: walk_run_workout(day, week, total_min, run_min)


_MON_WED_FRI_SUN = (30, 2, 4, 6)
# Running minutes = minutes of run steps only (walks excluded): planned runs' from their saved steps (`run_min`), the
# coach's from its blocks. A 30-min walk-run turned into a 30-min easy run keeps its total but more than triples its
# running, so every coach-change rule that limits time refuses it; one keeping the running minutes passes.
RUNNING_MINUTES_CASES = {
    # (check, reply, situation, the problem it must report, or None when it passes)
    "poor_recovery_walk_run_made_easy_run": (
        check_adjustment, sample_adjustment(_EASED_FOR_FATIGUE, _thursday(_EASY_30, "fatigue")),
        _walk_run(_poor_recovery_night()), "with poor recovery, keep running minutes the same or lower (20 after 6"),
    "poor_recovery_walk_run_kept_passes": (
        check_adjustment, sample_adjustment(_EASED_FOR_FATIGUE, _thursday(_WALK_RUN_30, "fatigue")),
        _walk_run(_poor_recovery_night()), None),
    "period_walk_run_made_easy_run": (
        check_adjustment, sample_adjustment(_EASED_FOR_PERIOD, _thursday(_EASY_30, "period")),
        dict(_walk_run(_poor_recovery_night(poor=False)), cycle=LUTEAL_CYCLE),
        "in the eased days, keep running minutes the same or lower (20 after 6"),
    "period_walk_run_kept_passes": (
        check_adjustment, sample_adjustment(_EASED_FOR_PERIOD, _thursday(_WALK_RUN_30, "period")),
        dict(_walk_run(_poor_recovery_night(poor=False)), cycle=LUTEAL_CYCLE), None),
    "back_from_break_first_run_made_easy_run": (
        check_adjustment, sample_adjustment(_thursday(_EASY_30, "pause"), _EASED[1]), _walk_run(_back_after_break()),
        "in the eased days, keep running minutes the same or lower (20 after 6"),
    "back_from_break_first_run_kept_walk_run_passes": (
        check_adjustment, sample_adjustment(_thursday(_WALK_RUN_30, "pause"), _EASED[1]),
        _walk_run(_back_after_break()), None),
    "injury_check_in_walk_run_made_easy_run": (
        check_check_in, _check_in_reply(_thursday(_EASY_30)), _walk_run(_check_in_night()),
        "after an injury, keep running minutes the same or lower (20 after 6"),
    "injury_check_in_walk_run_kept_passes": (
        check_check_in, _check_in_reply(_thursday(_WALK_RUN_30)), _walk_run(_check_in_night()), None),
    # Any night: the plan week's running minutes, as its total minutes, never go over what it planned.
    "plan_week_walk_run_made_easy_run": (
        check_adjustment, sample_adjustment(_thursday(_EASY_30)), _walk_run(sample_situation()),
        "plan week 1: 20 running min after 6 planned; a change never adds running time"),
    # This week's longest run is a 30-min walk-run (6 running): so is each restart run's cap.
    "restart_run_over_the_longest_runs_running_minutes": (
        check_check_in, _restart_weeks((30, _easy(20)), (3, _easy(20))),
        _restart_night(longest_running=6, week_running=24, moving_running=6),
        "restart workout 2026-11-30: 20 running min; at most 6"),
    "restart_runs_walk_run_like_the_longest_pass": (
        check_check_in, _restart_weeks((30, _walk_run_of(6)), (3, _walk_run_of(6))),
        _restart_night(longest_running=6, week_running=24, moving_running=6), None),
    # This week ran 20 of its 120 minutes: four 30-min walk-runs of 10 running put 40 in a restart week.
    "restart_week_over_this_weeks_running_minutes": (
        check_check_in, _restart_weeks(*((day, _walk_run_of(10)) for day in _MON_WED_FRI_SUN)),
        _restart_night(longest_running=10, week_running=20, moving_running=10),
        "restart week 1: 40 running min after 20 this week; over the 10% rule"),
    # Restart week 1 had planned four 30-min walk-runs (24 running): four 30-min easy runs put 80 there.
    "restart_week_over_its_planned_running_minutes": (
        check_check_in, _restart_weeks(*((day, _easy(20)) for day in _MON_WED_FRI_SUN)),
        _restart_night(moving_running=6),
        "restart week 1 (2026-11-30 to 2026-12-06): 80 running min after 24 planned"),
}


def _run_of(total_s, run_s, session_type="walk_run"):
    """A restart run maker: 5-min walks either side, `run_s` running and the rest of `total_s` walking."""
    walk = {"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]}
    middle = [{"kind": "run", "effort": "easy", "duration_s": run_s},
              {"kind": "walk", "effort": "easy", "duration_s": total_s - 600 - run_s}]
    blocks = [walk, {"repeat": 1, "steps": [step for step in middle if step["duration_s"]]}, walk]
    return lambda day, week: dict(easy_run_workout(day, week, 10), session_type=session_type, blocks=blocks,
                                  duration_min=round(total_s / 60))


def _restart_caps_from(total_s, run_s):
    """A check-in whose longest run this week (and each of its 4 planned runs, from restart week 1 on) is
    `total_s` with `run_s` running: every minute rounded as `planned_workouts.whole_minutes` rounds it, per run."""
    return _restart_night(longest=round(total_s / 60), longest_running=round(run_s / 60),
                          week_total=4 * round(total_s / 60), week_running=4 * round(run_s / 60),
                          moving={day: round(total_s / 60) for day in PLANNED_FROM_RESTART},
                          moving_running=round(run_s / 60))


# Each restart run's cap is this week's longest run in whole minutes (round(10.5) = 10, round(32.5) = 32): a
# restart run copying that run is held to it in the same whole minutes, never in raw seconds, so it always passes.
RESTART_CAP_PRECISION_CASES = {
    "a_minute_more_running_is_refused": ((1650, 630), (1650, 690), "running min; at most 10"),
    "a_minute_more_in_all_is_refused": ((1950, 1350), (1980, 1350), "33 min; at most 32"),
}


@pytest.mark.parametrize("longest, restart, problem", RESTART_CAP_PRECISION_CASES.values(),
                         ids=RESTART_CAP_PRECISION_CASES)
def test_a_restart_run_copying_this_weeks_longest_passes_its_whole_minute_caps(longest, restart, problem):
    problems = check_check_in(_restart_weeks((30, _run_of(*restart)), (3, _run_of(*restart))),
                              _restart_caps_from(*longest))

    if problem is None:
        assert problems == []
    else:
        assert any(problem in found for found in problems), problems


# [A5] A restart week's totals count each run in whole minutes, then add them, as this week's baseline does: four
# runs of 30.4 min (10.4 running) are 120 (40 running), not 122 (42), so they fit a week of 109 (33 running).
RESTART_WEEK_TOTAL_CASES = {
    "running_minutes": ((1800, 624), dict(week_total=120, week_running=33)),
    "total_minutes": ((1824, 624), dict(week_total=109, week_running=40)),
}


@pytest.mark.parametrize("restart, baseline", RESTART_WEEK_TOTAL_CASES.values(), ids=RESTART_WEEK_TOTAL_CASES)
def test_a_restart_weeks_totals_count_whole_minutes_per_run_like_the_baseline(restart, baseline):
    reply = _restart_weeks(*((day, _run_of(*restart)) for day in _MON_WED_FRI_SUN))

    assert check_check_in(reply, _restart_night(longest=30, longest_running=10, moving_running=10, **baseline)) == []


@pytest.mark.parametrize("check, reply, situation, problem", RUNNING_MINUTES_CASES.values(),
                         ids=RUNNING_MINUTES_CASES)
def test_a_coach_change_never_adds_running_minutes_even_at_the_same_total(check, reply, situation, problem):
    problems = check(reply, situation)

    if problem is None:
        assert problems == []
    else:
        assert any(problem in found for found in problems), problems


CYCLE_TITLES = {
    # [A4] (new title, the night's cycle summary or None for none): every adjustment, in the eased days or not.
    "period": ("Period easy run 30 min", LUTEAL_CYCLE),
    "luteal": ("Luteal easy run", LUTEAL_CYCLE),
    "cycle": ("Easy cycle run", LUTEAL_CYCLE),
    "menstrual": ("Menstrual phase easy", LUTEAL_CYCLE),
    "pms_whole_word": ("PMS-friendly jog", LUTEAL_CYCLE),
    "ovulation_outside_the_eased_days": ("Ovulation easy run", {"phase": "follicular", "period_expected_in_days": 14}),
    "follicular_with_no_cycle_summary": ("Follicular easy run", None),
}


@pytest.mark.parametrize("title, cycle", CYCLE_TITLES.values(), ids=CYCLE_TITLES)
def test_an_eased_run_whose_title_names_her_cycle_is_refused_without_echoing_the_title(title, cycle):
    # [A4] The title goes into the daily reminder push and the watch sync's log lines, so it never names her cycle.
    reply = sample_adjustment(dict(_EASED_FOR_PERIOD, workout=dict(_EASED_FOR_PERIOD["workout"], title=title)))
    situation = dict(_poor_recovery_night(poor=False), **({"cycle": cycle} if cycle else {}))

    problems = check_adjustment(reply, situation)

    assert problems, "a title naming her cycle was accepted"
    assert not any(title.lower() in problem.lower() for problem in problems), problems


@pytest.mark.parametrize("title", ["Easy cycling 30 min", "Periodised easy run", "Recycle easy jog"])
def test_a_title_that_only_contains_cycle_or_period_inside_another_word_passes(title):
    # A false match would fail the night, so cycle and period count only as whole words.
    reply = sample_adjustment(dict(_EASED_FOR_PERIOD, workout=dict(_EASED_FOR_PERIOD["workout"], title=title)))

    assert check_adjustment(reply, dict(_poor_recovery_night(poor=False), cycle=LUTEAL_CYCLE)) == []

def test_a_check_in_reply_whose_title_names_her_cycle_is_refused():
    # [A5] A check-in's changes go to the push and the watch too: the same title rule holds there.
    eased = easy_run_workout(date(2026, 11, 26), 1, 25)
    reply = _check_in_reply(change("modify", "w-2", "2026-11-26", "2026-11-26", kind="missed",
                                   workout=dict(eased, title="Luteal recovery jog")))

    problems = check_check_in(reply, _check_in_night("busy"))

    assert any("title must not mention her cycle" in problem for problem in problems), problems


@pytest.mark.parametrize("check, situation", [(check_adjustment, sample_situation()),
                                              (check_check_in, _check_in_night("busy"))], ids=["nightly", "check-in"])
def test_an_added_or_changed_run_with_no_watch_steps_is_refused(check, situation):
    # `blocks: []` passes the shape but makes no COROS steps: saved, never on the watch, then saved missed.
    stepless = dict(SHORTER_EASY_RUN, blocks=[])
    reply = sample_adjustment(change("modify", "w-2", "2026-11-26", "2026-11-26", workout=stepless))
    if check is check_check_in:
        reply = _check_in_reply(*reply["changes"])

    assert any("a run needs blocks" in problem for problem in check(reply, situation))


def _strength_reply(change_reply):
    reply = sample_strength_reply()
    change_reply(reply)
    return reply


def _set_value(index, key, value):
    return lambda reply: reply["exercises"][index]["sets"][0].update({key: value})


def test_the_leg_days_a_new_plan_is_asked_to_add_never_break_the_rules_together():
    # Week 1's only strength day is Sunday 29 Nov, week 2's Monday 30: each has room for legs, but not both.
    sunday, monday = [dict(_strength_day(day, "Upper body and core"), week=week, light=True)
                      for day, week in (("2026-11-29", 1), ("2026-11-30", 2))]

    problems = _missing_leg_day_problems([sunday, monday], [], last_week=4)

    assert [problem.split(":")[0] for problem in problems] == ["week 1"]
    assert _missing_leg_day_problems([dict(sunday, title="Legs"), monday], [], last_week=4) == []


def _again(*indexes):
    """The reply with these exercises repeated at its end."""
    return lambda reply: reply["exercises"].extend([reply["exercises"][index] for index in indexes])


def _one_set(exercise_id, weight=0):
    return {"id": exercise_id, "title": "Extra", "sets": [{"reps": 10, "weight": weight, "mode": 1, "rest": 30}]}


def _full_body(*upper_ids):
    """Turns the leg-day sample into a full-body session with one set of each of `upper_ids`."""
    return lambda reply: (reply.update(title="Full body and core"),
                          reply["exercises"].extend(_one_set(exercise_id, 4) for exercise_id in upper_ids))


def _upper_core_with(*extra):
    """Turns the reply into the valid upper-body/core sample plus the `extra` exercises."""
    return lambda reply: (reply.clear(), reply.update(sample_upper_core_reply()), reply["exercises"].extend(extra))


# Each case breaks one rule of a GM2 strength workout; the sample reply passes on a calm leg day.
STRENGTH_CASES = {
    "valid_leg_day": (lambda reply: None, strength_request(), True),
    "id_not_on_her_shortlist": (lambda reply: reply["exercises"][1].update(id=999), strength_request(), False),
    "heavier_than_the_attachments_starting_weight": (_set_value(1, "weight", 12), strength_request(), False),
    # An exercise she has done: up to what she lifted plus one step, whatever the attachment's starting weight.
    "at_her_own_ceiling": (_set_value(1, "weight", 13), strength_request(exercise_ceilings_kg={202: 13}), True),
    "above_her_own_ceiling": (_set_value(1, "weight", 13.5), strength_request(exercise_ceilings_kg={202: 13}), False),
    "weighted_attachment_at_zero": (_set_value(1, "weight", 0), strength_request(), False),
    "bodyweight_with_a_weight": (_set_value(3, "weight", 2), strength_request(), False),
    "weight_not_a_number": (_set_value(1, "weight", True), strength_request(), False),
    "zero_reps": (_set_value(1, "reps", 0), strength_request(), False),
    "too_many_reps": (_set_value(1, "reps", 16), strength_request(), False),
    "too_few_reps": (_set_value(1, "reps", 4), strength_request(), False),
    "twenty_reps_at_a_light_weight": (_set_value(2, "reps", 20), strength_request(), True),
    "twenty_one_reps_at_a_light_weight": (_set_value(2, "reps", 21), strength_request(), False),
    "rest_too_short": (_set_value(1, "rest", 20), strength_request(), False),
    "rest_too_long": (_set_value(1, "rest", 300), strength_request(), False),
    "untested_mode": (_set_value(1, "mode", 2), strength_request(), False),
    "too_many_sets": (lambda reply: reply["exercises"][1]["sets"].extend(reply["exercises"][1]["sets"]),
                      strength_request(), False),
    "too_few_exercises": (lambda reply: reply.update(exercises=reply["exercises"][:2]), strength_request(), False),
    "too_many_exercises": (lambda reply: reply.update(exercises=reply["exercises"] * 3), strength_request(), False),
    # An upper-body/core day: the sample passes; one leg or unknown-muscle exercise added is refused.
    "valid_upper_core_day": (_upper_core_with(), strength_request(focus="upper_core"), True),
    "leg_exercise_on_an_upper_core_day": (_upper_core_with(sample_strength_reply(sets_per_exercise=2)["exercises"][1]),
                                          strength_request(focus="upper_core"), False),
    "unknown_muscle_on_an_upper_core_day": (_upper_core_with({"id": 207, "title": "Bodyweight Mystery Move",
                                                              "sets": [{"reps": 10, "weight": 0, "mode": 1, "rest": 60}]}),
                                            strength_request(focus="upper_core"), False),
    "title_says_upper_core_on_a_leg_day": (lambda reply: reply.update(title="Upper body and core"),
                                           strength_request(), False),
    "title_names_her_cycle": (lambda reply: reply.update(title="Luteal legs"), strength_request(), False),
    "rationale_names_her_cycle": (lambda reply: reply.update(rationale="Lighter because your period is due."),
                                  strength_request(), False),
    # Ease-off (asked for, poor recovery or her cycle's easy window): at most 2 sets an exercise, 12 in all.
    "three_sets_on_an_ease_off_day": (_upper_core_with(), strength_request(focus="upper_core",
        ease_off=True, recovery=POOR_RECOVERY, cycle=LUTEAL_CYCLE), False),
    "two_sets_on_an_ease_off_day": (lambda reply: reply.update(sample_strength_reply(sets_per_exercise=2)),
                                    strength_request(ease_off=True, recovery=POOR_RECOVERY, cycle=LUTEAL_CYCLE), True),
    # [A6] Two sets each, but 14 in all: over the eased day's total.
    "fourteen_sets_on_an_ease_off_day": (
        lambda reply: reply.update(exercises=sample_strength_reply(sets_per_exercise=2)["exercises"][1:] * 2
                                   + [sample_strength_reply()["exercises"][0]] * 2),
        strength_request(ease_off=True), False),
    # [A5] Exactly at each limit passes: 15 reps, rest 30 and 240 s, the barbell's full 10 kg, a half-kilo weight.
    "exactly_at_the_limits": (lambda reply: (_set_value(1, "reps", 15)(reply), _set_value(1, "rest", 30)(reply),
                                             _set_value(2, "rest", 240)(reply), _set_value(1, "weight", 10)(reply),
                                             _set_value(2, "weight", 2.5)(reply)), strength_request(), True),
    "ten_exercises": (lambda reply: reply.update(exercises=[
        sample_strength_reply(1)["exercises"][index] for index in (0, 0, 1, 1, 2, 2, 3, 3, 3, 3)]),
                      strength_request(), True),
    # Sets: 2 an exercise on any day that works the legs, 4 a leg muscle, 8 for the legs in all.
    "three_sets_on_a_leg_day": (lambda reply: reply.update(sample_strength_reply(3)), strength_request(), False),
    "four_quad_sets_and_eight_leg_sets": (_again(1, 2), strength_request(), True),
    "six_quad_sets": (_again(1, 1), strength_request(), False),
    "nine_leg_sets": (lambda reply: (_again(1, 2)(reply), reply["exercises"].append(_one_set(207))),
                      strength_request(), False),
    # Upper body and core: 6 a muscle, 12 in a 30-min session (the sample has 3 and 3), pulling at least as much as
    # pushing, and 4 core sets (the sample's plank comes first, as a warm-up).
    "six_sets_an_upper_muscle": (lambda reply: (_upper_core_with()(reply), _longer_rests(90)(reply), _again(1)(reply)),
                                 strength_request(focus="upper_core"), True),
    "seven_sets_an_upper_muscle": (lambda reply: (_upper_core_with(_one_set(204, 4))(reply), _again(1)(reply)),
                                   strength_request(focus="upper_core", session_minutes=45), False),
    "more_pushing_than_pulling": (_upper_core_with(_one_set(205, 4)), strength_request(focus="upper_core"), False),
    "four_core_sets": (lambda reply: (_upper_core_with()(reply), _longer_rests(90)(reply),
                                      reply["exercises"].extend([_one_set(206)] * 4)),
                       strength_request(focus="upper_core"), True),
    "five_core_sets": (_upper_core_with(*[_one_set(206)] * 5),
                       strength_request(focus="upper_core", session_minutes=45), False),
    # Full body: legs, a pull and a push, under a title that says so.
    "full_body": (_full_body(204, 205), strength_request(focus="full_body"), True),
    "full_body_without_a_push": (_full_body(204), strength_request(focus="full_body"), False),
    "full_body_titled_as_legs": (lambda reply: (_full_body(204, 205)(reply), reply.update(title="Legs")),
                                 strength_request(focus="full_body"), False),
}


@pytest.mark.parametrize("change_reply, request_, passes", STRENGTH_CASES.values(), ids=STRENGTH_CASES)
def test_a_strength_workout_passes_only_within_her_shortlist_weights_limits_focus_and_ease_off(
        change_reply, request_, passes):
    problems = check_strength_workout(_strength_reply(change_reply), request_)

    assert (problems == []) is passes, problems
    # Problems go back to the coach for its retry: never her recovery values or cycle.
    text = " ".join(problems).lower()
    assert not any(value in text for value in ("1.87", "6.3", "luteal", "hrv", "period_expected")), problems


def _longer_rests(rest):
    """Every set's rest becomes `rest` seconds."""
    return lambda reply: [one_set.update(rest=rest) for exercise in reply["exercises"] for one_set in exercise["sets"]]


# The session length she picked (20, 30 or 45 min), against the plain-code estimate: about 4 s a rep, each set's
# rest and 45 s to set up each exercise. The upper-body-and-core sample's 3 exercises estimate at:
#   3 sets each: 345 + 525 + 525 = 1395 s (about 23 min)
#   2 sets each: 245 + 365 + 365 =  975 s (about 16 min)
#   1 set each:  145 + 205 + 205 =  555 s (about 9 min)
#   2 sets each, every rest 240 s: 3 x 605 = 1815 s (about 30 min)
#   3 sets each, every rest 180 s: 3 x 705 = 2115 s (about 35 min)
# A normal session must fill at least three-quarters of the length; an eased one only stays within it.
SESSION_LENGTH_CASES = {
    "23_min_fits_30": (3, None, 30, False, True),
    "23_min_too_long_for_20": (3, None, 20, False, False),
    "23_min_too_short_for_45": (3, None, 45, False, False),
    "16_min_fits_20": (2, None, 20, False, True),
    "9_min_too_short_for_20": (1, None, 20, False, False),
    "eased_16_min_fits_45": (2, None, 45, True, True),
    "eased_just_over_30_min_too_long_for_30": (2, 240, 30, True, False),
    "35_min_fits_45": (3, 180, 45, False, True),
}


def _upper_core_reply_of(sets_per_exercise):
    reply = sample_upper_core_reply()
    for exercise in reply["exercises"]:
        exercise["sets"] = exercise["sets"][:sets_per_exercise]
    return reply


@pytest.mark.parametrize("sets_per_exercise, rest, minutes, eased, passes", SESSION_LENGTH_CASES.values(),
                         ids=SESSION_LENGTH_CASES)
def test_a_strength_workout_must_fit_the_session_length_she_picked_and_an_eased_one_may_be_shorter(
        sets_per_exercise, rest, minutes, eased, passes):
    reply = _upper_core_reply_of(sets_per_exercise)
    if rest is not None:
        _longer_rests(rest)(reply)
    expected_seconds = {(3, None): 1395, (2, None): 975, (1, None): 555, (2, 240): 1815,
                        (3, 180): 2115}[(sets_per_exercise, rest)]

    assert estimate_strength_seconds(reply["exercises"]) == expected_seconds
    problems = check_strength_workout(
        reply, strength_request(focus="upper_core", ease_off=eased, session_minutes=minutes))

    assert (problems == []) is passes, problems
    if not passes:
        assert any("min" in problem for problem in problems), problems


def test_a_leg_day_may_be_shorter_than_her_session_length_but_never_longer():
    reply = sample_strength_reply()  # about 17 min: its few sets can't fill 45
    assert check_strength_workout(reply, strength_request(session_minutes=45)) == []
    _longer_rests(180)(reply)
    assert any("min" in problem for problem in check_strength_workout(reply, strength_request(session_minutes=20)))


# [A2] Exactly at a 20-min session's edges: 1200 s (all of it) and 900 s (three-quarters) pass; one second past
# either is refused. The sample's 2-set session (975 s) moves by the pulldown's two rests (120 s each).
@pytest.mark.parametrize("pulldown_rests, seconds, passes", [
    ((240, 225), 1200, True),
    ((240, 226), 1201, False),
    ((83, 82), 900, True),
    ((82, 82), 899, False),
], ids=["exactly_20_min", "one_second_over", "exactly_three_quarters", "one_second_under"])
def test_a_strength_workout_exactly_at_the_session_lengths_edges_passes_and_a_second_past_them_is_refused(
        pulldown_rests, seconds, passes):
    reply = _upper_core_reply_of(2)
    for one_set, rest in zip(reply["exercises"][1]["sets"], pulldown_rests):
        one_set["rest"] = rest

    assert estimate_strength_seconds(reply["exercises"]) == seconds
    problems = check_strength_workout(reply, strength_request(focus="upper_core", session_minutes=20))

    assert (problems == []) is passes, problems


# Names no session may use, and names filed under an upper-body muscle that work the legs (fine on a leg day).
@pytest.mark.parametrize("focus, name, muscle, passes", [
    ("legs", "Split Squat Jump", "Quads", False),
    ("legs", "Pogo Hops", "Calves", False),
    ("legs", "Jumping Lunge", "Quads", False),
    ("legs", "Jumping Jack", "Full Body", True),
    ("legs", "Bentover Row", "Lats", False),
    ("legs", "Barbell Bent-Over Row", "Lats", False),
    ("legs", "Barbell Upright Row", "Side Delts", False),
    ("legs", "Squatting Biceps Curl", "Biceps", True),
    ("upper_core", "Squatting Biceps Curl", "Biceps", False),
    ("upper_core", "Seated Row", "Lats", True),
])
def test_jumps_bent_over_and_upright_rows_and_leg_moves_on_an_upper_day_are_refused_by_name(
        focus, name, muscle, passes):
    request = strength_request(focus=focus)
    request["exercises_by_id"][301] = {"exercise_id": 301, "name": name, "muscle": muscle, "tab": "Training",
                                       "accessory": "bodyweight"}
    reply = sample_strength_reply() if focus == "legs" else sample_upper_core_reply()
    reply["exercises"].append(_one_set(301))

    problems = check_strength_workout(reply, request)

    assert (problems == []) is passes, problems


def _one_exercise_request(focus, muscle, accessory):
    """A request whose shortlist holds exercise 301 (`muscle`, `accessory`) next to the sample's."""
    request = strength_request(focus=focus)
    request["exercises_by_id"][301] = {"exercise_id": 301, "name": "Test move", "muscle": muscle, "tab": "Training",
                                       "accessory": accessory}
    return request


def _with_exercise_301(title, weight):
    reply = sample_strength_reply()
    reply["title"] = title
    reply["exercises"] = [reply["exercises"][0], reply["exercises"][3],
                          {"id": 301, "title": "Test move",
                           "sets": [{"reps": 10, "weight": weight, "mode": 1, "rest": 60}]}]
    return reply


@pytest.mark.parametrize("accessory", sorted({*NAME_WORD_ACCESSORY.values(), ALWAYS_ALLOWED}))
def test_every_attachment_the_shortlist_can_hold_has_a_weight_ceiling(accessory):
    # [A2] An attachment with no starting weight would let any weight through.
    problems = check_strength_workout(_with_exercise_301("Legs and glutes", 500),
                                      _one_exercise_request("legs", "Legs", accessory))

    assert any("exercise 301 set 1" in problem for problem in problems), problems


# A strength title's focus goes by whole words, so a leg day whose title only contains the letters (Score, Hardcore,
# Supper) is still a leg day and is kept away from runs.
@pytest.mark.parametrize("title, focus", [
    ("Upper body and core", "upper_core"), ("Core strength", "upper_core"), ("Upper-body push", "upper_core"),
    ("CORE", "upper_core"), ("Legs and glutes", "legs"), ("Hardcore legs", "legs"), ("Score day: squats", "legs"),
    ("Supper squats", "legs"), ("Full body and core", "legs"), ("FULL-BODY upper focus", "legs"),
])
def test_strength_focus_reads_upper_or_core_only_as_whole_words(title, focus):
    assert strength_focus(title) == focus


def _workout_json(*sets_per_exercise: int) -> str:
    return json.dumps({"name": "Cadence · Legs", "exercises": [{"id": 202, "sets": [{"reps": 10}] * count}
                                                               for count in sets_per_exercise]})


# A leg day is light with at most 2 sets an exercise. One not
# written yet will be written light; one that can't be read counts as full size.
@pytest.mark.parametrize("steps_json, light", [
    (_workout_json(1, 2), True), (_workout_json(1, 3), False), (None, True), ("not json", False),
    ('{"name": "no exercises"}', False), ('{"exercises": [{"id": 202}]}', False),
], ids=["2_sets_an_exercise", "3_sets_on_one", "not_written_yet", "unreadable", "no_exercises",
        "no_sets"])
def test_a_leg_workout_is_light_only_at_two_sets_an_exercise(steps_json, light):
    assert is_light_leg_workout(steps_json) is light
    if steps_json is not None:  # the copies' SQL condition says the same
        [row] = sqlite3.connect(":memory:").execute(
            f"SELECT {light_legs_sql('saved.steps')} FROM (SELECT ? AS steps) saved", (steps_json,))
        assert bool(row[0]) is light


HABIT = sample_goal(progression="habit")


def _week_2_long_run(long_min):
    """The Go gently plan with week 2's Sunday run `long_min` running minutes, its other runs 20 as in week 1: the
    plan's first run past 20."""
    return _with_week_runs(HABIT_RUN_MINUTES, 2, (20, 20, 20, long_min))


def _with_week_runs(run_minutes, week, runs):
    """The sample plan at `run_minutes`, with `week`'s four runs (Mon, Wed, Fri, Sun) easy at `runs` running minutes."""
    workouts = sample_plan(run_minutes=run_minutes)["workouts"]
    in_week = [i for i, w in enumerate(workouts) if w["week"] == week]
    return plan_with_workouts(run_minutes, {
        index: easy_run_workout(date.fromisoformat(workouts[index]["date"]), week, run_min)
        for index, run_min in zip(in_week, runs)})


def _research_plan(*weeks):
    """A plan of 3 runs a week (Tue, Thu, Sun) at each week's running minutes; a week given as a list is a deload."""
    workouts = [easy_run_workout(date(2026, 11, 23) + timedelta(weeks=index, days=offset), index + 1, minutes)
                for index, runs in enumerate(weeks) for offset, minutes in zip((1, 3, 6), runs)]
    return {"weeks_total": len(weeks), "workouts": workouts, "rationale": "From the research.", "weeks": [
        {"week": index + 1, "title": "A steady week", "phase": "build", "deload": isinstance(runs, list),
         "weekly_run_min": sum(runs), "focus": "Steady"} for index, runs in enumerate(weeks)]}


def _three_runs(goal_type, weeks_total, **overrides):
    target = date(2026, 11, 23) + timedelta(weeks=weeks_total, days=-1)
    return sample_goal(goal_type=goal_type, run_days=3, weeks_total=weeks_total, target_date=target.isoformat(), **overrides)


# The research report's three sample plans (docs/running-plan-research.md): running minutes of each run.
RESEARCH_5K = ((20, 20, 20), (20, 20, 24), (21, 24, 28), [16, 16, 20], (20, 25, 33), (20, 27, 38), (22, 28, 43),
               [15, 22, 30], (24, 30, 46), (20, 15, 50))
RESEARCH_10K = ((20, 20, 20), (20, 20, 25), (21, 21, 30), [16, 16, 21], (21, 24, 35), (24, 27, 40), (27, 30, 45),
                [20, 20, 33], (30, 30, 50), (32, 35, 55), (33, 35, 60), (20, 15, 65))
RESEARCH_HABIT = ((20, 20, 20), (20, 20, 21), (21, 21, 24), [16, 16, 18], (21, 21, 24), (24, 24, 24), (24, 24, 25),
                  (24, 24, 25))


def _research_5k_with(week, runs):
    return _research_plan(*RESEARCH_5K[:week - 1], runs, *RESEARCH_5K[week:])


def _on_monday(plan, day):
    """`plan` with its run on `day` a day earlier."""
    earlier = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    return dict(plan, workouts=[dict(w, date=earlier) if w["date"] == day else w for w in plan["workouts"]])


RESEARCH_CASES = {
    "the_5k_plan": (_research_plan(*RESEARCH_5K), _three_runs("5k", 10), None),
    "the_10k_plan": (_research_plan(*RESEARCH_10K), _three_runs("10k", 12), None),
    "the_habit_plan": (_research_plan(*RESEARCH_HABIT), _three_runs("habit", 8), None),
    # The goal run is held to the same limit as every other: 46 min allows 51.
    "a_goal_run_too_long": (_research_5k_with(10, (20, 15, 52)), _three_runs("5k", 10),
                            "52 running min, after a longest of 46"),
    "two_new_longest_runs_in_a_week": (_research_5k_with(2, (20, 22, 24)), _three_runs("5k", 10),
                                       "a new longest run within 7 days"),
    "a_deload_week_not_marked": (_research_5k_with(4, (16, 16, 20)), _three_runs("5k", 10),
                                 "week 4: 4 weeks in a row without a deload; at least one in every 4"),
    "a_deload_week_barely_easier": (_research_5k_with(4, [20, 21, 22]), _three_runs("5k", 10),
                                    "week 4: a deload of 63 run min after 73"),
    "a_deload_week_with_a_full_long_run": (_research_5k_with(4, [12, 12, 27]), _three_runs("5k", 10),
                                           "week 4: a deload's longest run is 27 running min after 28"),
    "three_runs_a_week_back_to_back": (_on_monday(_research_plan(*RESEARCH_5K), "2026-12-03"), _three_runs("5k", 10),
                                       "2026-12-01: run days two days in a row"),
}


@pytest.mark.parametrize("reply, goal, problem", RESEARCH_CASES.values(), ids=RESEARCH_CASES)
def test_the_research_plans_pass_and_each_limit_they_rest_on_is_checked(reply, goal, problem):
    problems = check_new_plan(reply, goal)

    assert (problems == []) if problem is None else any(problem in found for found in problems), problems


def test_a_hard_session_in_a_deload_week_is_refused():
    plan = sample_plan()
    [index] = [i for i, w in enumerate(plan["workouts"]) if w["date"] == "2026-12-16"]  # week 4, Wednesday

    assert any("week 4: an interval or fartlek session in a deload week" in found
               for found in check_new_plan(plan_with_workout(index, session_type="fartlek"), sample_goal()))


PROGRESSION_CASES = {
    "habit_rises_within_10_percent": (sample_plan(run_minutes=HABIT_RUN_MINUTES), HABIT, True),
    "habit_rises_15_percent": (sample_plan(run_minutes=FIFTEEN_PERCENT_IN_WEEK_2), HABIT, False),
    "habit_long_run_3_min_longer": (_week_2_long_run(23), HABIT, True),
    "habit_long_run_4_min_longer": (_week_2_long_run(24), HABIT, False),
    # A goal without a progression (older builds) is Balanced.
    "balanced_rises_15_percent": (
        sample_plan(run_minutes=FIFTEEN_PERCENT_IN_WEEK_2), sample_goal(progression="balanced"), True),
    "no_progression_rises_15_percent": (sample_plan(run_minutes=FIFTEEN_PERCENT_IN_WEEK_2), sample_goal(), True),
    # The cap is on each run's whole minutes, walks included, any pace (the sample plan's longest: week 7's intervals,
    # 18 running + 4 × 2 min walk recoveries + 10 walking = 36).
    "every_run_within_the_cap": (sample_plan(), sample_goal(max_run_min=36), True),
    "a_run_over_the_cap": (sample_plan(), sample_goal(max_run_min=35), False),
    "a_habit_run_over_the_cap": (sample_plan(run_minutes=HABIT_RUN_MINUTES), dict(HABIT, max_run_min=30), False),
}


@pytest.mark.parametrize("reply, goal, passes", PROGRESSION_CASES.values(), ids=PROGRESSION_CASES)
def test_a_new_plan_ramps_at_its_progression_and_keeps_every_run_within_the_cap(reply, goal, passes):
    problems = check_new_plan(reply, goal)

    assert (problems == []) is passes, problems


def _at_pace(situation, name, cap=None):
    """`situation` for a plan built at progression `name`, its runs capped at `cap` minutes (None: no cap)."""
    return dict(situation, progression={"name": name, "max_run_min": cap})


# WEEK_EDGE's plan week 2 holds Monday's easy 30 and Tuesday's intervals 30. Monday made 40 and Tuesday an easy 20
# keeps the week's 60 min: no added time, but Monday is now longer than the week's longest run.
_LONGER_MONDAY_SAME_WEEK = sample_adjustment(
    change("modify", "w-e", "2026-11-30", "2026-11-30", workout=_easy_run_of("2026-11-30", 2, 40, 2400)),
    change("modify", "w-b", "2026-12-01", "2026-12-01", workout=_easy_run_of("2026-12-01", 2, 20, 1200)))
# A check-in's restart week after this week's 120 min (its planned week 2: four 40-min runs): four runs of 32 min
# (22 running) make 128, over habit's +5% (127 with the rounding minute), within balanced's +10% (133).
_RESTART_AT_128 = _restart_weeks(*((day, _easy(22)) for day in _MON_WED_FRI_SUN))
_RESTART_PLANNED_160 = {f"2026-{day}": 40 for day in ("11-30", "12-02", "12-04", "12-06")}

# [A2] Two 40-min walk-runs of 15 running min in plan week 2. Monday made 20 running min and Tuesday 10 keeps the
# week's 80 min and 30 running min: only Monday's running minutes go past the week's longest.
_WALK_RUN_WEEK = dict(sample_situation(), today="2026-11-28", today_outcomes=[], upcoming=[
    _upcoming("w-e", "2026-11-30", 2, "walk_run", 40, 15), _upcoming("w-b", "2026-12-01", 2, "walk_run", 40, 15)])
_MORE_RUNNING_ON_MONDAY = sample_adjustment(
    change("modify", "w-e", "2026-11-30", "2026-11-30", workout=walk_run_workout(date(2026, 11, 30), 2, 40, 20)),
    change("modify", "w-b", "2026-12-01", "2026-12-01", workout=walk_run_workout(date(2026, 12, 1), 2, 40, 10)))
# [A3] Sunday's 40-min run (plan week 1) moved into week 2, whose two 30-min runs are removed: week 2 holds 40 after
# 60 planned (no added time), but its longest run grows from 30 to 40.
_LONG_RUN_INTO_WEEK_2 = dict(sample_situation(), today="2026-11-28", today_outcomes=[], upcoming=[
    _upcoming("w-a", "2026-11-29", 1, "easy_run", 40), _upcoming("w-e", "2026-11-30", 2, "easy_run"),
    _upcoming("w-b", "2026-12-01", 2, "easy_run")])
_MOVE_LONG_RUN_INTO_WEEK_2 = sample_adjustment(
    change("move", "w-a", "2026-11-29", "2026-12-02"), change("remove", "w-e", "2026-11-30", "2026-11-30"),
    change("remove", "w-b", "2026-12-01", "2026-12-01"))
# [A5] Week 2 already holds a 40-min run: Sunday's 40 moved in (both week-2 runs removed) is no longer than its longest.
_LONG_RUN_INTO_WEEK_OF_40 = dict(_LONG_RUN_INTO_WEEK_2, upcoming=[
    _upcoming("w-a", "2026-11-29", 1, "easy_run", 40), _upcoming("w-e", "2026-11-30", 2, "easy_run", 40),
    _upcoming("w-b", "2026-12-01", 2, "easy_run")])
# [A4] A restart week of four walk-runs with 27 running min each (108) after this week's 100 running min (200 in all,
# 120 running planned to move away): within the total, over habit's +5% (106 with the rounding minute) in running
# minutes only, within balanced's +10% (111).
_RESTART_RUNNING_108 = _restart_weeks(*((day, _walk_run_of(27, total_min=40)) for day in _MON_WED_FRI_SUN))
_RESTART_RUNNING_NIGHT = dict(moving={f"2026-{day}": 50 for day in ("11-30", "12-02", "12-04", "12-06")},
                              moving_running=30, longest=45, week_total=200, week_running=100)

COACH_PACE_CASES = {
    "habit_run_given_more_running_minutes_than_the_weeks_longest": (
        check_adjustment, _MORE_RUNNING_ON_MONDAY, _at_pace(_WALK_RUN_WEEK, "habit"),
        "20 running min, longer than plan week 2's longest run (15)"),
    "habit_long_run_moved_into_a_week_of_shorter_runs": (
        check_adjustment, _MOVE_LONG_RUN_INTO_WEEK_2, _at_pace(_LONG_RUN_INTO_WEEK_2, "habit"), False),
    "balanced_long_run_moved_into_a_week_of_shorter_runs": (
        check_adjustment, _MOVE_LONG_RUN_INTO_WEEK_2, _at_pace(_LONG_RUN_INTO_WEEK_2, "balanced"), True),
    "habit_long_run_moved_into_a_week_with_a_run_as_long": (
        check_adjustment, _MOVE_LONG_RUN_INTO_WEEK_2, _at_pace(_LONG_RUN_INTO_WEEK_OF_40, "habit"), True),
    "habit_restart_week_running_minutes_over_5_percent": (
        check_check_in, _RESTART_RUNNING_108, _at_pace(_restart_night(**_RESTART_RUNNING_NIGHT), "habit"),
        "restart week 1: 108 running min after 100 this week; over the 5% rule"),
    # (check, reply, situation, the problem it must report, True when it passes, False for any problem)
    # The cap holds for every pace: Monday's run kept at 30 min (no added time) is still over a 25-min cap.
    "nightly_run_over_the_cap": (
        check_adjustment, sample_adjustment(change("modify", "w-e", "2026-11-30", "2026-11-30",
                                                   workout=_easy_run_of("2026-11-30", 2, 30, 1800))),
        _at_pace(WEEK_EDGE, "balanced", cap=25), "2026-11-30: 30 min; runs are at most 25 min"),
    "nightly_run_within_the_cap": (
        check_adjustment, sample_adjustment(change("modify", "w-e", "2026-11-30", "2026-11-30",
                                                   workout=_easy_run_of("2026-11-30", 2, 30, 1800))),
        _at_pace(WEEK_EDGE, "habit", cap=30), True),
    "check_in_restart_run_over_the_cap": (  # each restart run is 25 min
        check_check_in, _check_in_reply(goal_shift_days=7, restart_workouts=_restart_runs(30, 3)),
        _at_pace(_restart_night(), "balanced", cap=20), "runs are at most 20 min"),
    # Build the habit: a coach change never makes a run longer than its plan week's longest, even at the same total.
    "habit_run_made_longer_than_the_weeks_longest": (
        check_adjustment, _LONGER_MONDAY_SAME_WEEK, _at_pace(WEEK_EDGE, "habit"), False),
    # A check-in's restart weeks grow at most at the plan's rate.
    "habit_restart_week_over_5_percent": (
        check_check_in, _RESTART_AT_128,
        _at_pace(_restart_night(longest=45, moving=_RESTART_PLANNED_160), "habit"),
        "restart week 1: 128 min after 120 this week; over the 5% rule"),
}


@pytest.mark.parametrize("check, reply, situation, expected", COACH_PACE_CASES.values(), ids=COACH_PACE_CASES)
def test_the_coach_and_check_ins_keep_to_the_plans_progression_and_run_cap(check, reply, situation, expected):
    problems = check(reply, situation)

    if expected is True:
        assert problems == []
    elif expected is False:
        assert problems, "the change must be refused"
    else:
        assert any(expected in found for found in problems), problems


def test_a_habit_plans_coach_is_told_its_own_weekly_rise_not_balanceds():
    run_made_longer, _, problem = ADDED_TIME_CASES["nightly_run_made_longer"]

    problems = check_adjustment(run_made_longer, _at_pace(WEEK_EDGE, "habit"))

    assert any(problem in found for found in problems), problems
    assert not any("15%" in found for found in problems), problems
    assert any("up to 10% or 5 min a week" in found for found in problems), problems


# A pace change on Wed 25 Nov, in week 2 of a plan from Mon 16 Nov to Sun 13 Dec: weeks 3-4 re-planned from Mon 30 Nov
# at Go gently under a 40-min cap, after this week's 4 runs of 30 running minutes (120); an upper-body day on Tue 1 Dec.
PACE_SITUATION = {
    "today": "2026-11-25", "plan_start_date": "2026-11-16", "replan_from": "2026-11-30", "first_week": 3,
    "last_day": "2026-12-13", "target_date": "2026-12-13", "allowed_goal_shift_days": [0, 7, 14],
    "progression": {"name": "habit", "max_run_min": 40},
    "this_week": {"week_total_min": 120, "week_total_run_min": 120, "longest_run_min": 30, "longest_run_run_min": 30},
    "weekly_split": {"run_days": 4, "strength_days": 1},
    "strength_days": [{"date": "2026-12-01", "week": 3, "session_type": "strength",
                       "title": "Upper body & core strength"}],
    "skipped_dates": [], "added_run_dates": [],
    "runs_before_replan": [{"date": "2026-11-27", "session_type": "run"}, {"date": "2026-11-29", "session_type": "run"}],
}
BALANCED = {"name": "balanced", "max_run_min": None}
# This week's runs had walks: its longest was 40 min, 30 of them running. No cap, so only the single-run limit holds.
LONGER_THIS_WEEK = {"progression": {"name": "habit", "max_run_min": None}, "this_week": {
    "week_total_min": 160, "week_total_run_min": 120, "longest_run_min": 40, "longest_run_run_min": 30}}


def _with_workout(reply: dict, index: int, **fields) -> dict:
    workouts = [dict(w) for w in reply["workouts"]]
    workouts[index].update(fields)
    return dict(reply, workouts=sorted(workouts, key=lambda w: w["date"]))


PACE_CASES = {
    "shift_not_allowed_without_a_goal_date": (
        pace_change_reply(shift=7), dict(PACE_SITUATION, allowed_goal_shift_days=[0]), "goal_shift_days 7 must be one of 0"),
    "weeks_not_from_the_first_replanned_week": (pace_change_reply(), dict(PACE_SITUATION, first_week=1),
                                                "weeks must be numbered 1 to 4"),
    "a_run_this_week": (_with_workout(pace_change_reply(), 0, date="2026-11-28", week=2), PACE_SITUATION,
                        "2026-11-28: outside the weeks to plan"),
    "a_strength_day": (_with_workout(pace_change_reply(), 1, session_type="strength"), PACE_SITUATION,
                       "2026-12-02: runs only"),
    "on_a_skipped_day": (pace_change_reply(), dict(PACE_SITUATION, skipped_dates=["2026-12-02"]),
                         "2026-12-02: she skipped it or added her own run"),
    "on_an_added_run_day": (pace_change_reply(), dict(PACE_SITUATION, added_run_dates=["2026-12-04"]),
                            "2026-12-04: she skipped it or added her own run"),
    # A skipped day counts as one of its week's runs: three more fill the week (and week 4 rises 5% from their 75).
    "a_skipped_day_counts_for_the_split": (pace_change_reply(run_min=(25, 19), drop=("2026-12-02",)),
                                           dict(PACE_SITUATION, skipped_dates=["2026-12-02"]), True),
    "a_run_short_in_a_full_week": (pace_change_reply(drop=("2026-12-02",)), PACE_SITUATION, "week 3: 3 run days"),
    "on_her_strength_day": (_with_workout(pace_change_reply(), 1, date="2026-12-01"), PACE_SITUATION,
                            "2026-12-01: more than one workout"),
    "next_to_a_leg_day": (pace_change_reply(), dict(PACE_SITUATION, strength_days=[
        {"date": "2026-12-01", "week": 3, "session_type": "strength", "title": "Legs and glutes"}]),
        "2026-12-01: leg strength next to a run day"),
    "the_day_after_a_leg_day_with_a_long_run_before_it": (
        _with_workout(pace_change_reply(), 0, date="2026-12-01"), dict(
            PACE_SITUATION, runs_before_replan=[{"date": "2026-11-29", "session_type": "long_easy_run"}], strength_days=[
                {"date": "2026-11-30", "week": 3, "session_type": "strength", "title": "Legs", "light": True}]),
        "2026-11-30: leg strength next to a run day (2026-11-29): long_easy_run"),
    # This week's full-size leg day already sat between two runs: not the coach's to fix.
    "a_leg_day_this_week_already_beside_runs": (pace_change_reply(), dict(PACE_SITUATION, strength_days=[
        {"date": "2026-11-28", "week": 2, "session_type": "strength", "title": "Legs and glutes"}]), True),
    "three_in_a_row_with_the_runs_before": (pace_change_reply(), dict(PACE_SITUATION, runs_before_replan=[
        {"date": "2026-11-28", "session_type": "run"}, {"date": "2026-11-29", "session_type": "run"}]),
        "2026-11-28: three run days in a row"),
    "a_run_longer_than_this_weeks_longest_allows": (_with_workout(pace_change_reply(run_min=(28, 28)), 3, **easy_run_workout(
        date(2026, 12, 6), 3, 34)), dict(PACE_SITUATION, **LONGER_THIS_WEEK),
        "2026-12-06: 34 running min, after a longest of 30"),
    "faster_over_15_percent_of_this_week": (pace_change_reply(run_min=(35, 35)), dict(PACE_SITUATION, progression=BALANCED),
                                            "week 3: 140 run min after 120; over 15% or 8 min a week"),
}


@pytest.mark.parametrize("reply, situation, expected", PACE_CASES.values(), ids=PACE_CASES)
def test_a_pace_changes_weeks_keep_to_the_new_pace_from_this_week_and_leave_her_days_alone(reply, situation, expected):
    problems = check_pace_change(reply, situation)

    if expected is True:
        assert problems == []
    else:
        assert any(expected in found for found in problems), problems
