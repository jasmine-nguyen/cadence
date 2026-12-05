"""Her GM2 exercise shortlist: the Speediance catalogue cut to what her owned accessories allow.

The catalogue (`speediance-cli library --json`) has only `id`, `name`, `muscle`, `tab`; the equipment is
a word in the name (`Barbell …`, `Standing Dual-Handle …`). A Warmup or Bodyweight item with no
equipment word is bodyweight; a Training one is left out and reported, so the coach never gets an
exercise she can't do. Names repeat with different ids: always
select by id. The list is saved in `exercise_catalog` by this command, run on the Mac (config.yaml isn't
in the Lambda zip); the server and the coach only read it. Never print the tool's raw output.

Run from the repo root:  python -m backend.exercise_catalog [--user-id ID] [--dry-run] [--config PATH]
"""

import argparse
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from backend.account_logins import user_credentials
from backend.cli_errors import cli_failures, resolve_user_id
from backend.db import Database, backend_name, connect
from backend.plan_generation import CONFIG_PATH, PlanInputsError, load_plan_inputs
from backend.secrets import get_secrets
from backend.speediance_client import SpeedianceCliError, get_library

ACCESSORIES = ("barbell", "dual_handles", "single_handle", "tricep_rope", "bench")  # allowed in owned_accessories
ALWAYS_ALLOWED = "bodyweight"
# Equipment word anywhere in the name (whole word) → accessory; the first one in the name wins.
NAME_WORD_ACCESSORY = {
    "Barbell": "barbell",
    "Dual-Handle": "dual_handles",
    "Single-Arm": "single_handle",  # shortcut: assumed to be the single handle; drop misleading ones by id
    "Single-handle": "single_handle",  # the catalogue spells it three ways
    "Single Handle": "single_handle",
    "Tricep Rope": "tricep_rope",
    "Bodyweight": "bodyweight",
}
EXCLUDED_IDS: frozenset[int] = frozenset()  # exercises whose name misleads about the equipment
ALLOWED_TABS = ("Training", "Bodyweight", "Warmup")
NO_EQUIPMENT_TABS = ("Bodyweight", "Warmup")  # an item here with no equipment word is bodyweight
_ACCESSORY_WORD = re.compile(
    "|".join(rf"(?<![\w-]){re.escape(word)}(?![\w-])" for word in NAME_WORD_ACCESSORY))
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"))  # one real name starts with U+200B


class CatalogSettingsError(ValueError):
    """`owned_accessories` is missing or wrong. The message names allowed values, never hers."""


class EmptyCatalogError(ValueError):
    """The filter kept nothing, so the saved list was left as it was."""


@dataclass
class CatalogReport:
    kept: int = 0
    not_owned: int = 0
    other_tab: dict[str, int] = field(default_factory=dict)
    unknown_prefix: dict[str, int] = field(default_factory=dict)  # first two words → count
    duplicate_ids: int = 0
    bad_ids: int = 0  # rows whose id is missing or not a number


def accessory_for(name: str) -> str | None:
    """The accessory of the first equipment word in the name (whole words only), else None."""
    match = _ACCESSORY_WORD.search(name)
    return NAME_WORD_ACCESSORY[match.group()] if match else None


def load_owned_accessories(path: Path = CONFIG_PATH) -> frozenset[str]:
    """Her `owned_accessories` from the settings file, plus bodyweight (always allowed)."""
    owned = load_plan_inputs(path).get("owned_accessories")
    if not (isinstance(owned, list) and all(item in ACCESSORIES for item in owned)):
        raise CatalogSettingsError(f"owned_accessories must be a list from: {', '.join(ACCESSORIES)}")
    return frozenset(owned) | {ALWAYS_ALLOWED}


def filter_catalog(library: Iterable[dict], owned: frozenset[str]) -> tuple[list[dict], CatalogReport]:
    """The rows her accessories and the allowed tabs keep (one per id), and counts of what was left out."""
    report = CatalogReport()
    other_tab: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    seen: set[int] = set()
    kept: list[dict] = []
    for row in library:
        exercise_id = row.get("id")
        if not isinstance(exercise_id, int) or isinstance(exercise_id, bool):
            report.bad_ids += 1
            continue
        if exercise_id in seen:
            report.duplicate_ids += 1
            continue
        seen.add(exercise_id)
        name, tab = str(row.get("name", "")).translate(_ZERO_WIDTH).strip(), str(row.get("tab", ""))
        if tab not in ALLOWED_TABS:
            other_tab[tab] += 1
            continue
        if exercise_id in EXCLUDED_IDS:
            continue
        accessory = accessory_for(name) or (ALWAYS_ALLOWED if tab in NO_EQUIPMENT_TABS else None)
        if accessory is None:
            unknown[" ".join(name.split()[:2])] += 1
            continue
        if accessory not in owned:
            report.not_owned += 1
            continue
        kept.append({"id": exercise_id, "name": name, "muscle": str(row.get("muscle", "")), "tab": tab,
                     "accessory": accessory})
    report.kept = len(kept)
    report.other_tab, report.unknown_prefix = dict(other_tab), dict(unknown)
    return kept, report


