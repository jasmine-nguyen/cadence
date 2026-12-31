"""What Speediance says about equipment: its accessory lists, and the accessories each exercise names.

Read-only, saves nothing: a check, run by hand on the Mac, before the shortlist uses this in place of equipment
words in names. `speediance-cli library` signs in and leaves its session in the token cache; the reads here reuse it,
as the tool drops the `accessories` field. The API is unofficial and some routes here are guesses, so a refused list
is one printed line, not a failure.

Prints accessory names and ids, exercise names, counts and field names only: never the session, her user id, a raw
reply or the server's message.

Run from the repo root:  python -m backend.speediance_accessories [--user-id ID]
"""

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from backend.account_logins import user_credentials
from backend.cli_errors import cli_failures, resolve_user_id
from backend.db import NO_REDIRECT_OPENER, connect
from backend.secrets import get_secrets
from backend.speediance_client import SpeedianceCliError, cli_environment, get_library

# Bases and headers as the pinned speediance-cli sends them.
_BASE_URLS = {"Global": "https://api2.speediance.com/api", "EU": "https://euapi.speediance.com/api"}
_HEADERS = {
    "User-Agent": "Dart/3.9 (dart:io)", "Content-Type": "application/json", "Utc_offset": "+0000", "Timezone": "GMT",
    "Versioncode": "40304", "Accept-Language": "en", "App_type": "SOFTWARE",
    "Mobiledevices": '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64","os":"","os_version":"31",'
                     '"manufacturer":"Google"}',
}
_TIMEOUT_SECONDS = 30
_CHUNK_SIZE = 50  # ids per exercise read, as the tool does
_PAUSE_SECONDS = 0.3  # the API throttles bursts
_SAMPLE_WORDS = ("Incline", "Bench", "Seated", "Supine", "Belt", "Kickback", "Leg Curl", "Lat Pulldown", "Rowing",
                 "Skiing")
_SAMPLES_PER_WORD = 6


class SpeedianceReadError(Exception):
    """A read was refused or unreadable. Fixed text plus a status or code: never the server's message."""


class SpeedianceSession:
    """GETs with the session speediance-cli left in its token cache."""

    def __init__(self, creds: dict[str, str]):
        environment = cli_environment(creds)
        self._base_url = _BASE_URLS.get(environment["SPEEDIANCE_REGION"], _BASE_URLS["Global"])
        self.device_type = environment["SPEEDIANCE_DEVICE_TYPE"]
        try:
            cached = json.loads(Path(environment["SPEEDIANCE_TOKEN_CACHE"]).read_text(encoding="utf-8"))
            self._session_headers = {"Token": str(cached["token"]), "App_user_id": str(cached["user_id"])}
        except (OSError, ValueError, KeyError, TypeError):
            raise SpeedianceReadError("no Speediance session in the token cache") from None

    def get(self, path: str, params: list[tuple[str, Any]] | None = None) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        headers = {**_HEADERS, **self._session_headers, "Timestamp": str(int(time.time() * 1000))}
        request = urllib.request.Request(f"{self._base_url}/{path}{query}", headers=headers)
        try:
            with NO_REDIRECT_OPENER.open(request, timeout=_TIMEOUT_SECONDS) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise SpeedianceReadError(f"HTTP {error.code}") from None
        except OSError:  # URLError and timeouts too
            raise SpeedianceReadError("unreachable") from None
        except ValueError:
            raise SpeedianceReadError("unreadable reply") from None
        if not isinstance(reply, dict):
            raise SpeedianceReadError("unexpected reply")
        if reply.get("code") != 0:
            code = reply.get("code")
            raise SpeedianceReadError(f"refused, code {code}" if isinstance(code, int) else "refused")
        return reply.get("data")


def accessory_names(rows: Any) -> dict[str, str]:
    """Accessory id → name, from an accessory list's rows; anything else is passed over."""
    return {str(row["id"]): str(row["name"]).strip()
            for row in (rows if isinstance(rows, list) else [])
            if isinstance(row, dict) and row.get("id") is not None and row.get("name")}


def yes_no_fields(row: dict) -> str:
    """The row's yes-or-no fields (true, false, 0 or 1), e.g. ` (owned=1)`: one may say whether she has it."""
    flags = [f"{key}={int(value)}" for key, value in sorted(row.items()) if value in (0, 1) and isinstance(value, int)]
    return f" ({', '.join(flags)})" if flags else ""


