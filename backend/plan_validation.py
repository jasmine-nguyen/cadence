"""Checks a planner reply (a new plan or a nightly adjustment) before anything uses it: its shape first,
then the coaching rules. Each check returns a list of plain problems, empty when the reply passes.

Problems name only dates, workout ids, session types, minutes and rules, never health or cycle data,
because they are sent back to the planner for its one retry.

Running minutes = minutes of run steps only (walks excluded), measured from saved steps for planned runs
(`run_min`) and from blocks for the coach's runs, exactly as the new plan's progression rule does. Every coach-change rule
that limits time limits running minutes as well as total minutes. (Saved steps: `workout_steps.run_step_minutes`;
blocks: `run_seconds`.)
"""

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, timedelta

from backend.planned_workouts import full_week_minutes, plan_week
from backend.weekly_split import WeeklySplit, first_week_split, plan_monday
from backend.workout_steps import block_seconds, round_minutes
from backend.workout_planner import (
    ADJUSTMENT_JSON_SCHEMA, CHECK_IN_JSON_SCHEMA, NEW_PLAN_JSON_SCHEMA, PACE_CHANGE_JSON_SCHEMA, STRENGTH_MODES,
    STRENGTH_WORKOUT_JSON_SCHEMA,
)

HARD_SESSION_TYPES = ("intervals", "fartlek")
TIRING_RUN_TYPES = (*HARD_SESSION_TYPES, "benchmark", "long_easy_run", "long")  # the rest of the known run kinds
# The runs that leave a light leg day's legs alone (`run_allowed_beside_leg_day`): the only ones it may have the day
# after, and the ones it may have the day before when a run follows it (`_leg_day_problems`).
LEG_DAY_NEIGHBOUR_RUN_TYPES = ("easy_run", "walk_run", "strides")
# A workout title goes into the reminder push and the watch sync's log lines, so it never names her cycle. Whole
# words for cycle and period ("Easy cycling" is fine: a false match fails the night), word starts for the rest.
_CYCLE_WORDS = re.compile(r"\b(?:cycles?|periods?|pms)\b|\b(?:menstru|ovulat|luteal|follicular)", re.IGNORECASE)
# Every other session type is a run, including the database's own types (`run`, `walk`, `long`) in an adjustment.
NON_RUN_SESSION_TYPES = ("strength", "rest", "cross_training")
# The furthest any cross-day rule looks from a day: three run days in a row reaches 2 days either side (a leg day,
# 1). Whatever a planner may change, its data holds this many days either side, for both edges of what it changes.
RULE_REACH_DAYS = 2

# How fast a plan ramps (`plans.progression`; a goal or plan without one is balanced), gentlest first.
PROGRESSIONS = ("habit", "balanced", "goal_date")
DEFAULT_PROGRESSION = "balanced"
# The most a week's running minutes, and a single run's, may rise at each progression, as (share, minutes): whichever
# allows more, as a share of a short run is too small to schedule. A jump in one run's length is what research links to
# injury, so the single run is limited as well as the week (docs/running-plan-research.md).
WEEKLY_RISE = {"habit": (0.10, 5), "balanced": (0.15, 8), "goal_date": (0.20, 10)}
SINGLE_RUN_RISE = {"habit": (0.10, 3), "balanced": (0.10, 5), "goal_date": (0.10, 5)}
LONGEST_RUN_DAYS = 30  # a run is compared with the longest of the days before it...
LONGER_RUN_GAP_DAYS = 7  # ...and only one run in this many days may go past it
# A check-in's restart weeks keep a gentler weekly rise, as (while a week is under 60 min, otherwise).
RESTART_RISE = {"habit": (0.10, 0.05), "balanced": (0.20, 0.10), "goal_date": (0.20, 0.10)}
RUN_CAP_MIN_RANGE = (20, 180)  # `plans.max_run_min`: the longest a run may be capped at, whole minutes
# Every how many weeks, at most, a plan has an easier (deload) week at each progression. The goal week ends the count.
DELOAD_EVERY = {"habit": 3, "balanced": 4, "goal_date": 5}
DELOAD_SHARE = 0.80  # a deload week's running minutes and longest run, at most this share of the last full week's
MAX_RUN_DAYS_NEVER_BACK_TO_BACK = 3  # with up to this many runs a week, a new plan never runs two days in a row

# A GM2 strength workout's limits. Starting weights (each attachment's ceiling) come in the request.
STRENGTH_EXERCISES = (3, 10)  # exercises in a session, warm-ups included
STRENGTH_SETS = (1, 3)  # sets per exercise
STRENGTH_REPS = (1, 30)
STRENGTH_REST_S = (30, 240)
EASED_SETS_PER_EXERCISE = 2  # on an eased day (asked for, poor recovery or her cycle's easy window)...
EASED_SETS_TOTAL = 12  # ...and in the whole session
# A session's estimated length (`estimate_strength_seconds`) must fit the minutes she picked: at most all of them,
# and at least this share of them unless the day is eased. shortcut: guessed figures; tune them after timing a
# real session.
STRENGTH_SECONDS_PER_REP = 4
STRENGTH_SETUP_S_PER_EXERCISE = 45
STRENGTH_MIN_FILL = 0.75
# The same figures for the strength coach (its request's `session_estimate`), so its sums match the check's.
STRENGTH_SESSION_ESTIMATE = {"setup_seconds_per_exercise": STRENGTH_SETUP_S_PER_EXERCISE,
                             "seconds_per_rep": STRENGTH_SECONDS_PER_REP, "min_share_unless_eased": STRENGTH_MIN_FILL}
# Working sets (docs/strength-research.md): warm-ups (bodyweight moves among the first WARM_UP_EXERCISES) and core work
# don't count. Every leg day, full body included, is light: lifting more than this the day before a run is what makes
# the run harder.
WARM_UP_EXERCISES = 2
LIGHT_LEG_SETS = 8  # leg working sets in a session, at EASED_SETS_PER_EXERCISE an exercise
LEG_SETS_PER_MUSCLE, UPPER_SETS_PER_MUSCLE = 4, 6  # a session
WORKING_SETS = {20: 8, 30: 12, 45: 18}  # a session, by its length in minutes
CORE_SETS = 4  # a session
LEG_REPS, UPPER_REPS = (5, 15), (6, 15)  # a weighted working set...
LIGHT_WEIGHT_KG, LIGHT_WEIGHT_REPS = 5, 20  # ...but up to this many under 5 kg, where one step is too big a jump
LEG_DAYS_A_WEEK = 2
CORE_MUSCLES = frozenset({"Abs", "Back Extensors"})
PULL_MUSCLES, PUSH_MUSCLES = frozenset({"Lats", "Traps", "Rear Delts"}), frozenset({"Pecs", "Front Delts"})
# Catalogue names no session may use: jumps add impact her running already gives (jumping jacks stay as a warm-up);
# bent-over rows load the lower back she needs for her runs; upright rows are linked with sore shoulders.
_BLOCKED_EXERCISES = re.compile(
    r"\b(?:jump(?!ing jack)|hop)(?:s|ing)?\b|bent[- ]?over.*\brows?\b|\bupright row", re.IGNORECASE)
# Moves the catalogue files under an upper-body or core muscle that work the legs too.
_LEG_MOVES = re.compile(r"\bsquat|\blunge|\bpush press|\bthruster", re.IGNORECASE)
# The catalogue's muscles an upper-body-and-core day may use: the upper-body and core names in her saved shortlist
# (checked on the live database, 4 Dec 2026). Every other one (Quads, Hamstrings, Glutes, Calves, Adductors,
# Full Body, or one Speediance adds later) counts as legs: cautious.
UPPER_CORE_MUSCLES = frozenset({"Abs", "Back Extensors", "Biceps", "Forearms", "Front Delts", "Lats", "Pecs",
                                "Rear Delts", "Side Delts", "Traps", "Triceps"})

_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool,
          "null": type(None)}


def valid_run_cap(value) -> bool:
    """Whether `value` is a run cap `plans.max_run_min` takes: a whole number in `RUN_CAP_MIN_RANGE` (not a bool)."""
    return isinstance(value, int) and not isinstance(value, bool) and \
        RUN_CAP_MIN_RANGE[0] <= value <= RUN_CAP_MIN_RANGE[1]


def check_shape(value, schema: dict, path: str = "reply") -> list[str]:
    """Problems with `value` against a structured-output schema (type, enum, required, additionalProperties,
    items, anyOf: the only features the planner schemas use)."""
    if "anyOf" in schema:
        options = [check_shape(value, option, path) for option in schema["anyOf"]]
        return [] if any(not problems for problems in options) else min(options, key=len)
    expected = schema.get("type")
    if expected and (not isinstance(value, _TYPES[expected])
                     or (expected in ("integer", "number") and isinstance(value, bool))):
        return [f"{path}: expected {expected}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} is not one of {', '.join(map(str, schema['enum']))}"]
    problems = []
    if expected == "object":
        properties = schema.get("properties", {})
        problems += [f"{path}.{name}: missing" for name in schema.get("required", []) if name not in value]
        if schema.get("additionalProperties") is False:
            problems += [f"{path}.{name}: not an allowed field" for name in value if name not in properties]
        for name, child in properties.items():
            if name in value:
                problems += check_shape(value[name], child, f"{path}.{name}")
    if expected == "array" and "items" in schema:
        for index, item in enumerate(value):
            problems += check_shape(item, schema["items"], f"{path}[{index}]")
    return problems


def _date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def run_seconds(workout: dict) -> int:
    """A planner workout's running seconds: its run steps only, walks left out."""
    return sum(block["repeat"] * sum(step["duration_s"] for step in block["steps"] if step["kind"] == "run")
               for block in workout["blocks"])