def refresh_exercise_catalog(
    database: Database, user_id: str, library: Iterable[dict], owned: frozenset[str], now: datetime
) -> int:
    """Replace her saved shortlist with the filtered catalogue, all or nothing; return how many were saved.

    Refuses (EmptyCatalogError, nothing saved) when the filter keeps nothing, so a bad read can't wipe her list.
    """
    rows, _ = filter_catalog(library, owned)
    if not rows:
        raise EmptyCatalogError("the filtered catalogue is empty: nothing saved")
    refreshed_at = now.isoformat(timespec="seconds")
    database.batch([
        ("DELETE FROM exercise_catalog WHERE user_id = ?", (user_id,)),
        *(("INSERT INTO exercise_catalog (user_id, exercise_id, name, muscle, tab, accessory, refreshed_at)"
           " VALUES (?, ?, ?, ?, ?, ?, ?)",
           (user_id, row["id"], row["name"], row["muscle"], row["tab"], row["accessory"], refreshed_at))
          for row in rows),
    ])
    return len(rows)


def read_exercise_catalog(database: Database, user_id: str) -> list[dict]:
    """Her saved shortlist, ordered by muscle, name, then exercise_id."""
    return database.execute(
        "SELECT exercise_id, name, muscle, tab, accessory FROM exercise_catalog WHERE user_id = ?"
        " ORDER BY muscle, name, exercise_id",
        (user_id,),
    )


def format_catalog_for_prompt(rows: Iterable[dict]) -> str:
    """The shortlist as prompt text for the strength coach: `## <muscle>` then `<exercise_id> <name>` lines.

    The accessory is left out: the name already says it. Budget: 500 rows of typical names
    (~27 characters) stay under 25,000 characters (guarded by a test).
    """
    by_muscle: dict[str, list[dict]] = {}
    for row in rows:
        by_muscle.setdefault(row["muscle"], []).append(row)
    sections = []
    for muscle in sorted(by_muscle):
        lines = [f"{row['exercise_id']} {row['name']}"
                 for row in sorted(by_muscle[muscle], key=lambda r: (r["name"], r["exercise_id"]))]
        sections.append("\n".join([f"## {muscle}", *lines]))
    return "\n\n".join(sections)


def _print_report(rows: list[dict], report: CatalogReport) -> None:
    for column in ("accessory", "tab"):
        for value, count in sorted(Counter(row[column] for row in rows).items()):
            print(f"kept by {column}: {value} {count}")
    print(f"left out: not owned {report.not_owned}, repeated id {report.duplicate_ids}, bad id {report.bad_ids}")
    for tab, count in sorted(report.other_tab.items(), key=lambda item: -item[1]):
        print(f"left out: other tab {tab} ({count})")
    for prefix, count in sorted(report.unknown_prefix.items(), key=lambda item: -item[1]):
        print(f"left out: no equipment word {prefix} ({count})")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Refresh her GM2 exercise shortlist from the catalogue.")
    parser.add_argument("--user-id", help="whose list (default: the only user)")
    parser.add_argument("--dry-run", action="store_true", help="print the counts; save nothing")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH, help="settings file with owned_accessories")
    args = parser.parse_args(argv)
    safe_errors = (PlanInputsError, CatalogSettingsError, EmptyCatalogError, SpeedianceCliError)
    with cli_failures(safe_errors=safe_errors, prefix="exercise_catalog: ") as stage:
        secrets = get_secrets()
        owned = load_owned_accessories(args.config)
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        stage.name = "Speediance read"
        library = get_library(user_credentials(database, secrets, user_id))
        rows, report = filter_catalog(library, owned)
        _print_report(rows, report)
        if args.dry_run:
            print(f"would save {len(rows)} exercises")
            return
        stage.name = "database"
        saved = refresh_exercise_catalog(database, user_id, library, owned, datetime.now(timezone.utc))
        print(f"saved {saved} exercises")


if __name__ == "__main__":
    main()
