"""Planner blocks (kind, effort, seconds) as coros-mcp watch steps with heart-rate targets."""

# Heart-rate bands (bpm) per effort, from LTHR 153 and max HR 169, kept on the cautious side: walk and easy match
# Jas's test runs, and steady stays below LTHR (the 5-min benchmark is a steady step). Walks get one band whatever
# the effort.
WALK_HR_BPM = (90, 120)
RUN_HR_BPM = {"easy": (100, 135), "steady": (135, 148), "hard": (148, 162)}


def _coros_step(step: dict) -> dict:
    low, high = WALK_HR_BPM if step["kind"] == "walk" else RUN_HR_BPM[step["effort"]]
    return {"name": f"{step['effort'].capitalize()} {step['kind']}", "duration_minutes": step["duration_s"] / 60,
            "intensity_low": low, "intensity_high": high}


def easy_distance_steps(km: float) -> list[dict]:
    """One easy run step over `km`, measured in metres on the watch: the run she adds by distance."""
    low, high = RUN_HR_BPM["easy"]
    return [{"name": "Easy run", "duration_meters": round(km * 1000), "intensity_low": low, "intensity_high": high}]


def coros_steps(blocks: list[dict]) -> list[dict]:
    """coros-mcp steps: a block done once is flattened, a repeated one becomes {"repeat": n, "steps": [...]}."""
    steps = []
    for block in blocks:
        inner = [_coros_step(step) for step in block["steps"]]
        steps += inner if block["repeat"] == 1 else [{"repeat": block["repeat"], "steps": inner}]
    return steps


def _step_kind_effort(name: str) -> tuple[str, str | None]:
    """The (kind, effort) behind `_coros_step`'s name, e.g. "Easy walk" → ("walk", "easy"). A name it didn't write
    reads as a run with no effort."""
    words = name.lower().split()
    if len(words) < 2 or words[-1] not in ("run", "walk") or words[0] not in RUN_HR_BPM:
        return "run", None
    return words[-1], words[0]


def _display_step(step: dict) -> dict:
    kind, effort = _step_kind_effort(str(step.get("name") or ""))
    if "duration_meters" in step:  # a distance step: metres, no time
        length = {"durationS": None, "distanceM": round(step["duration_meters"])}
    else:
        length = {"durationS": round(step["duration_minutes"] * 60)}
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
