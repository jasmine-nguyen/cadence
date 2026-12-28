"""Planner blocks (kind, effort, seconds) as coros-mcp watch steps, with heart-rate targets from the person's
own LTHR and max HR when both are saved."""

from collections.abc import Iterator

from backend.db import Database
from backend.workout_planner import STEP_EFFORTS

# Heart-rate bands as shares of her LTHR (hard's top: of her max HR), kept on the cautious side. LTHR 153 and max 169
# give walk 90–120, easy 100–135 (both matching Jas's test runs), steady 135–148 (below LTHR: the 5-min benchmark is
# a steady step) and hard 148–162. Walks get one band whatever the effort.
_LTHR_SHARES = {"walk": (0.59, 0.785), "easy": (0.655, 0.88), "steady": (0.88, 0.97)}
_HARD_LOW_LTHR_SHARE, _HARD_HIGH_MAX_HR_SHARE = 0.97, 0.96
# A max HR barely above LTHR (the database allows max = LTHR + 1) would put 96% of it at or under hard's low; hard's top
# is then its low + this, which stays at or under LTHR (so under her max) for every LTHR the database allows.
_HARD_MIN_WIDTH_BPM = 3
# The database's ranges (migration 0023), checked before a save so a bad value is a 400, never a failed write. The
# app's step 1 and Settings sheet use the same numbers (src/state/heartRate.ts).
LTHR_RANGE_BPM = (100, 220)
MAX_HR_RANGE_BPM = (120, 230)


def valid_heart_rate_pair(lthr: object, max_hr: object) -> bool:
    """True for both None (effort targets) or two whole bpm in range with max above threshold; bools and floats
    are refused."""
    if lthr is None and max_hr is None:
        return True
    return (type(lthr) is int and type(max_hr) is int and LTHR_RANGE_BPM[0] <= lthr <= LTHR_RANGE_BPM[1]
            and MAX_HR_RANGE_BPM[0] <= max_hr <= MAX_HR_RANGE_BPM[1] and max_hr > lthr)


def read_heart_rate(database: Database, user_id: str) -> dict | None:
    """Her saved {"lthr_bpm", "max_hr_bpm"}, or None unless both are set: what the coach gets as `heart_rate`."""
    rows = database.execute("SELECT lthr_bpm, max_hr_bpm FROM users WHERE id = ?", (user_id,))
    if not rows or rows[0]["lthr_bpm"] is None or rows[0]["max_hr_bpm"] is None:
        return None
    return {"lthr_bpm": rows[0]["lthr_bpm"], "max_hr_bpm": rows[0]["max_hr_bpm"]}


def heart_rate_bands(heart_rate: dict | None) -> dict | None:
    """Watch bands (bpm) for "walk" and each effort from `read_heart_rate`'s values; None without them."""
    if heart_rate is None:
        return None
    lthr = heart_rate["lthr_bpm"]
    bands = {name: (round(lthr * low), round(lthr * high)) for name, (low, high) in _LTHR_SHARES.items()}
    hard_low = round(lthr * _HARD_LOW_LTHR_SHARE)
    bands["hard"] = (hard_low, max(round(heart_rate["max_hr_bpm"] * _HARD_HIGH_MAX_HR_SHARE),
                                   hard_low + _HARD_MIN_WIDTH_BPM))
    return bands


def _heart_rate_target(bands: dict | None, band: str) -> dict:
    """The step's heart-rate keys, or none: without bands COROS gets a time- or distance-only step."""
    if bands is None:
        return {}
    low, high = bands[band]
    return {"intensity_low": low, "intensity_high": high}


def _coros_step(step: dict, bands: dict | None) -> dict:
    return {"name": f"{step['effort'].capitalize()} {step['kind']}", "duration_minutes": step["duration_s"] / 60,
            **_heart_rate_target(bands, "walk" if step["kind"] == "walk" else step["effort"])}


def _easy_run_step(length: dict, bands: dict | None) -> dict:
    """An "Easy run" step of `length` ({duration_minutes} or {duration_meters}) on the easy band (none without bands)."""
    return {"name": "Easy run", **length, **_heart_rate_target(bands, "easy")}


def easy_distance_steps(km: float, bands: dict | None) -> list[dict]:
    """One easy run step over `km`, measured in metres on the watch: the run she adds by distance."""
    return [_easy_run_step({"duration_meters": round(km * 1000)}, bands)]


