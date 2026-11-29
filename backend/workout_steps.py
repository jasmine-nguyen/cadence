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


def coros_steps(blocks: list[dict]) -> list[dict]:
    """coros-mcp steps: a block done once is flattened, a repeated one becomes {"repeat": n, "steps": [...]}."""
    steps = []
    for block in blocks:
        inner = [_coros_step(step) for step in block["steps"]]
        steps += inner if block["repeat"] == 1 else [{"repeat": block["repeat"], "steps": inner}]
    return steps


def block_seconds(blocks: list[dict]) -> int:
    """Total seconds of the blocks, counting each repeat."""
    return sum(block["repeat"] * sum(step["duration_s"] for step in block["steps"]) for block in blocks)