def accessory_ids(exercise: dict) -> list[str]:
    """The exercise's `accessories`: comma-separated accessory ids."""
    return [part.strip() for part in str(exercise.get("accessories") or "").split(",") if part.strip()]


def read_exercises(session: SpeedianceSession, exercise_ids: list[int]) -> list[dict]:
    """The full exercise records, a chunk of ids at a time."""
    exercises = []
    for start in range(0, len(exercise_ids), _CHUNK_SIZE):
        if start:
            time.sleep(_PAUSE_SECONDS)
        chunk = exercise_ids[start:start + _CHUNK_SIZE]
        rows = session.get("app/actionLibraryGroup/list", [("ids", exercise_id) for exercise_id in chunk])
        exercises += [row for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict)]
    return exercises


def _print_accessory_list(session: SpeedianceSession, label: str, path: str, params=None,
                          show_flags: bool = False) -> dict[str, str]:
    try:
        data = session.get(path, params)
    except SpeedianceReadError as error:
        print(f"\n{label}: not available ({error})")
        return {}
    names = accessory_names(data)
    print(f"\n{label}: {len(names)}")
    flags = {str(row["id"]): yes_no_fields(row) for row in data if isinstance(row, dict) and "id" in row} \
        if show_flags and names else {}
    for accessory_id, name in names.items():
        print(f"  {accessory_id}: {name}{flags.get(accessory_id, '')}")
    if flags:
        print(f"  fields: {', '.join(sorted({key for row in data if isinstance(row, dict) for key in row}))}")
    if not names and data:  # another shape: its field names say how to read it
        row = data[0] if isinstance(data, list) else data
        print(f"  other shape, fields: {', '.join(sorted(row)) if isinstance(row, dict) else type(row).__name__}")
    return names


def _print_exercise_equipment(library: list[dict], exercises: list[dict], names: dict[str, str]) -> None:
    ids_by_exercise = {str(row.get("id")): accessory_ids(row) for row in exercises}
    if not any("accessories" in row for row in exercises):
        print(f"\nno exercise has an accessories field ({len(exercises)} read)")
        return

    def equipment(row: dict) -> str:
        ids = ids_by_exercise.get(str(row["id"]))
        if ids is None:
            return "(not read)"
        return " + ".join(sorted(names.get(one, f"unknown id {one}") for one in ids)) or "(none listed)"

    print("\nexercises with equipment listed, by tab:")
    totals = Counter(row["tab"] for row in library)
    listed = Counter(row["tab"] for row in library if ids_by_exercise.get(str(row["id"])))
    for tab, total in totals.most_common():
        print(f"  {tab}: {listed[tab]} of {total}")
    print("\nequipment combinations:")
    for combination, count in Counter(equipment(row) for row in library).most_common():
        print(f"  {count} {combination}")
    for word in _SAMPLE_WORDS:
        matches = [row for row in library if word.lower() in row["name"].lower()]
        print(f"\n{word}: {len(matches)} exercises")
        for combination, count in Counter(equipment(row) for row in matches).most_common():
            print(f"  {count} {combination}")
        for row in matches[:_SAMPLES_PER_WORD]:
            print(f"  e.g. {row['name'].strip()} → {equipment(row)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Print Speediance's accessories and what each exercise needs.")
    parser.add_argument("--user-id", help="whose Speediance login (default: the only user)")
    args = parser.parse_args(argv)
    with cli_failures(safe_errors=(SpeedianceCliError, SpeedianceReadError),
                      prefix="speediance_accessories: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        creds = user_credentials(database, secrets, resolve_user_id(database, args.user_id))
        stage.name = "Speediance read"
        library = get_library(creds)  # also signs in, or renews the cached session
        session = SpeedianceSession(creds)
        print(f"exercises in the catalogue: {len(library)}")
        names = _print_accessory_list(session, "all accessories", "app/accessories/list")
        # Guessed parameter: the exercise and course routes take it under this name.
        _print_accessory_list(session, f"accessories for device type {session.device_type}",
                              "app/accessories/listByDeviceTypes", [("deviceTypes", session.device_type)])
        _print_accessory_list(session, "accessories on her account", "mobile/accessories/user/list", show_flags=True)
        _print_exercise_equipment(library, read_exercises(session, [row["id"] for row in library]), names)


if __name__ == "__main__":
    main()