def _whole_minutes(seconds: float) -> int:
    """Seconds as whole minutes (`round_minutes`, as every minute in the situation is): each cap or planned value is
    compared with the reply's minutes rounded this way, never with its raw seconds."""
    return round_minutes(seconds / 60)


def _total_minutes(workout: dict) -> int:
    """A planner workout's minutes from its blocks, rounded as the saved run's `duration_min` is."""
    return _whole_minutes(block_seconds(workout["blocks"]))


def run_whole_minutes(workout: dict) -> int:
    """A planner workout's running minutes (`run_seconds`), rounded as the saved run's `run_min` is."""
    return _whole_minutes(run_seconds(workout))


def rise_limit(baseline: float, rise: tuple[float, int]) -> float:
    """The most minutes allowed after `baseline` minutes at `rise` (share, minutes): whichever allows more."""
    share, minutes = rise
    return max(baseline * (1 + share), baseline + minutes)


def weekly_rise_limit_s(baseline_s: float, progression: str) -> float:
    """The most running seconds a week may hold after `baseline_s` at `progression`'s weekly rise."""
    return rise_limit(baseline_s / 60, WEEKLY_RISE[progression]) * 60


def _rule_name(progression: str) -> str:
    """`progression`'s weekly rise (`WEEKLY_RISE`), as problem text names it."""
    share, minutes = WEEKLY_RISE[progression]
    return f"{share:.0%} or {minutes} min a week, whichever is more"


def _restart_limit(baseline_min: int, progression: str) -> float:
    """The most minutes a check-in's restart week may hold after this week's `baseline_min` (`RESTART_RISE`), with a
    minute for whole-minute rounding."""
    under_hour, otherwise = RESTART_RISE[progression]
    return baseline_min * (1 + (under_hour if baseline_min < 60 else otherwise)) + 1


def _restart_rule_name(progression: str) -> str:
    under_hour, otherwise = RESTART_RISE[progression]
    return f"the {otherwise:.0%} rule ({under_hour:.0%} while under 60 min a week)"


def _run_cap_problems(workouts: list[dict], cap: int | None) -> list[str]:
    """Runs whose minutes as saved (`_saved_minutes`, walks included) are over `cap`; none without a cap."""
    if cap is None:
        return []
    lengths = [(w["date"], _saved_minutes(w)) for w in workouts
               if w["session_type"] not in NON_RUN_SESSION_TYPES]
    return [f"{day}: {minutes} min; runs are at most {cap} min" for day, minutes in lengths if minutes > cap]


def _single_run_problems(workouts: list[dict], progression: str, longest_before: tuple[date, int] | None = None
                         ) -> list[str]:
    """Runs that grow too fast, in running minutes: each run (the goal run too) against the longest of the
    `LONGEST_RUN_DAYS` days before it, at most `SINGLE_RUN_RISE` past it, and at most one run past it in any
    `LONGER_RUN_GAP_DAYS` days. `longest_before` (date, running minutes) is a re-plan's starting point; without one the
    plan's first run is. Several runs on one date are another rule's problem."""
    done = [longest_before] if longest_before else []
    problems, last_longer = [], None
    runs = [(day, run_whole_minutes(w)) for w in workouts
            if w["session_type"] not in NON_RUN_SESSION_TYPES and (day := _date(w["date"]))]
    for day, minutes in sorted(runs):
        recent = [length for before, length in done if timedelta(0) < day - before <= timedelta(LONGEST_RUN_DAYS)]
        done.append((day, minutes))
        if not recent or minutes <= max(recent):
            continue
        longest, (share, step) = max(recent), SINGLE_RUN_RISE[progression]
        if minutes > rise_limit(longest, (share, step)):
            problems.append(f"{day}: {minutes} running min, after a longest of {longest} in the last "
                            f"{LONGEST_RUN_DAYS} days; a run goes at most {share:.0%} or {step} min past it, "
                            "whichever is more")
        if last_longer and day - last_longer < timedelta(LONGER_RUN_GAP_DAYS):
            problems.append(f"{day}: {minutes} running min, a new longest run within {LONGER_RUN_GAP_DAYS} days of the "
                            f"one on {last_longer}; at most one in any {LONGER_RUN_GAP_DAYS} days")
        last_longer = day
    return problems


def _deload_problems(workouts: list[dict], weeks: list[dict], run_s: dict, baselines: dict, last_week: int,
                     progression: str, this_week: dict | None) -> list[str]:
    """Deload weeks that are missing or not easier: at most `DELOAD_EVERY` - 1 full weeks in a row before the goal week
    (`last_week`), and each deload week at most `DELOAD_SHARE` of the last full week's running minutes (`baselines`) and
    longest run, with no interval or fartlek session. A minute allowed for rounding. Weeks from `baselines`' first."""
    deload = {week["week"]: week["deload"] for week in weeks}
    first = min(baselines, default=last_week)
    longest = defaultdict(int)
    if this_week is not None:
        longest[first - 1] = this_week["longest_run_run_min"]
    for workout in workouts:
        if workout["session_type"] not in NON_RUN_SESSION_TYPES:
            longest[workout["week"]] = max(longest[workout["week"]], run_whole_minutes(workout))
    longest_baselines = rebound_baselines(longest, last_week, deload, first)
    hard_weeks = {w["week"] for w in workouts if w["session_type"] in HARD_SESSION_TYPES}
    problems, full_weeks = [], 0
    for week in range(min(deload, default=last_week), last_week):
        full_weeks = 0 if deload.get(week) else full_weeks + 1
        if full_weeks == DELOAD_EVERY[progression]:
            problems.append(f"week {week}: {full_weeks} weeks in a row without a deload; at least one in "
                            f"every {DELOAD_EVERY[progression]}")
    for week in (week for week in baselines if deload.get(week)):
        if run_s[week] > baselines[week] * DELOAD_SHARE + 60:
            problems.append(f"week {week}: a deload of {run_s[week] // 60} run min after {baselines[week] // 60}; at "
                            f"most {DELOAD_SHARE:.0%} of it")
        if longest[week] > longest_baselines[week] * DELOAD_SHARE + 1:
            problems.append(f"week {week}: a deload's longest run is {longest[week]} running min after "
                            f"{longest_baselines[week]}; at most {DELOAD_SHARE:.0%} of it")
        if week in hard_weeks:
            problems.append(f"week {week}: an interval or fartlek session in a deload week")
    return problems


def _back_to_back_problems(workouts: list[dict], run_days: int, short_week1: bool) -> list[str]:
    """Two run days in a row in a new plan with few enough runs a week to rest between them
    (`MAX_RUN_DAYS_NEVER_BACK_TO_BACK`). A short week 1 is left out: its few days may not leave the room."""
    if run_days > MAX_RUN_DAYS_NEVER_BACK_TO_BACK:
        return []
    run_dates = _run_dates([w for w in workouts if not (short_week1 and w["week"] == 1)])
    return [f"{day}: run days two days in a row; with {run_days} runs a week, rest or strength between them"
            for day in sorted(run_dates) if day + timedelta(days=1) in run_dates]


def rebound_baselines(by_week: dict, last_week: int, deload: dict, from_week: int = 2) -> dict[int, int]:
    """Each week's baseline from `from_week` (default week 2) to `last_week`: the larger of last week's value and the
    last non-deload week's, so the week after a deload may rebound. The week before `from_week` is the first
    baseline."""
    baselines, last_full = {}, 0
    for week in range(from_week, last_week + 1):
        if not deload.get(week - 1):
            last_full = by_week[week - 1]
        baselines[week] = max(by_week[week - 1], last_full)
    return baselines


def _full_week_baseline(workouts: list[dict], run_days: int) -> int:
    """`full_week_minutes` of a new plan's week 1 running minutes, in seconds."""
    runs = [run_whole_minutes(w) for w in workouts if w["week"] == 1 and w["session_type"] not in NON_RUN_SESSION_TYPES]
    return full_week_minutes(runs, run_days) * 60


def _weekly_volume_problems(workouts: list[dict], weeks: list[dict], last_week: int, progression: str,
                            from_week: int = 2, this_week: dict | None = None,
                            short_week1_run_days: int | None = None) -> list[str]:
    """Each week's running minutes from `from_week` to `last_week` against `progression`'s weekly rise (`WEEKLY_RISE`),
    each run against the longest one before it (`_single_run_problems`) and the deload weeks (`_deload_problems`). A
    re-plan's `this_week` (the situation's: week_total_run_min, longest_run_run_min, `ends` the day before the re-plan;
    the plan's current week, with no deload rebound) is its first baseline. A new plan starting mid-week
    (`short_week1_run_days`: the plan's run days) measures week 2 from its short week 1 as a full week
    (`_full_week_baseline`)."""
    run_s = defaultdict(int)  # whole minutes per run, then added (as `planned_workouts.week_level`), in seconds
    if this_week is not None:
        run_s[from_week - 1] = this_week["week_total_run_min"] * 60
    for workout in workouts:
        run_s[workout["week"]] += run_whole_minutes(workout) * 60
    deload = {week["week"]: week["deload"] for week in weeks}
    baselines = rebound_baselines(run_s, last_week, deload, from_week)
    if short_week1_run_days and 2 in baselines:
        baselines[2] = max(baselines[2], _full_week_baseline(workouts, short_week1_run_days))
    problems = [f"week {week}: {run_s[week] // 60} run min after {baseline // 60}; over "
                f"{_rule_name(progression)}"
                for week, baseline in baselines.items()
                if run_s[week] > weekly_rise_limit_s(baseline, progression) + 60]  # a minute for rounding
    longest_before = this_week and (this_week["ends"], this_week["longest_run_run_min"])
    return (problems + _single_run_problems(workouts, progression, longest_before)
            + _deload_problems(workouts, weeks, run_s, baselines, last_week, progression, this_week))


def _run_dates(workouts: list[dict]) -> set[date]:
    return {_date(w["date"]) for w in workouts if w["session_type"] not in NON_RUN_SESSION_TYPES} - {None}


