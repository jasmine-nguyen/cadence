"""Trial (CAD-163, not part of the app): can a workout be scheduled on, and deleted from, her Gym Monster 2?

    .venv/bin/python -m trials.gym_monster_delete_trial --user-id <id or its first 8 characters>

Sends one test workout, puts it on today's Speediance calendar, takes it off, deletes it, and lists her workouts
again to prove only the test one went. It pauses for her to look at the machine. Reads Cadence's database, never
writes to it. Prints yes or no answers only: never a login, token, id, other workout's name or raw reply.

The requests come from hbui3/UnofficialSpeedianceWorkoutManager; sending and signing in go through speediance-cli.
"""

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from backend.account_logins import user_credentials
from backend.cli_errors import CliError, cli_failures
from backend.coros_client import MELBOURNE
from backend.db import connect
from backend.secrets import get_secrets
from backend.speediance_client import SpeedianceCliError, cli_environment, get_workouts, push_plan

BASE_URLS = {"Global": "https://api2.speediance.com/api", "EU": "https://euapi.speediance.com/api"}
TIMEOUT_S = 30
SIGNED_OUT = (90, 91)  # Speediance's codes for a token that no longer works: 90 'offline' (see CAD-163), 91 expired
LIST_CHECKS, LIST_WAIT_S = 5, 4  # the list may take a moment to catch up after a send or a delete
OUTPUT_PATH = Path.home() / "gm_trial_output.txt"


class TrialError(Exception):
    """A fixed message that holds no secrets."""


class SignedOutError(TrialError):
    """Speediance no longer takes the token, e.g. after a sign-in somewhere else."""


def say(text: str = "") -> None:
    """Print, and keep a copy in OUTPUT_PATH, so a closed window loses nothing."""
    print(text)
    with OUTPUT_PATH.open("a") as output:
        output.write(text + "\n")