def walk_steps(minutes: int | None = None, km: float | None = None) -> list[dict]:
    """One "Easy walk" step over `minutes` or `km` (in metres on the watch) with no heart-rate target: the walk she
    adds. COROS can't plan walks, so it goes as a run workout; a walk's band would nag her on the watch."""
    if minutes is not None:
        return [_coros_step({"kind": "walk", "effort": "easy", "duration_s": minutes * 60}, None)]
    return [{"name": "Easy walk", "duration_meters": round(km * 1000)}]


def easy_steps(steps: list[dict], bands: dict | None) -> list[dict]:
    """Saved coros-mcp steps with every run step Cadence wrote (timed or distance) made an "Easy run" with the easy
    band from `heart_rate_bands` (None: no heart-rate keys); walks, names it didn't write, lengths and repeat groups
    stay as they are."""
    eased = []
    for step in steps:
        kind, effort = _step_kind_effort(str(step.get("name") or ""))
        if "repeat" in step:
            eased.append({**step, "steps": easy_steps(step["steps"], bands)})
        elif kind == "run" and effort is not None:
            eased.append(_easy_run_step(
                {key: step[key] for key in ("duration_minutes", "duration_meters") if key in step}, bands))
        else:
            eased.append(dict(step))
    return eased


def coros_steps(blocks: list[dict], bands: dict | None) -> list[dict]:
    """coros-mcp steps with `heart_rate_bands` targets: a block done once is flattened, a repeated one becomes
    {"repeat": n, "steps": [...]}."""
    steps = []
    for block in blocks:
        inner = [_coros_step(step, bands) for step in block["steps"]]
        steps += inner if block["repeat"] == 1 else [{"repeat": block["repeat"], "steps": inner}]
    return steps


def _step_kind_effort(name: str) -> tuple[str, str | None]:
    """The (kind, effort) behind `_coros_step`'s name, e.g. "Easy walk" → ("walk", "easy"). A name it didn't write
    reads as a run with no effort."""
    words = name.lower().split()
    if len(words) < 2 or words[-1] not in ("run", "walk") or words[0] not in STEP_EFFORTS:
        return "run", None
    return words[-1], words[0]


def round_minutes(minutes: float | None) -> int:
    """Minutes as whole minutes: the one rounding every planned value, cap and coach-reply minute is compared in, so
    a copy of the run a cap came from always passes. None (a distance-only run) is 0."""
    return round(minutes or 0)


def run_step_minutes(steps: list[dict]) -> float:
    """Running minutes of saved coros-mcp steps: run steps only (walks left out), counting each repeat; a distance
    step counts 0. What a coach change's running-minutes rules measure a planned run by."""
    total = 0.0
    for step in steps:
        if "repeat" in step:
            total += step["repeat"] * run_step_minutes(step["steps"])
        elif _step_kind_effort(str(step.get("name") or ""))[0] == "run":
            total += step.get("duration_minutes", 0)
    return total


_MIN_TRIMMED_S, _TRIM_STEP_S = 30, 15
BENCHMARK_SESSION_TYPE = "benchmark"
BENCHMARK_EFFORT_S = 300  # the 5-minute effort: its result needs the step whole
BENCHMARK_EFFORT_STEP_NAME = "Steady run"  # how a steady run step is named


def flat_steps(steps: list[dict]) -> list[dict]:
    """coros-mcp steps with every repeat written out, in the order the watch runs them."""
    flat = []
    for step in steps:
        flat += flat_steps(step["steps"]) * step["repeat"] if "repeat" in step else [step]
    return flat


def is_benchmark_effort_step(step: dict) -> bool:
    """A 5-minute steady step: a benchmark's result needs exactly one among its `flat_steps`."""
    return step.get("name") == BENCHMARK_EFFORT_STEP_NAME and step.get("duration_minutes") == BENCHMARK_EFFORT_S / 60


def benchmark_effort_index(steps: list[dict]) -> int | None:
    """The place of the single 5-minute steady step among `flat_steps(steps)`, or None unless exactly one: the
    benchmark result's rule."""
    efforts = [i for i, step in enumerate(flat_steps(steps)) if is_benchmark_effort_step(step)]
    return efforts[0] if len(efforts) == 1 else None