_UPPER_CORE_WORDS = re.compile(r"\b(?:upper|core)\b", re.IGNORECASE)  # whole words: "Score" isn't core
_FULL_BODY = re.compile(r"full.body", re.IGNORECASE)  # `strength_days.strength_kind_sql` is the same test


def strength_kind(title: str) -> str:
    """What a strength title says the session works: "full_body" (also when it names the core), "upper_core" when it has
    the word "upper" or "core", else "legs"."""
    if _FULL_BODY.search(title):
        return "full_body"
    return "upper_core" if _UPPER_CORE_WORDS.search(title) else "legs"


def strength_focus(title: str) -> str:
    """A strength day's focus as the week's rules (and `workouts.session_type`) see it: "upper_core", or "legs" for any
    day that works the legs, a full-body one included."""
    return "upper_core" if strength_kind(title) == "upper_core" else "legs"


def leg_day_kinds(strength_goal: str, leg_days: int, upper_core_days: int) -> list[str]:
    """What each of a week's `leg_days` trains, in date order, next to its `upper_core_days` (as `strength_plan.md`
    says): a week without an upper-body day gets its upper body from full-body days."""
    if upper_core_days:
        return ["legs"] if leg_days == 1 else ["full_body", "legs"][:leg_days]
    return ["full_body", "full_body" if strength_goal == "tone" else "legs"][:leg_days]


def run_allowed_beside_leg_day(session_type) -> bool:
    """Whether a run of `session_type` is easy enough for the day after a light leg day: an easy run (with strides too)
    or walk-run. Hard and long runs and a kind the rules don't know (or none) aren't (cautious)."""
    return session_type in LEG_DAY_NEIGHBOUR_RUN_TYPES


def _eased_set_problems(exercises: list[dict]) -> list[str]:
    """An eased session's set caps: at most `EASED_SETS_PER_EXERCISE` an exercise and `EASED_SETS_TOTAL` in all."""
    problems = []
    if any(len(exercise["sets"]) > EASED_SETS_PER_EXERCISE for exercise in exercises):
        problems.append(f"an eased day: at most {EASED_SETS_PER_EXERCISE} sets per exercise")
    total = sum(len(exercise["sets"]) for exercise in exercises)
    if total > EASED_SETS_TOTAL:
        problems.append(f"an eased day: {total} sets; at most {EASED_SETS_TOTAL} in all")
    return problems


def is_light_leg_workout(steps_json: str | None) -> bool:
    """Whether a leg day's GM2 workout (`steps_json`, speediance-cli's plan format) is light: at most
    `EASED_SETS_PER_EXERCISE` sets an exercise. Its leg sets in all are checked when it's written (a saved workout
    doesn't name the muscles), so one saved before that check counts as light on its sets an exercise alone. None (not written yet) is light, as every leg workout is written light; an
    unreadable one isn't (cautious)."""
    if steps_json is None:
        return True
    try:
        return all(len(exercise["sets"]) <= EASED_SETS_PER_EXERCISE
                   for exercise in json.loads(steps_json)["exercises"])
    except (ValueError, TypeError, KeyError):
        return False


def strength_rule_item(day: str, title: str, steps_json: str | None) -> dict:
    """A saved strength day as a week rules' item (`{date, session_type, title, light}`): a leg day's title says so
    (`strength_focus`), and `light` is True for an upper/core day or a light leg workout (`is_light_leg_workout`)."""
    return {"date": day, "session_type": "strength", "title": title,
            "light": strength_focus(title) != "legs" or is_light_leg_workout(steps_json)}


def _leg_day_problems(workouts: list[dict]) -> list[tuple[str, str]]:
    """(leg day's date, problem) for leg strength (a full-body day too) beside a run it can't have. A leg day that isn't
    light (`light` True: an item without it counts as full size) can't have a run the day before or after. A light one
    can have an easy run the day after (`run_allowed_beside_leg_day`), and the day before any run it knows, a hard or
    long one only when no run follows the leg day. And for each leg day past the first with a run the day after in a
    Mon-Sun plan week (at most one a week; `fixed` days count first, so the problem lands on one that can change)."""
    runs = defaultdict(list)
    for workout in workouts:
        if workout["session_type"] not in NON_RUN_SESSION_TYPES and (day := _date(workout["date"])):
            runs[day].append(workout["session_type"])
    problems, run_follows = [], defaultdict(list)
    for workout in workouts:
        if workout["session_type"] != "strength" or strength_focus(workout["title"]) == "upper_core":
            continue
        day = _date(workout["date"])
        if day is None:
            continue
        before, after = day - timedelta(days=1), day + timedelta(days=1)
        light, rest_follows = workout.get("light") is True, not runs.get(after)

        def allowed(run_day: date, kind) -> bool:
            return light and (run_allowed_beside_leg_day(kind)
                              or (run_day == before and rest_follows and kind in TIRING_RUN_TYPES))

        # One problem per run beside it, so a second run beside a leg day that already had one is a new problem.
        problems += [(workout["date"], f"{workout['date']}: leg strength next to a run day ({run_day}): {kind}; only a "
                      "light leg day may have a run beside it: an easy run or walk-run, or a hard or long run the day "
                      "before when no run follows. Make it upper body and core (say so in its title) or move it")
                     for run_day in (before, after) for kind in runs.get(run_day, []) if not allowed(run_day, kind)]
        if not rest_follows:  # a day that can't change (`fixed`: sent to the GM2) keeps the week's one place first
            run_follows[plan_monday(day)].append((workout.get("fixed") is not True, workout["date"], after))
    problems += [(day, f"{day}: a second leg day with a run the day after ({after}) in its week; at most one a week")
                 for days in run_follows.values() for _, day, after in sorted(days)[1:]]
    return problems


def _leg_spacing_problems(workouts: list[dict]) -> list[str]:
    """Leg days (full body included) two days in a row, and more than `LEG_DAYS_A_WEEK` in a Mon-Sun plan week."""
    days = {_date(w["date"]) for w in workouts
            if w["session_type"] == "strength" and strength_focus(w["title"]) == "legs"} - {None}
    weeks = Counter(plan_monday(day) for day in days)
    return ([f"{day}: leg days two days in a row; leave a day between" for day in sorted(days)
             if day - timedelta(days=1) in days]
            + [f"week of {monday}: {count} leg days; at most {LEG_DAYS_A_WEEK}"
               for monday, count in sorted(weeks.items()) if count > LEG_DAYS_A_WEEK])


def _missing_leg_day_problems(workouts: list[dict], held: list[dict], last_week: int) -> list[str]:
    """Each plan week before the last (its goal run wants fresh legs) whose strength days are all upper body and core
    though one of them could be a light leg day as the week stands."""
    strength = [w for w in workouts if w["session_type"] == "strength"]
    weeks_with_legs = {w["week"] for w in strength if strength_focus(w["title"]) == "legs"}
    everything = workouts + held

    def leg_problems() -> set[str]:
        return set(_strength_next_to_run_problems(everything) + _leg_spacing_problems(everything))

    before = leg_problems()
    problems, seen = [], set()
    for workout in strength:
        week = workout["week"]
        if week in weeks_with_legs or week in seen or week >= last_week:
            continue
        index = next(i for i, w in enumerate(everything) if w is workout)
        everything[index] = dict(workout, title="Leg strength", light=True)
        if leg_problems() - before:
            everything[index] = workout
        else:  # it stays a leg day for the weeks after, so following every problem together never breaks the rules
            seen.add(week)
            problems.append(f"week {week}: no leg day, though {workout['date']}'s strength day has room for one; make "
                            "it a leg or full-body day (say so in its title)")
    return problems


def _strength_next_to_run_problems(workouts: list[dict]) -> list[str]:
    return [problem for _, problem in _leg_day_problems(workouts)]


def _new_leg_day_problems(workouts: list[dict], held: list[dict]) -> list[str]:
    """`_strength_next_to_run_problems` that `workouts` cause among what's `held` already (strength days and runs the
    reply can't change): a break `held` has on its own isn't the reply's to fix."""
    return [problem for problem in _strength_next_to_run_problems(workouts + held)
            if problem not in _strength_next_to_run_problems(held)]


def leg_days_newly_broken(before: list[dict], after: list[dict]) -> set[str]:
    """The dates (ISO) of leg days among `after` (the week rules' items) with a leg-day problem `before` didn't have:
    a run on their day, or `_leg_day_problems` (one per run beside it, so a run added on the other side of a leg day
    that already broke the rule is still new trouble)."""
    def problems(workouts: list[dict]) -> set[tuple[str, str]]:
        run_dates = {w["date"] for w in workouts if w["session_type"] not in NON_RUN_SESSION_TYPES}
        on_a_run = {(w["date"], "run on its day") for w in workouts if w["session_type"] == "strength"
                    and w["date"] in run_dates and strength_focus(w["title"]) == "legs"}
        return on_a_run | set(_leg_day_problems(workouts))
    return {day for day, _ in problems(after) - problems(before)}


def _one_per_date_problems(workouts: list[dict]) -> list[str]:
    # One problem per workout past the first, so another workout on a date that already had two is a new problem
    # and taking one away never is.
    dates = Counter(w["date"] for w in workouts if _date(w["date"]))
    return [f"{day}: more than one workout on one date (at least {n}); at most one"
            for day, count in dates.items() for n in range(2, count + 1)]