class SpeedianceAccount:
    """Her workouts and calendar on Speediance, with the token speediance-cli cached when it last ran."""

    def __init__(self, creds: dict):
        self._creds = creds
        env = cli_environment(creds)
        self._base = BASE_URLS.get(env["SPEEDIANCE_REGION"], BASE_URLS["Global"])
        self._device_type = int(env["SPEEDIANCE_DEVICE_TYPE"])
        self._token_path = Path(env["SPEEDIANCE_TOKEN_CACHE"])

    def _request(self, method: str, path: str, body: dict | None = None):
        """One request; when the sign-in has ended, sign in again and try once more."""
        try:
            return self._send(method, path, body)
        except SignedOutError:
            say("  (the sign-in had ended: signing in again)")
            self._token_path.unlink(missing_ok=True)  # the tool signs in again on 91 only, never on 90
            get_workouts(self._creds, 1)  # signs in and saves the new token
            return self._send(method, path, body)

    def _send(self, method: str, path: str, body: dict | None):
        token = json.loads(self._token_path.read_text())
        headers = {
            "User-Agent": "Dart/3.9 (dart:io)", "Content-Type": "application/json", "Utc_offset": "+0000",
            "Timestamp": str(int(datetime.now().timestamp() * 1000)), "Timezone": "GMT", "Versioncode": "40304",
            "Accept-Language": "en", "App_type": "SOFTWARE", "Token": token["token"], "App_user_id": token["user_id"],
            "Mobiledevices": '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64","os":"",'
                             '"os_version":"31","manufacturer":"Google"}',
        }
        request = urllib.request.Request(self._base + path, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 401:
                raise SignedOutError("signed out (HTTP 401)") from None
            raise TrialError(f"Speediance answered HTTP {error.code}") from None
        except (OSError, ValueError) as error:
            raise TrialError(f"no usable answer from Speediance ({type(error).__name__})") from None
        if not isinstance(reply, dict) or reply.get("code") != 0:
            code = reply.get("code") if isinstance(reply, dict) else None
            if code in SIGNED_OUT:
                raise SignedOutError(f"signed out (code {code})")
            message = str(reply.get("message") or "") if isinstance(reply, dict) else ""
            why = re.sub(r"\d{3,}|\S+@\S+", "…", message)[:80]
            raise TrialError(f"Speediance refused the request (code {code if isinstance(code, int) else '?'}: {why})")
        return reply.get("data")

    def workouts(self) -> dict[int, dict]:
        """Her custom workouts by id."""
        data = self._request("GET", "/app/v4/customTrainingTemplate/appPage?pageNo=1&pageSize=-1"
                                    f"&deviceTypes={self._device_type}")
        if isinstance(data, dict):  # a paged reply
            data = next((value for value in data.values() if isinstance(value, list)), None)
        if data is None:
            data = []
        if not isinstance(data, list) or any("id" not in row or "name" not in row for row in data):
            raise TrialError("the workout list has another shape than expected")
        return {int(row["id"]): row for row in data}

    def delete(self, workout_id: int) -> None:
        self._request("DELETE", f"/app/customTrainingTemplate?ids={workout_id}")

    def schedule(self, day: str, code, on: bool) -> None:
        self._request("POST", "/app/templateReservation", {
            "status": int(on), "deviceType": self._device_type, "thatDay": day, "templateCode": code})

    def on_calendar(self, day: str, code) -> bool:
        return _holds(self._request(
            "GET", f"/app/v5/trainingCalendar/monthNew?date={day[:7]}&selectedDeviceType={self._device_type}"), code)


def _holds(value, wanted) -> bool:
    """Whether `wanted` is a value anywhere in a JSON reply."""
    if isinstance(value, dict):
        return any(_holds(item, wanted) for item in value.values())
    if isinstance(value, list):
        return any(_holds(item, wanted) for item in value)
    return str(value) == str(wanted)


def _yes(answer: bool) -> str:
    return "yes" if answer else "NO"


def _try(label: str, step) -> bool:
    """Run one trial step; a refusal is an answer too, so it's printed and the trial goes on to the clean-up."""
    try:
        step()
    except TrialError as error:
        say(f"  {label}: NO ({error})")
        return False
    say(f"  {label}: accepted")
    return True


def _sessions_named(creds: dict, name: str) -> int:
    return sum(row.get("title") == name for row in get_workouts(creds, 2) or [])


def _delete_test_workout(account: SpeedianceAccount, workout_id: int, name: str, before: set[int]) -> bool:
    """Delete the test workout, only while its id still has its name and wasn't there before; whether it's gone."""
    now = account.workouts()
    if workout_id not in now:
        say("  already gone")
        return True
    if workout_id in before or now[workout_id]["name"] != name:
        raise TrialError("that id isn't the test workout: nothing deleted")
    accepted = _try("delete", lambda: account.delete(workout_id))
    for check in range(LIST_CHECKS if accepted else 1):
        if check:
            time.sleep(LIST_WAIT_S)
        after = set(account.workouts())
        gone = workout_id not in after
        if gone:
            break
    say(f"  gone from the list: {_yes(gone)}")
    say(f"  every other workout still there: {_yes(set(now) - {workout_id} <= after)}")
    return accepted and gone


def run_trial(account: SpeedianceAccount, creds: dict, exercise: dict, now: datetime, ask=input) -> None:
    name, today = f"Cadence TEST {now:%d%b %H%M%S}", now.date().isoformat()
    get_workouts(creds, 1)  # signs in, so the cached token works for the first list
    before = set(account.workouts())
    say(f"1. Signed in. You have {len(before)} custom workout(s); none of them will be touched.")
    if ask(f'   Send "{name}" ({exercise["name"]}, 1 set of 5) to your Gym Monster? Type yes: ').strip() != "yes":
        say("Stopped. Nothing was sent.")
        return

    say("2. Sending the test workout")
    reply = push_plan(creds, {"name": name, "exercises": [{
        "id": exercise["exercise_id"], "title": exercise["name"],
        "sets": [{"reps": 5, "weight": 0, "mode": 1, "rest": 30}]}]})
    for check in range(LIST_CHECKS):
        if check:
            time.sleep(LIST_WAIT_S)
        added = {key: row for key, row in account.workouts().items() if key not in before}
        new = {key: row for key, row in added.items() if row["name"] == name}
        if new:
            break
    if len(new) != 1:
        say(f"  found by its name: NO ({len(new)} with the name, {len(added)} new in the list,"
            f" the reply's id in the list: {_yes(any(_holds(reply, key) for key in added))})")
        raise TrialError(f'the test workout can\'t be found, so nothing was deleted: remove "{name}" by hand')
    [(workout_id, row)] = new.items()
    code, scheduled, deleted = row.get("code"), False, False
    try:
        say("  found by its name: yes")
        say(f"  the send's reply holds its id: {_yes(_holds(reply, workout_id))},"
              f" its code: {_yes(code is not None and _holds(reply, code))}")

        say("3. Putting it on today's calendar")
        scheduled = code is not None and _try("schedule", lambda: account.schedule(today, code, True))
        if scheduled:
            _try("calendar read", lambda: say(f"  on the calendar: {_yes(account.on_calendar(today, code))}"))
        ask("   👀 Look at the Gym Monster (not the phone app yet): is the test workout there,\n      and on today's calendar?\n"
            "   Optional: do its 5 reps and finish it, to test whether deleting keeps the session's record.\n"
            "   Press Enter when you've looked: ")
        account.workouts()  # signs in again if needed: the tool reads no sessions, without an error, on code 90
        sessions = _sessions_named(creds, name)
        say(f"  finished sessions of the test workout: {sessions}")

        if scheduled:
            say("4. Taking it off the calendar")
            scheduled = not _try("unschedule", lambda: account.schedule(today, code, False))
            _try("calendar read", lambda: say(f"  off the calendar: {_yes(not account.on_calendar(today, code))}"))

        say("5. Deleting the test workout")
        deleted = _delete_test_workout(account, workout_id, name, before)
        if sessions:
            say(f"  its finished session is still recorded: {_yes(_sessions_named(creds, name) == sessions)}")
        ask("   👀 Look at the Gym Monster and the Speediance app: is it gone from both? Press Enter: ")
    finally:  # stopped halfway (an error or Ctrl-C): still remove the test workout
        if not deleted:
            say("Cleaning up")
            try:
                if scheduled:
                    _try("unschedule", lambda: account.schedule(today, code, False))
                deleted = _delete_test_workout(account, workout_id, name, before)
            except Exception as error:
                detail = f": {error}" if isinstance(error, TrialError) else ""
                say(f"  clean-up failed ({type(error).__name__}{detail})")
            if not deleted:
                say(f'  ⚠️ Please delete "{name}" by hand in the Speediance app.')
    say("Done. Send Claude this output (kept in ~/gm_trial_output.txt) and what you saw at each 👀.")


def _read_user_id(database, prefix: str) -> str:
    ids = [row["id"] for row in database.execute("SELECT id FROM users") if prefix and row["id"].startswith(prefix)]
    if len(ids) != 1:
        raise CliError(f"--user-id matches {len(ids)} people, expected one")
    return ids[0]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Try scheduling and deleting one test workout on the Gym Monster.")
    parser.add_argument("--user-id", required=True, help="whose Speediance account (the first 8 characters will do)")
    args = parser.parse_args(argv)
    now = datetime.now(MELBOURNE)
    try:
        with cli_failures(safe_errors=(SpeedianceCliError, TrialError), prefix="trial: ") as stage:
            if "21:30" <= f"{now:%H:%M}" < "22:30":
                raise CliError("the 22:00 check is close: run this before 21:30 or after 22:30")
            secrets = get_secrets()
            database = connect(secrets)
            user_id = _read_user_id(database, args.user_id)
            creds = user_credentials(database, secrets, user_id)
            if not creds.get("SPEEDIANCE_EMAIL"):
                raise CliError("no Speediance login stored for this person")
            exercises = database.execute(
                "SELECT exercise_id, name FROM exercise_catalog WHERE user_id = ? AND accessory = 'bodyweight'"
                " ORDER BY name LIMIT 1", (user_id,))
            if not exercises:
                raise CliError("no bodyweight exercise on this person's list")
            stage.name = "Speediance"
            try:
                run_trial(SpeedianceAccount(creds), creds, exercises[0], now)
            except (TrialError, SpeedianceCliError) as error:
                say(f"Ended early: {error}")
                raise
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