def _benchmark_step(steps: list[dict], keep_benchmark_step: bool) -> dict | None:
    """The benchmark's single 5-minute steady step when it's kept, else None (it may sit in a repeat group)."""
    index = benchmark_effort_index(steps) if keep_benchmark_step else None
    return None if index is None else flat_steps(steps)[index]


def _trimmable(step: dict, kept: dict | None) -> bool:
    """A timed run step Cadence wrote (a known effort) that isn't the kept benchmark step: one that may be trimmed."""
    kind, effort = _step_kind_effort(str(step.get("name") or ""))
    return step is not kept and "duration_minutes" in step and kind == "run" and effort is not None


def _step_seconds(step: dict) -> int:
    """A timed step's whole seconds."""
    return round(step["duration_minutes"] * 60)


def _trimmed(items: list[dict], target: dict) -> list[dict]:
    """A copy of `items` with 15 s off the step `target` (found by identity, also inside repeat groups)."""
    return [{**item, "steps": _trimmed(item["steps"], target)} if "repeat" in item
            else {**item, "duration_minutes": (_step_seconds(item) - _TRIM_STEP_S) / 60} if item is target
            else dict(item) for item in items]


def run_step_trims(steps: list[dict], keep_benchmark_step: bool) -> Iterator[list[dict]]:
    """`steps` as planned, then each new step list with 15 s more off one run step, until none can lose 15 s without
    going under 30 s (a step already under 30 s stays). Which step: the smallest cut first (a step in a repeat group
    loses 15 s per repeat), then the longest step, then the first. Walks, distance steps, names Cadence didn't write
    and, with `keep_benchmark_step`, the benchmark's 5-minute steady step keep their length. A benchmark never gets a
    second 5:00 steady step: a cut that would make one is passed over for the next step, and the trims end when every
    cut would. Heart-rate keys and names stay, and the steps it reads are never changed."""
    kept = _benchmark_step(steps, keep_benchmark_step)  # found again in each copy
    while True:
        yield steps
        candidates = []  # (seconds cut, -step seconds, order, step); the order is unique, so steps are never compared

        def collect(items: list[dict], repeats: int) -> None:
            for item in items:
                if "repeat" in item:
                    collect(item["steps"], repeats * item["repeat"])
                elif _trimmable(item, kept) and _step_seconds(item) >= _MIN_TRIMMED_S + _TRIM_STEP_S:
                    candidates.append((_TRIM_STEP_S * repeats, -_step_seconds(item), len(candidates), item))
        collect(steps, 1)
        if not candidates:
            return
        trims = (_trimmed(steps, candidate[-1]) for candidate in sorted(candidates))
        # On a benchmark, the first cut that still leaves one 5-minute steady step: that step is then the kept one.
        steps = next((t for t in trims if kept is None or benchmark_effort_index(t) is not None), None)
        if steps is None:
            return
        kept = _benchmark_step(steps, kept is not None)


def _display_step(step: dict) -> dict:
    kind, effort = _step_kind_effort(str(step.get("name") or ""))
    if "duration_meters" in step:  # a distance step: metres, no time
        length = {"durationS": None, "distanceM": round(step["duration_meters"])}
    else:
        length = {"durationS": _step_seconds(step)}
    return {"kind": kind, "effort": effort, **length,
            "hrLow": step.get("intensity_low"), "hrHigh": step.get("intensity_high")}


def step_blocks(steps: list[dict]) -> list[dict]:
    """Saved coros-mcp steps as Workout Detail blocks: one per top-level item, a repeat group as header "repeat".
    With 2+ items, an opening single walk is the "warmup" and a closing one the "cooldown" (every run starts and
    ends with an easy walk); anything else is "plain"."""
    blocks = []
    for position, item in enumerate(steps):
        if "repeat" in item:
            blocks.append({"header": "repeat", "repeat": item["repeat"],
                           "steps": [_display_step(step) for step in item["steps"]]})
            continue
        step = _display_step(item)
        header = "plain"
        if len(steps) >= 2 and step["kind"] == "walk":
            header = "warmup" if position == 0 else "cooldown" if position == len(steps) - 1 else "plain"
        blocks.append({"header": header, "repeat": 1, "steps": [step]})
    return blocks


def block_seconds(blocks: list[dict]) -> int:
    """Total seconds of the blocks, counting each repeat."""
    return sum(block["repeat"] * sum(step["duration_s"] for step in block["steps"]) for block in blocks)