def _week_finder(items: list[dict], plan_start: str | None = None):
    """A function giving the plan weeks a date could fall in. With the plan's start date, exactly its week.
    Without it (the preview's example nights), worked out from the coming week's dated, numbered items: each
    pins the plan's start to a 7-day range, and their overlap holds the start. One week when the overlap
    settles it, two when the date sits near a boundary it doesn't, none when the items don't agree."""
    start = _date(plan_start)
    if start is not None:
        return lambda day: {plan_week(start, day)}
    lo, hi = date.min, date.max
    for item in items:
        day = _date(item["date"])
        if day is None:
            continue
        latest = day - timedelta(weeks=item["week"] - 1)
        lo, hi = max(lo, latest - timedelta(days=6)), min(hi, latest)
    if lo > hi or hi == date.max:
        return lambda day: set()
    # The start lies in at most 7 days, so the earliest and latest possible starts cover every possible week.
    return lambda day: {plan_week(hi, day), plan_week(lo, day)}


def _watch_steps_problems(workouts: list[dict]) -> list[str]:
    """Runs whose blocks make no watch steps: the calendar sync would skip them, so they'd never reach COROS."""
    problems = []
    for workout in workouts:
        if workout["session_type"] == "strength":
            continue
        blocks = workout["blocks"]
        if not blocks or any(block["repeat"] < 1 or not block["steps"] for block in blocks) or any(
                step["duration_s"] <= 0 for block in blocks for step in block["steps"]):
            problems.append(f"{workout['date']}: a run needs blocks, each repeated at least once with steps "
                            "of more than 0 seconds")
    return problems


def _hard_session_problems(workouts: list[dict]) -> list[str]:
    # One problem per session past the first, so a hard session added to a week that already had two is a new problem
    # (moving one inside that week isn't, and taking one away never is).
    hard = Counter(w["week"] for w in workouts if w["session_type"] in HARD_SESSION_TYPES)
    return [f"week {week}: more than one interval/fartlek session (at least {n}); at most one a week"
            for week, count in sorted(hard.items()) for n in range(2, count + 1)]


def _three_runs_in_a_row_problems(workouts: list[dict]) -> list[str]:
    run_dates = _run_dates(workouts)
    return [f"{day}: three run days in a row ({day}, {day + timedelta(days=1)}, {day + timedelta(days=2)}); at most two"
            for day in sorted(run_dates)
            if {day + timedelta(days=n) for n in range(1, RULE_REACH_DAYS + 1)} <= run_dates]


def _weekly_split_problems(week: str, workouts: list[dict], run_days: int, strength_days: int,
                           full: bool) -> list[str]:
    """`week`'s run and strength days against the split: exactly `run_days` runs (at most, in a part week) and
    at most `strength_days` strength days. Cross training counts as one of those strength days, so rest days
    are never fewer than the split leaves."""
    kinds = Counter(w["session_type"] for w in workouts)
    runs = sum(count for kind, count in kinds.items() if kind not in NON_RUN_SESSION_TYPES)
    problems = []
    if runs > run_days or (full and runs < run_days):
        problems.append(f"{week}: {runs} run days; the plan has {run_days}")
    if kinds["strength"] > strength_days:
        problems.append(f"{week}: {kinds['strength']} strength days; at most {strength_days}")
    elif kinds["strength"] + kinds["cross_training"] > strength_days:
        problems.append(f"{week}: {kinds['strength'] + kinds['cross_training']} strength or cross-training days; "
                        f"at most {strength_days}, the rest are rest days")
    return problems


def _plan_weeks_problems(workouts: list[dict], weeks: list[dict], *, start: date, first_day: date, last_day: date,
                         first_week: int, split: dict, extra_split_items: list[dict] = (),
                         week1_split: dict | None = None) -> list[str]:
    """The week rules a new plan and a pace change share: weeks numbered `first_week` to `last_day`'s plan week, each
    workout dated from `first_day` to `last_day` in its own plan week, in date order, and each week's split
    (`split`: run_days, strength_days; a part week at the end needn't hold every run). A new plan starting mid-week
    holds its short week 1 to `week1_split` (`weekly_split.first_week_split`, worked out from its first day, never
    the goal's stored copy, which is only for the prompt) instead, exactly its runs.
    `extra_split_items` (dated, with a session type) count toward their own week's split."""
    last_week = plan_week(start, last_day)
    problems = []
    if [week["week"] for week in weeks] != list(range(first_week, last_week + 1)):
        problems.append(f"weeks must be numbered {first_week} to {last_week}, in order")
    dates = [_date(w["date"]) for w in workouts]
    for workout, day in zip(workouts, dates):
        if day is None:
            problems.append(f"{workout['date']!r}: not a YYYY-MM-DD date")
        elif not first_day <= day <= last_day:
            problems.append(f"{workout['date']}: outside the weeks to plan ({first_day} to {last_day})")
        elif workout["week"] != plan_week(start, day):
            problems.append(f"{workout['date']}: is in week {plan_week(start, day)}, not week {workout['week']}")
    known = [day for day in dates if day]
    if known != sorted(known):
        problems.append("workouts must be in date order")
    for week in range(first_week, last_week + 1):
        full = start + timedelta(weeks=week, days=-1) <= last_day
        items = [w for w in workouts if w["week"] == week]
        items += [item for item in extra_split_items if plan_week(start, _date(item["date"])) == week]
        week_split = _split_for_week(week, split, week1_split)
        problems += _weekly_split_problems(f"week {week}", items, week_split["run_days"], week_split["strength_days"],
                                           full)
    return problems


def _split_for_week(week: int, split, week1_split):
    """The split plan week `week` is held to: `week1_split` (a mid-week start's short week 1; a Monday start's is
    `split`) for week 1 when given, else `split`."""
    return week1_split if week == 1 and week1_split else split


def _first_week_split_dict(split: dict, first_day: date) -> dict:
    """`weekly_split.first_week_split` for a {run_days, strength_days} split, as the same kind of dict."""
    return asdict(first_week_split(WeeklySplit(split["run_days"], split["strength_days"]), first_day))


def goal_first_day(goal: dict) -> str:
    """A new plan's goal's first day (ISO). A goal saved before a start day could be picked has none: its
    `start_date`, week 1's Monday."""
    return goal.get("first_day", goal["start_date"])


def check_new_plan(reply, goal: dict) -> list[str]:
    """Problems with a new plan for `goal`: its shape, then dates, weeks, the weekly split, hard sessions,
    leg strength, the run cap (`goal.max_run_min`, when set), rest between runs (`_back_to_back_problems`) and
    `goal.progression`'s limits on the week, the single run and deload weeks (`_weekly_volume_problems`).
    Her runs and strength days just before the start (`goal.held_before_start`, when given) count for three run days in a row and leg strength next to a run."""
    return [problem for problems in new_plan_problems_by_rule(reply, goal).values() for problem in problems]


def new_plan_problems_by_rule(reply, goal: dict) -> dict[str, list[str]]:
    """`check_new_plan`'s problems by rule, in its order. The keys are fixed labels, safe to log (a problem's own
    text quotes minutes and dates); a rule with no problems has an empty list."""
    shape = check_shape(reply, NEW_PLAN_JSON_SCHEMA)
    if shape:
        return {"shape": shape}
    start, target, weeks_total = _date(goal["start_date"]), _date(goal["target_date"]), goal["weeks_total"]
    first_day = _date(goal_first_day(goal))
    short_week1 = first_day > start
    workouts = reply["workouts"]
    # Held days pair only with the plan's days: a held leg day next to a held run is no problem of this plan.
    held = goal.get("held_before_start", [])
    held_runs = [w for w in held if w["session_type"] != "strength"]
    held_strength = [w for w in held if w["session_type"] == "strength"]
    plan_runs = [w for w in workouts if w["session_type"] != "strength"]
    split = {"run_days": goal["run_days"], "strength_days": goal["strength_days"]}
    # The reply's leg days are written light (`strength_generation`), once the plan is saved.
    as_light = [dict(w, light=True) if w["session_type"] == "strength" else w for w in workouts]
    return {
        "weeks_total": [f"weeks_total is {reply['weeks_total']}; the goal has {weeks_total} weeks"]
        if reply["weeks_total"] != weeks_total else [],
        "plan_weeks": _plan_weeks_problems(workouts, reply["weeks"], start=start, first_day=first_day,
                                           last_day=target, first_week=1,
                                           split=split, week1_split=_first_week_split_dict(split, first_day)),
        "one_per_date": _one_per_date_problems(workouts),
        "three_runs_in_a_row": _three_runs_in_a_row_problems(workouts + held_runs),
        "back_to_back_runs": _back_to_back_problems(workouts, goal["run_days"], short_week1),
        "watch_steps": _watch_steps_problems(workouts),
        "hard_sessions": _hard_session_problems(workouts),
        "strength_next_to_run": _strength_next_to_run_problems(as_light + held_runs)
        + _strength_next_to_run_problems(plan_runs + held_strength),
        "leg_days": _leg_spacing_problems(workouts + held_strength)
        + _missing_leg_day_problems(as_light, held, weeks_total),
        "run_cap": _run_cap_problems(workouts, goal.get("max_run_min")),
        "weekly_volume": _weekly_volume_problems(workouts, reply["weeks"], weeks_total,
                                                 goal.get("progression", DEFAULT_PROGRESSION),
                                                 short_week1_run_days=goal["run_days"] if short_week1 else None),
    }


def _saved_minutes(workout: dict) -> int:
    """The run's minutes as saved: the saved run takes its length from the blocks, so a short `duration_min` can't
    hide longer blocks."""
    return max(workout["duration_min"], _total_minutes(workout))


def _week_after(changes: list[dict], upcoming: dict, movable_today: dict | None = None) -> tuple[dict, set]:
    """The coming week by workout id once `changes` apply (removes dropped, moves on their new date, adds and
    modifies as their new workout, at their saved length and running minutes), and the ids of today's missed or
    skipped workouts (`movable_today`) moved in."""
    after = {workout_id: dict(item) for workout_id, item in upcoming.items()}
    moved_from_today = set()
    for index, change in enumerate(changes):
        action, workout_id, workout = change["action"], change["workout_id"], change["workout"]
        if action == "remove":
            after.pop(workout_id, None)
        elif action == "move" and workout_id in after:
            after[workout_id]["date"] = change["date"]
        elif action == "move" and movable_today and workout_id in movable_today:
            after[workout_id] = dict(movable_today[workout_id], date=change["date"])
            moved_from_today.add(workout_id)
        elif action != "move" and workout is not None:
            after[workout_id or f"new-{index}"] = dict(workout, duration_min=_saved_minutes(workout),
                                                       run_min=run_whole_minutes(workout))
    return after, moved_from_today


# The minutes a coach-change rule limits: total minutes and running minutes, each with its problem's unit.
_MINUTE_KEYS = {"duration_min": "min", "run_min": "running min"}


def _added_time_problems(weeks: list[tuple[str, int, int]], key: str, progression: str) -> list[str]:
    """Each plan week a change touches, as (name, `key` minutes planned, after), against the added-time rule:
    Per plan week, a change never makes the week's planned running time larger than it was planned, except that
    today's missed or skipped run may move to another day in its own plan week (its minutes were already that
    week's). Moving it into a later plan week counts as added time for that week.
    A minute allowed for rounding."""
    # The plan already rises at its progression's rate, so a change adds nothing on top.
    return [f"{name}: {after} {_MINUTE_KEYS[key]} after {before} planned; a change never adds running time to a "
            f"plan week; the plan already rises by up to {_rule_name(progression)}"
            for name, before, after in weeks if after > before + 1]


def _situation_progression(situation: dict) -> tuple[str, int | None]:
    """The plan's progression and run cap from the coach's data (`build_situation`); balanced, no cap without them."""
    progression = situation.get("progression") or {}
    return progression.get("name", DEFAULT_PROGRESSION), progression.get("max_run_min")


def _longer_than_week_problems(changes: list[dict], before: list[dict], originals: dict, week_of) -> list[str]:
    """A habit plan's coach never makes a run longer than its plan week's longest: each added or modified run's
    saved and running minutes against the longest run (by the same key) of every plan week its date could fall in,
    from `before` (the runs before the change, held ones included). A moved run keeps its length (`originals`: the
    coming week's and today's movable runs by id), so it counts only in the plan weeks it moves into. A week with no
    known run lengths has no baseline: the added-time rule already holds it."""
    longest = defaultdict(lambda: dict.fromkeys(_MINUTE_KEYS, None))
    for item in before:
        if item["session_type"] in NON_RUN_SESSION_TYPES or item.get("week") is None:
            continue
        for key in _MINUTE_KEYS:
            if item.get(key) is not None:
                longest[item["week"]][key] = max(longest[item["week"]][key] or 0, item[key])

    def weeks(item: dict) -> set:
        day = _date(item["date"])
        return (week_of(day) if day else set()) or {item.get("week")}

    problems = []
    for index, change in enumerate(changes):
        workout, original = change["workout"], originals.get(change["workout_id"])
        if change["action"] in ("add", "modify") and workout is not None:
            run = dict(workout, duration_min=_saved_minutes(workout), run_min=run_whole_minutes(workout))
            landing = weeks(run)
        elif change["action"] == "move" and original is not None:
            run = dict(original, date=change["date"])
            landing = weeks(run) - weeks(original)
        else:
            continue
        if run["session_type"] in NON_RUN_SESSION_TYPES:
            continue
        for week in sorted(landing, key=str):
            for key in _MINUTE_KEYS:
                cap = longest[week][key]
                if cap is not None and run[key] > cap:
                    problems.append(f"change {index + 1} ({change['action']} {change['workout_id'] or 'new'}): "
                                    f"{run[key]} {_MINUTE_KEYS[key]}, longer than plan week {week}'s longest run "
                                    f"({cap}); on a habit plan a change never makes a run longer")
    return problems


def _movable_today(situation: dict) -> dict:
    """Today's missed or skipped workouts by id: the only ones from today a move may take."""
    return {o["workout_id"]: o for o in situation["today_outcomes"] if o["status"] in ("missed", "skipped")}


def check_adjustment(reply, situation: dict, goal_shift_days: int = 0) -> list[str]:
    """Problems with tonight's adjustment for `situation`: its shape, each change against the coming week (or
    today's missed or skipped workouts, for a move; never onto a date she skipped), then the week after the changes (one workout a date, saved strength days included; hard sessions,
    the weekly split per plan week, three runs in a row, leg strength, no added running time per plan week (`_added_time_problems`); no added or changed run over the plan's run cap (`progression.max_run_min`), and on a habit plan none longer than its plan week's longest (`_longer_than_week_problems`); easy-only up to tonight's plain-code
    `eased_until` (a skip's or a long break's ease); with poor recovery or around her period (`recovery.easy_days`, `cycle.easy_days`, the cycle window
    checked unless poor recovery holds as many days; not on a check-in), nothing added or harder and no hard session or benchmark left
    in the next `easy_days`; no new title naming her cycle). Today's
    done workouts, this plan week so far and the rest of a plan week past the coming 7 days count too. With a
    check-in's `goal_shift_days`, `_restart_problems` checks the minutes instead, as the shift moves runs away."""
    problems = check_shape(reply, ADJUSTMENT_JSON_SCHEMA)
    if problems:
        return problems
    changes, today = reply["changes"], situation["today"]
    if reply["no_change"] != (not changes):
        problems.append("no_change must be true exactly when changes is empty")
    upcoming = {item["workout_id"]: item for item in situation["upcoming"]}
    movable_today = _movable_today(situation)
    # Never the skip's reason in a problem: problems go into retry prompts and error output.
    skipped_dates = ({o["date"] for o in situation["today_outcomes"] if o["status"] == "skipped"}
                     | {run["date"] for run in situation["skipped_runs"]})
    done_today = [o for o in situation["today_outcomes"] if o["status"] == "done"]
    first, last = _date(today) + timedelta(days=1), _date(today) + timedelta(days=7)
    # A plan starting mid-week: its week 1's days before the first day aren't hers (older data: none).
    plan_first_day = _date(situation.get("plan_first_day"))
    if situation.get("eased_until"):  # tonight's plain-code ease, which may end after the coming 7 days
        last = max(last, _date(situation["eased_until"]))
    ids = Counter(c["workout_id"] for c in changes if c["workout_id"])
    problems += [f"{workout_id}: changed more than once" for workout_id, count in ids.items() if count > 1]

    applied = []  # the changes that name a workout they may change, in order
    for index, change in enumerate(changes):
        action, workout_id, workout = change["action"], change["workout_id"], change["workout"]
        where = f"change {index + 1} ({action} {workout_id or 'new'})"
        day = _date(change["date"])
        if day is None or not first <= day <= last:
            problems.append(f"{where}: date {change['date']!r} must be from {first} to {last}")
        elif plan_first_day and day < plan_first_day:
            problems.append(f"{where}: {change['date']} is before the plan's first day {plan_first_day}")
        if action == "add":
            if workout_id or change["from_date"]:
                problems.append(f"{where}: an add has an empty workout_id and from_date")
        elif workout_id in upcoming:
            if change["from_date"] != upcoming[workout_id]["date"]:
                problems.append(f"{where}: from_date must be its current date {upcoming[workout_id]['date']}")
        elif any(o["workout_id"] == workout_id for o in done_today):
            problems.append(f"{where}: only a missed or skipped workout from today can be moved")
            continue
        elif not (action == "move" and workout_id in movable_today and change["from_date"] == today):
            problems.append(f"{where}: not a workout in the coming week (or today's missed or skipped one, for a move)")
            continue
        # Only a run put onto a skipped date (an add, or a move or modify to a new date): a run a resume already
        # shifted there may still be eased or removed in place.
        if change["date"] != change["from_date"] and change["date"] in skipped_dates:
            problems.append(f"{where}: {change['date']} was skipped; leave it free")
        if action in ("move", "remove") and workout is not None:
            problems.append(f"{where}: workout must be null for a {action}")
        if action in ("add", "modify"):
            if workout is None:
                problems.append(f"{where}: an {action} needs the new workout")
            elif workout["date"] != change["date"]:
                problems.append(f"{where}: workout date {workout['date']} isn't the change date {change['date']}")
            if workout is not None and workout["session_type"] == "strength":
                problems.append(f"{where}: strength sessions can't be added yet")  # workouts.type has no strength
        if action == "remove" and change["date"] != change["from_date"]:
            problems.append(f"{where}: a remove's date must be its from_date")

        applied.append(change)
    # An added or changed run with no watch steps would be saved, never reach the watch, then be called missed.
    problems += _watch_steps_problems([c["workout"] for c in applied
                                       if c["action"] in ("add", "modify") and c["workout"] is not None])
    after, moved_from_today = _week_after(applied, upcoming, movable_today)

    # Only problems the changes cause: a coming week that already broke a rule doesn't block every night.
    # Workouts already held (this plan week so far, today's done ones) count in both views.
    before_items = list(upcoming.values())
    week_of = _week_finder(before_items, situation.get("plan_start_date"))
    held = list(situation.get("week_so_far", []))
    held += [dict(o, week=week) for o in done_today for week in sorted(week_of(_date(today)))]
    # Runs she did today from another app's entry (Runna) are run days too.
    held += [{"date": run["date"], "session_type": "run", "week": week}
             for run in situation.get("unplanned_runs", []) for week in sorted(week_of(_date(run["date"]))) or [None]]
    # The rest of a plan week past the coming 7 days, so a run moved into next week counts against all of it.
    held += list(situation.get("later_in_plan_week", []))
    # Her saved strength days: they count for the split, and a run never lands next to a leg day.
    held += list(situation.get("strength_days", []))
    split = situation["weekly_split"]
    week_splits = {}  # a short week 1 holds its scaled split (`first_week_split`; a Monday start's is `split`)
    if plan_first_day:
        week_splits[1] = _first_week_split_dict(split, plan_first_day)

    def week_view(items: dict) -> list[dict]:
        # A moved or new workout counts in every plan week its date could fall in: when the coming week can't
        # tell which, the cap holds for both. Unknown (no weeks) keeps the workout's own week.
        view = list(held)
        for workout_id, item in items.items():
            day = _date(item["date"])
            weeks = week_of(day) if day and item != upcoming.get(workout_id) else set()
            view += [dict(item, week=week) for week in sorted(weeks)] or [item]
        return view

    def split_problems(view: list[dict]) -> list[str]:
        # One entry per date and kind: a done planned run and a done one-off on one day are one run day.
        days = defaultdict(dict)
        for workout in view:
            if workout.get("week") is not None:
                key = (workout["date"], workout["session_type"] not in NON_RUN_SESSION_TYPES)
                days[workout["week"]].setdefault(key, workout)
        problems = []
        for week, workouts in sorted(days.items()):
            week_split = week_splits.get(week, split)
            problems += _weekly_split_problems(f"week {week}", list(workouts.values()), week_split["run_days"],
                                               week_split["strength_days"], full=False)
        return problems

    def week_problems(items: dict) -> list[str]:
        workouts, view = list(items.values()), week_view(items)
        return (_one_per_date_problems(workouts + situation.get("strength_days", [])) + _hard_session_problems(view) + split_problems(view)
                + _three_runs_in_a_row_problems(workouts + held) + _strength_next_to_run_problems(workouts + held))

    before_problems = week_problems(upcoming)
    problems += [problem for problem in week_problems(after) if problem not in before_problems]
    progression, cap = _situation_progression(situation)
    changed = [c["workout"] for c in applied if c["action"] in ("add", "modify") and c["workout"] is not None]
    problems += _run_cap_problems(changed, cap)
    if progression == "habit":
        problems += _longer_than_week_problems(applied, before_items + held + list(movable_today.values()),
                                               {**upcoming, **movable_today}, week_of)
    if not goal_shift_days:
        problems += [problem for key in _MINUTE_KEYS for problem in _added_time_problems(
            _plan_week_minutes(upcoming, after, moved_from_today, movable_today, week_of, key), key, progression)]
    if situation.get("eased_until"):  # never undo tonight's plain-code ease; neutral wording, never the reason
        easy_until = _date(situation["eased_until"]) + timedelta(days=1)
        problems += _easy_only_problems(applied, upcoming, after, "in the eased days", easy_until.isoformat())
    recovery = situation.get("recovery") or {}
    # Not on a check-in: its own injury and restart checks hold the runs its goal shift moves away.
    if recovery.get("poor") and "check_in" not in situation:
        easy_until = _date(today) + timedelta(days=recovery["easy_days"] + 1)
        problems += _easy_only_problems(applied, upcoming, after, "with poor recovery", easy_until.isoformat())
    # Around her period (`cycle.easy_days`), the same easy-only days, unless poor recovery already holds at least as
    # many. Neutral wording: problems never carry cycle data.
    cycle_days = (situation.get("cycle") or {}).get("easy_days")
    held_by_recovery = recovery.get("poor") and recovery["easy_days"] >= (cycle_days or 0)
    if cycle_days and not held_by_recovery and "check_in" not in situation:
        easy_until = _date(today) + timedelta(days=cycle_days + 1)
        problems += _easy_only_problems(applied, upcoming, after, "in the eased days", easy_until.isoformat())
    # Never repeat the title: the problem goes into the retry prompt and error output.
    problems += [f"change {index + 1}: the title must not mention her cycle"
                 for index, change in enumerate(changes)
                 if change["workout"] is not None and _CYCLE_WORDS.search(change["workout"]["title"])]
    return problems


# Never after an injury or in eased days: hard sessions, and the benchmark (a best effort).
EASY_ONLY_REFUSED_TYPES = (*HARD_SESSION_TYPES, "benchmark")  # hard sessions and the best-effort benchmark


def _plan_week_minutes(upcoming: dict, after: dict, moved_from_today: set, movable_today: dict,
                       week_of, key: str) -> list[tuple[str, int, int]]:
    """Each plan week the coming week's changes touch as (name, `key` minutes planned, after), for
    `_added_time_problems`. Only the workouts a change may touch: the rest of each plan week is the same both ways.
    Upcoming items carry their saved total and running minutes; added and changed runs count at their saved length
    and their blocks' running minutes (`_week_after`). A workout counts in every plan week its date could fall in;
    today's moved one counts in none that could be its own."""
    def weeks(item: dict) -> set:
        day = _date(item["date"])
        return (week_of(day) if day else set()) or {item.get("week")}

    before, after_min = Counter(), Counter()
    for item in upcoming.values():
        before.update(dict.fromkeys(weeks(item), item[key]))
    for workout_id, item in after.items():
        landing = weeks(item)
        if workout_id in moved_from_today:
            # Its minutes were already its own plan week's. shortcut: without the plan's start (only the preview's
            # example nights) today's week can be two; both count as its own. Real nights always carry the start.
            landing -= weeks(movable_today[workout_id])
        after_min.update(dict.fromkeys(landing, item[key]))
    return [(f"plan week {week}" if week is not None else "coming week", before[week], minutes)
            for week, minutes in after_min.items()]


def _restart_problems(reply: dict, situation: dict, shift: int) -> list[str]:
    """A goal shift of `shift` days: changes stay in this plan week (the rest moves away), and the restart workouts
    fill exactly the inserted weeks from `restart_from`: each week at least one run and at most her run days, easy
    runs no longer than this week's longest (in total and running minutes) or the plan's run cap, each week's total and
    running minutes within the restart rise (`_restart_rule_name`) of this week's, never on a date she skipped or on or next to her saved leg days, never three
    run days in a row with the runs held either side.
    A goal shift doesn't move strength days, so no run it moves may land on one or next to a leg day either. And
    no plan week it touches (the rest of this one, each restart week) holds more running time than it had planned
    (`_planned_window_problems`)."""
    check_in, workouts = situation["check_in"], reply["restart_workouts"]
    first = _date(check_in["restart_from"])
    last = first + timedelta(days=shift - 1)
    start = _date(situation["plan_start_date"])
    problems = [f"change {index + 1}: with goal_shift_days {shift}, change only dates before {first}"
                f" (the runs from {first} move {shift} days later)"
                for index, change in enumerate(reply["changes"])
                if any((_date(day) or first) >= first for day in (change["date"], change["from_date"]) if day)]
    rules = check_in["restart_rules"]
    skipped = set(check_in["skipped_dates_in_restart"])
    for workout in workouts:
        day = _date(workout["date"])
        where = f"restart workout {workout['date']}"
        if day is None or not first <= day <= last:
            problems.append(f"{where}: must be from {first} to {last}")
            continue
        if workout["week"] != plan_week(start, day):
            problems.append(f"{where}: is in week {plan_week(start, day)}, not week {workout['week']}")
        if workout["date"] in skipped:
            problems.append(f"{where}: was skipped; leave it free")
        if workout["session_type"] in (*EASY_ONLY_REFUSED_TYPES, "strength"):
            problems.append(f"{where}: a restart week holds easy runs only, not {workout['session_type']}")
        minutes, cap = _total_minutes(workout), rules["longest_run_min"]
        if minutes > cap:
            problems.append(f"{where}: {minutes} min; at most {cap}, this week's longest run")
        run_minutes, run_cap = run_whole_minutes(workout), rules["longest_run_run_min"]
        if run_minutes > run_cap:
            problems.append(f"{where}: {run_minutes} running min; at most {run_cap}, this week's longest run's")
    moved = [{"date": (_date(run["date"]) + timedelta(days=shift)).isoformat(), "session_type": run["session_type"],
              "duration_min": run["duration_min"], "run_min": run["run_min"]} for run in check_in["runs_from_restart"]]
    # The runs just before, after the changes: what sits before `restart_from`.
    upcoming = {item["workout_id"]: item for item in situation["upcoming"]}
    removed = {c["workout_id"] for c in reply["changes"] if c["action"] in ("remove", "move")}
    runs_before = [run for run in check_in["runs_before_restart"] if run["workout_id"] not in removed]
    # Today's runs from outside a Cadence entry (saved only at 22:00) too: on a weekend they're right before it.
    runs_before += [{"date": run["date"], "session_type": "run"} for run in situation.get("unplanned_runs", [])]
    runs_before += [{"date": c["date"], "session_type":
                     (c["workout"] or upcoming.get(c["workout_id"], {"session_type": "run"}))["session_type"]}
                    for c in reply["changes"] if c["action"] != "remove"
                    and first - timedelta(days=RULE_REACH_DAYS) <= (_date(c["date"]) or date.min) < first]
    strength_days = situation.get("strength_days", [])
    progression, cap = _situation_progression(situation)
    problems += (_one_per_date_problems(workouts + moved + strength_days)
                 + _new_leg_day_problems(workouts + moved, strength_days + runs_before)
                 + _watch_steps_problems(workouts) + _run_cap_problems(workouts, cap))
    # Restart weeks are eased weeks after this one, like a deload: each is held to this week's planned total.
    baseline_min, baseline_run_min = rules["week_total_min"], rules["week_total_run_min"]
    for offset in range(0, shift, 7):
        week_start = first + timedelta(days=offset)
        days = [w for w in workouts if week_start <= (_date(w["date"]) or date.min) <= week_start + timedelta(days=6)]
        name = f"restart week {offset // 7 + 1}"
        if not _run_dates(days):
            problems.append(f"{name}: no runs; a restart week needs at least one")
        runs = [w for w in days if w["session_type"] not in NON_RUN_SESSION_TYPES]
        # Whole minutes per run, then added up, as the baseline counts this week (`planned_workouts.week_level`).
        week_min = sum(_total_minutes(w) for w in runs)
        week_run_min = sum(run_whole_minutes(w) for w in runs)
        if week_min > _restart_limit(baseline_min, progression):
            problems.append(f"{name}: {week_min} min after {baseline_min} this week; over "
                            f"{_restart_rule_name(progression)}")
        if week_run_min > _restart_limit(baseline_run_min, progression):
            problems.append(f"{name}: {week_run_min} running min after {baseline_run_min} this week; over "
                            f"{_restart_rule_name(progression)}")
        problems += _weekly_split_problems(name, days, rules["run_days"], situation["weekly_split"]["strength_days"],
                                           full=False)
        problems += _strength_next_to_run_problems(days)
    problems += _planned_window_problems(reply, situation, shift, moved)
    # The runs either side: this week's last two days after the changes, and the first two days once moved.
    edge = runs_before + [run for run, planned in zip(moved, check_in["runs_from_restart"])
                          if _date(planned["date"]) < first + timedelta(days=RULE_REACH_DAYS)]
    return problems + _three_runs_in_a_row_problems(workouts + edge)


def _planned_window_problems(reply: dict, situation: dict, shift: int, moved: list[dict]) -> list[str]:
    """`_added_time_problems` for a check-in's goal shift: this plan week's rest (tomorrow to the day before
    `restart_from`) and each restart week hold no more total or running minutes after the shift (the runs from
    `restart_from` `moved` later, the restart runs in, the changes applied) than those same dates had planned before.
    Changes stay before `restart_from`, in today's plan week, so a run moved from today is left out."""
    check_in = situation["check_in"]
    first, today = _date(check_in["restart_from"]), _date(situation["today"])
    upcoming = {item["workout_id"]: item for item in situation["upcoming"]}
    after, moved_from_today = _week_after(reply["changes"], upcoming, _movable_today(situation))

    restart = [dict(workout, duration_min=_saved_minutes(workout), run_min=run_whole_minutes(workout))
               for workout in reply["restart_workouts"]]
    windows = [("this plan week", today + timedelta(days=1), first - timedelta(days=1))]
    windows += [(f"restart week {offset // 7 + 1}", first + timedelta(days=offset), first + timedelta(days=offset + 6))
                for offset in range(0, shift, 7)]

    def runs(items, key: str) -> list[tuple[date, int]]:
        return [(_date(item["date"]), item[key]) for item in items
                if item["session_type"] not in NON_RUN_SESSION_TYPES and _date(item["date"])]

    problems = []
    for key in _MINUTE_KEYS:
        # The coming week's runs before `restart_from` stay; from it on, `runs_from_restart` holds every planned run.
        staying_before = [(day, minutes) for day, minutes in runs(upcoming.values(), key) if day < first]
        staying_after = [(day, minutes) for day, minutes in runs((item for workout_id, item in after.items()
                                                                  if workout_id not in moved_from_today), key)
                         if day < first]
        before = staying_before + [(_date(run["date"]), run[key]) for run in check_in["runs_from_restart"]]
        after_runs = staying_after + runs(moved, key) + runs(restart, key)
        problems += _added_time_problems([(f"{name} ({start} to {end})",
                                           sum(minutes for day, minutes in before if start <= day <= end),
                                           sum(minutes for day, minutes in after_runs if start <= day <= end))
                                          for name, start, end in windows if start <= end], key,
                                         _situation_progression(situation)[0])
    return problems


def check_check_in(reply, situation: dict) -> list[str]:
    """Problems with a missed-runs check-in reply for `situation` (which carries `check_in`): the adjustment's own
    checks, a goal shift from `allowed_goal_shift_days` (with no restart workouts unless it shifts, and restart
    weeks that pass `_restart_problems` when it does), and after an
    injury no added run, no longer run and no hard session or benchmark left in the coming week. Never her reason."""
    problems = check_shape(reply, CHECK_IN_JSON_SCHEMA)
    if problems:
        return problems
    check_in = situation["check_in"]
    shift = reply["goal_shift_days"]
    # A shift's minutes are checked per window by `_restart_problems`, which knows which runs move away.
    problems = check_adjustment({key: reply[key] for key in ADJUSTMENT_JSON_SCHEMA["properties"]}, situation,
                                shift if shift in check_in["allowed_goal_shift_days"] else 0)
    if shift not in check_in["allowed_goal_shift_days"]:
        problems.append(f"goal_shift_days {shift} must be one of "
                        f"{', '.join(map(str, check_in['allowed_goal_shift_days']))}")
    if shift == 0 and reply["restart_workouts"]:
        problems.append("restart_workouts must be empty when goal_shift_days is 0")
    elif shift > 0 and shift in check_in["allowed_goal_shift_days"]:
        problems += _restart_problems(reply, situation, shift)
    if check_in["reason"] != "injury":
        return problems
    upcoming = {item["workout_id"]: item for item in situation["upcoming"]}
    # With a shift, runs from `restart_from` move behind the checked easy restart weeks: they're not this week's.
    moving_from = check_in.get("restart_from") if shift > 0 else None
    after, _ = _week_after(reply["changes"], upcoming)
    return problems + _easy_only_problems(reply["changes"], upcoming, after, "after an injury", moving_from)


def check_pace_change(reply, situation: dict) -> list[str]:
    """Problems with a pace change's re-planned weeks for `situation` (`pace_change.build_pace_situation`): its shape,
    a goal shift from `allowed_goal_shift_days`, weeks numbered from `first_week` to the (shifted) last day's, runs only
    (strength days stay where they are), dated from `replan_from` to that last day in their own plan week, one workout a
    date (her strength days included), never on a date she skipped or added a run on, the weekly split per plan week
    (a skipped run counts as one of its runs), three runs in a row with `runs_before_replan` and her added runs, leg
    strength next to a run, watch steps, hard sessions, the new run cap, and the new progression's weekly rise from
    this plan week's planned running minutes (`this_week`), so speeding up starts from where she is."""
    problems = check_shape(reply, PACE_CHANGE_JSON_SCHEMA)
    if problems:
        return problems
    allowed, shift = situation["allowed_goal_shift_days"], reply["goal_shift_days"]
    if shift not in allowed:
        problems.append(f"goal_shift_days {shift} must be one of {', '.join(map(str, allowed))}")
        shift = 0
    start = _date(situation["plan_start_date"])
    last_day = _date(situation["last_day"]) + timedelta(days=shift)
    first_week, last_week = situation["first_week"], plan_week(start, last_day)
    workouts = reply["workouts"]
    # A skipped run counts as one of its week's runs.
    problems += _plan_weeks_problems(
        workouts, reply["weeks"], start=start, first_day=_date(situation["replan_from"]), last_day=last_day,
        first_week=first_week, split=situation["weekly_split"],
        extra_split_items=[{"date": day, "session_type": "run"} for day in situation["skipped_dates"]])
    held_dates = set(situation["skipped_dates"]) | set(situation["added_run_dates"])
    for workout in workouts:
        if _date(workout["date"]) is None:
            continue
        if workout["session_type"] == "strength":
            problems.append(f"{workout['date']}: runs only; her strength days stay where they are")
        if workout["date"] in held_dates:
            problems.append(f"{workout['date']}: she skipped it or added her own run; leave it free")
    strength_days = situation["strength_days"]
    problems += _one_per_date_problems(workouts + strength_days)
    edges = [{"date": run["date"], "session_type": run["session_type"]} for run in situation["runs_before_replan"]]
    edges += [{"date": day, "session_type": "easy_run"} for day in situation["added_run_dates"]]
    problems += _three_runs_in_a_row_problems(workouts + edges)
    problems += _new_leg_day_problems(workouts, strength_days + edges)
    problems += _watch_steps_problems(workouts) + _hard_session_problems(workouts)
    progression, cap = _situation_progression(situation)
    problems += _run_cap_problems(workouts, cap)
    return problems + _weekly_volume_problems(workouts, reply["weeks"], last_week, progression, first_week,
                                              dict(situation["this_week"],
                                                   ends=_date(situation["replan_from"]) - timedelta(days=1)))


def _easy_only_problems(changes: list[dict], upcoming: dict, after: dict, why: str,
                        moving_from: str | None = None) -> list[str]:
    """An easy-only coming week (`why`: "after an injury", "with poor recovery", "in the eased days"): no added
    run, no hard session or benchmark put in, no run made longer in total or running minutes (an eased walk-run stays
    walk-run), and none left in `after` (the week once the
    changes apply) before `moving_from` (the first date that moves away or may stay hard, or None)."""
    problems = []
    for index, change in enumerate(changes):
        action, workout_id, workout = change["action"], change["workout_id"], change["workout"]
        where = f"change {index + 1} ({action} {workout_id or 'new'})"
        if action == "add":
            problems.append(f"{where}: {why}, add no runs")
        if action in ("add", "modify") and workout is not None:
            if workout["session_type"] in EASY_ONLY_REFUSED_TYPES:
                problems.append(f"{where}: {why}, no {workout['session_type']} sessions")
            if action == "modify" and workout_id in upcoming:
                planned = upcoming[workout_id]
                minutes, run_minutes = _saved_minutes(workout), run_whole_minutes(workout)
                if minutes > planned["duration_min"]:
                    problems.append(f"{where}: {why}, keep minutes the same or lower "
                                    f"({minutes} after {planned['duration_min']})")
                if run_minutes > planned["run_min"]:
                    problems.append(f"{where}: {why}, keep running minutes the same or lower ({run_minutes} after "
                                    f"{planned['run_min']}; an eased walk-run stays walk-run)")
    problems += [f"{item['date']}: {why}, turn this {item['session_type']} session into an easy run or rest"
                 for item in after.values() if item["session_type"] in EASY_ONLY_REFUSED_TYPES
                 and (moving_from is None or item["date"] < moving_from)]
    return problems


def check_reschedule(before: list[dict], after: list[dict], split, week1_split=None) -> list[tuple[str, str]]:
    """(rule code, problem) for each week rule a moved run breaks that the week didn't already break.

    `before` and `after` are the plan week's planned and done items (`{date, week, session_type, title}`) before
    and after the move, plus two days either side so three runs in a row count across the week's edges. `split` is the plan's WeeklySplit. The edge days never move, so their weeks' problems drop out.
    `week1_split` (a mid-week start's short week 1, `weekly_split.first_week_split`) holds plan week 1 instead.
    """
    def split_problems(week: int, items: list[dict]) -> list[str]:
        week_split = _split_for_week(week, split, week1_split)
        return _weekly_split_problems(f"week {week}", [item for item in items if item["week"] == week],
                                      week_split.run_days, week_split.strength_days, full=False)

    def problems(items: list[dict]) -> list[tuple[str, str]]:
        weeks = sorted({item["week"] for item in items})
        return ([("one_per_date", p) for p in _one_per_date_problems(items)]
                + [("hard_sessions", p) for p in _hard_session_problems(items)]
                + [("three_in_a_row", p) for p in _three_runs_in_a_row_problems(items)]
                + [("strength_next_to_run", p)
                   for p in _strength_next_to_run_problems(items) + _leg_spacing_problems(items)]
                + [("split", p) for week in weeks for p in split_problems(week, items)])

    already = problems(before)
    return [problem for problem in problems(after) if problem not in already]


def _outside(value, limits: tuple[int, int]) -> bool:
    return not limits[0] <= value <= limits[1]


def estimate_strength_seconds(exercises: list[dict]) -> int:
    """A session's length in seconds, in plain code: each exercise's set-up, then each set's reps and rest."""
    return sum(STRENGTH_SETUP_S_PER_EXERCISE
               + sum(one_set["reps"] * STRENGTH_SECONDS_PER_REP + one_set["rest"] for one_set in exercise["sets"])
               for exercise in exercises)


def check_strength_workout(reply, request: dict) -> list[str]:
    """Problems with a GM2 strength workout for `request` (`backend.strength_generation.build_strength_request`):
    its shape, then her shortlist's ids, each weight's ceiling (`exercise_ceilings_kg` for an exercise she has done,
    else the attachment's starting weight; 0 for bodyweight), the limits, the
    focus (title, and no leg exercises on an upper-body-and-core day), the working sets
    (`_working_set_problems`), the eased-day caps and the session length (at most `session_minutes`, and at least
    `STRENGTH_MIN_FILL` of it on an upper-body-and-core day that isn't eased). Problems never say why a day is eased."""
    problems = check_shape(reply, STRENGTH_WORKOUT_JSON_SCHEMA)
    if problems:
        return problems
    exercises = reply["exercises"]
    if _outside(len(exercises), STRENGTH_EXERCISES):
        problems.append(f"{len(exercises)} exercises; {STRENGTH_EXERCISES[0]} to {STRENGTH_EXERCISES[1]}")
    for field in ("title", "rationale"):
        if _CYCLE_WORDS.search(reply[field]):
            problems.append(f"{field}: don't name her cycle")
    if strength_kind(reply["title"]) != request["focus"]:
        problems.append(f"title must match the {request['focus']} focus (an upper-body-and-core title says "
                        "upper or core; a full-body one says full body; a leg title says none of them)")
    shortlist, ceilings = request["exercises_by_id"], request["starting_weights_kg"]
    for exercise in exercises:
        name, row = f"exercise {exercise['id']}", shortlist.get(exercise["id"])
        if row is None:
            problems.append(f"{name}: not on her shortlist; use an id from the catalog")
        elif request["focus"] == "upper_core" and (row["muscle"] not in UPPER_CORE_MUSCLES
                                                   or _LEG_MOVES.search(row["name"])):
            problems.append(f"{name}: works the legs (or the whole body); not on an upper-body-and-core day")
        elif _BLOCKED_EXERCISES.search(row["name"]):
            problems.append(f"{name}: no jumps, bent-over rows or upright rows; pick another")
        if _outside(len(exercise["sets"]), STRENGTH_SETS):
            problems.append(f"{name}: {len(exercise['sets'])} sets; {STRENGTH_SETS[0]} to {STRENGTH_SETS[1]}")
        ceiling = None if row is None else ceilings.get(row["accessory"])
        if ceiling:  # an exercise she has done: what she lifted plus one step
            ceiling = request["exercise_ceilings_kg"].get(exercise["id"], ceiling)
        for number, one_set in enumerate(exercise["sets"], start=1):
            where = f"{name} set {number}"
            if _outside(one_set["reps"], STRENGTH_REPS):
                problems.append(f"{where}: {one_set['reps']} reps; {STRENGTH_REPS[0]} to {STRENGTH_REPS[1]}")
            if _outside(one_set["rest"], STRENGTH_REST_S):
                problems.append(f"{where}: rest {one_set['rest']} s; {STRENGTH_REST_S[0]} to {STRENGTH_REST_S[1]} s")
            if one_set["mode"] not in STRENGTH_MODES:
                problems.append(f"{where}: mode {one_set['mode']}; only mode 1")
            if ceiling == 0 and one_set["weight"] != 0:
                problems.append(f"{where}: a bodyweight exercise takes weight 0")
            elif ceiling and not 0 < one_set["weight"] <= ceiling:
                problems.append(f"{where}: weight {one_set['weight']} kg; above 0 and at most {ceiling} kg")
    problems += _working_set_problems(exercises, request)
    if request["ease_off"]:
        problems += _eased_set_problems(exercises)
    return problems + _session_length_problems(exercises, request)


def strength_limits(focus: str, session_minutes: int) -> dict:
    """A session's set limits, for the coach's request (`limits`) and `_working_set_problems`. `leg_sets` is null on an
    upper-body-and-core day, which has none."""
    legs = focus != "upper_core"
    return {"working_sets": WORKING_SETS[session_minutes], "core_sets": CORE_SETS,
            "sets_per_exercise": EASED_SETS_PER_EXERCISE if legs else STRENGTH_SETS[1],
            "leg_sets": LIGHT_LEG_SETS if legs else None,
            "leg_sets_per_muscle": LEG_SETS_PER_MUSCLE if legs else None,
            "upper_sets_per_muscle": UPPER_SETS_PER_MUSCLE}


def _working_set_problems(exercises: list[dict], request: dict) -> list[str]:
    """The session's sets against its `limits` (warm-ups and core work aren't working sets), each weighted working
    set's reps, as many pulling sets as pushing ones, and legs, a pull and a push on a full-body day."""
    limits, sets, problems = request["limits"], Counter(), []
    core_sets = pushes = pulls = 0
    for index, exercise in enumerate(exercises):
        row, count = request["exercises_by_id"].get(exercise["id"]), len(exercise["sets"])
        if count > limits["sets_per_exercise"]:
            problems.append(f"exercise {exercise['id']}: {count} sets; at most {limits['sets_per_exercise']} each in "
                            "this session")
        if row is None or (row["accessory"] == "bodyweight" and index < WARM_UP_EXERCISES):
            continue
        muscle = row["muscle"]
        if muscle in CORE_MUSCLES:
            core_sets += count
            continue
        sets[muscle] += count
        pulls += count if muscle in PULL_MUSCLES else 0
        pushes += count if muscle in PUSH_MUSCLES or (muscle == "Side Delts" and "press" in row["name"].lower()) else 0
        if row["accessory"] != "bodyweight":
            low, high = UPPER_REPS if muscle in UPPER_CORE_MUSCLES else LEG_REPS
            for number, one_set in enumerate(exercise["sets"], start=1):
                most = LIGHT_WEIGHT_REPS if one_set["weight"] < LIGHT_WEIGHT_KG else high
                if _outside(one_set["reps"], (low, most)):
                    problems.append(f"exercise {exercise['id']} set {number}: {one_set['reps']} reps; {low} to {most} "
                                    "on a weighted exercise")
    leg_sets = sum(count for muscle, count in sets.items() if muscle not in UPPER_CORE_MUSCLES)
    if sets.total() > limits["working_sets"]:
        problems.append(f"{sets.total()} working sets; at most {limits['working_sets']} in this session")
    if limits["leg_sets"] is not None and leg_sets > limits["leg_sets"]:
        problems.append(f"{leg_sets} leg sets; at most {limits['leg_sets']}")
    if core_sets > limits["core_sets"]:
        problems.append(f"{core_sets} core sets; at most {limits['core_sets']}")
    for muscle, count in sorted(sets.items()):
        most = limits["upper_sets_per_muscle" if muscle in UPPER_CORE_MUSCLES else "leg_sets_per_muscle"]
        if most is not None and count > most:
            problems.append(f"{muscle}: {count} sets in all; at most {most} a muscle")
    if pulls < pushes:
        problems.append(f"{pulls} pulling sets and {pushes} pushing sets; pull at least as much as you push")
    if request["focus"] == "full_body" and not (leg_sets and pulls and pushes):
        problems.append("a full-body session needs legs, a pull and a push")
    return problems


def _session_length_problems(exercises: list[dict], request: dict) -> list[str]:
    """The session's estimate against the minutes she picked (the shape check has made reps and rest integers)."""
    estimate = estimate_strength_seconds(exercises)
    minutes = request["session_minutes"]
    about = f"about {round(estimate / 60)} min by sets, reps and rest"
    if estimate > minutes * 60:
        return [f"{about}; at most {minutes} min"]
    # A leg day's low set cap can leave a long session short.
    if not request["ease_off"] and request["focus"] == "upper_core" and estimate < minutes * 60 * STRENGTH_MIN_FILL:
        return [f"{about}; at least {round(minutes * STRENGTH_MIN_FILL)} min for a {minutes}-min session"]
    return []
