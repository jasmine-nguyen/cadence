"""Speediance's own API, used with the session speediance-cli left in its token cache.

The tool signs in (any command does) and leaves its token in the cache; these requests reuse it for what the tool
doesn't do: reads (an exercise's accessories, a session's sets, her custom workouts) and deleting a workout Cadence
sent (`backend/gym_workout_removals.py`). The API is unofficial. Errors are fixed text plus a status or code: never
the session, her user id, a raw reply or the server's message.

Speediance can end a saved sign-in (code 90 `offline`, e.g. after the account was opened elsewhere; 91 expired). The
tool signs in again on 91 only, and on 90 its `workouts` command lists nothing with only a warning, so every read of
her machine's sessions goes through `read_machine_sessions`, which signs in again only when that would hide them.
"""

import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from backend.db import NO_REDIRECT_OPENER
from backend.speediance_client import Runner, cli_environment, get_workouts

# Bases and headers as the pinned speediance-cli sends them.
_BASE_URLS = {"Global": "https://api2.speediance.com/api", "EU": "https://euapi.speediance.com/api"}
_HEADERS = {
    "User-Agent": "Dart/3.9 (dart:io)", "Content-Type": "application/json", "Utc_offset": "+0000", "Timezone": "GMT",
    "Versioncode": "40304", "Accept-Language": "en", "App_type": "SOFTWARE",
    "Mobiledevices": '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64","os":"","os_version":"31",'
                     '"manufacturer":"Google"}',
}
SIGNED_OUT_CODES = (90, 91)  # Speediance ended the saved sign-in: 90 `offline`, 91 expired
CUSTOM_WORKOUTS_PATH = "app/v4/customTrainingTemplate/appPage"
DELETE_WORKOUT_PATH = "app/customTrainingTemplate"


class SpeedianceReadError(Exception):
    """A read was refused or unreadable. Fixed text plus a status or code: never the server's message."""


class SpeedianceUnreachableError(SpeedianceReadError):
    """Speediance didn't answer (no connection or a time-out): the next read would most likely wait as long."""


class SpeedianceSignedOutError(SpeedianceReadError):
    """Speediance ended the saved sign-in (`SIGNED_OUT_CODES` or HTTP 401): `sign_in_again` gets a new one."""


def field_names(rows) -> str:
    """Every field name across the rows, sorted; never a value. Anything but an object is passed over."""
    return ", ".join(sorted({key for row in rows if isinstance(row, dict) for key in row})) or "(none)"


class SpeedianceSession:
    """Requests with the session speediance-cli left in its token cache."""

    def __init__(self, creds: dict[str, str]):
        environment = cli_environment(creds)
        self._base_url = _BASE_URLS.get(environment["SPEEDIANCE_REGION"], _BASE_URLS["Global"])
        self.device_type = environment["SPEEDIANCE_DEVICE_TYPE"]
        try:
            cached = json.loads(Path(environment["SPEEDIANCE_TOKEN_CACHE"]).read_text(encoding="utf-8"))
            self._session_headers = {"Token": str(cached["token"]), "App_user_id": str(cached["user_id"])}
        except (OSError, ValueError, KeyError, TypeError):
            raise SpeedianceReadError("no Speediance session in the token cache") from None

    def get(self, path: str, params: list[tuple[str, Any]] | None = None, timeout: float = 30) -> Any:
        """The reply's `data`; `timeout` is in seconds."""
        return self._request("GET", path, params, timeout)

    def delete(self, path: str, params: list[tuple[str, Any]] | None = None, timeout: float = 30) -> Any:
        """A DELETE; the reply's `data`. `timeout` is in seconds."""
        return self._request("DELETE", path, params, timeout)

    def _request(self, method: str, path: str, params: list[tuple[str, Any]] | None, timeout: float) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        headers = {**_HEADERS, **self._session_headers, "Timestamp": str(int(time.time() * 1000))}
        request = urllib.request.Request(f"{self._base_url}/{path}{query}", headers=headers, method=method)
        try:
            with NO_REDIRECT_OPENER.open(request, timeout=timeout) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 401:
                raise SpeedianceSignedOutError("HTTP 401") from None
            raise SpeedianceReadError(f"HTTP {error.code}") from None
        except OSError:  # URLError and timeouts too
            raise SpeedianceUnreachableError("unreachable") from None
        except ValueError:
            raise SpeedianceReadError("unreadable reply") from None
        if not isinstance(reply, dict):
            raise SpeedianceReadError("unexpected reply")
        if reply.get("code") != 0:
            code = reply.get("code")
            if code in SIGNED_OUT_CODES:
                raise SpeedianceSignedOutError(f"signed out, code {code}")
            raise SpeedianceReadError(f"refused, code {code}" if isinstance(code, int) else "refused")
        return reply.get("data")


def list_custom_workouts(session: SpeedianceSession, timeout: float = 30) -> list[dict]:
    """Her custom workouts on Speediance (Cadence's sends and her own), each with `id`, `name` and `code`.

    Rows hold her own workouts' names: never print or log them. Any shape but a list (or a paged reply holding one)
    raises SpeedianceReadError, so a change on Speediance's side removes nothing."""
    params = [("pageNo", 1), ("pageSize", -1), ("deviceTypes", session.device_type)]
    data = session.get(CUSTOM_WORKOUTS_PATH, params, timeout)
    if isinstance(data, dict):  # a paged reply
        data = next((value for value in data.values() if isinstance(value, list)), None)
    if not isinstance(data, list) or any(
            not isinstance(row, dict) or "id" not in row or "name" not in row for row in data):
        raise SpeedianceReadError("unexpected workout list")
    return data


def sign_in_again(creds: dict[str, str], days: int = 1, run: Runner = subprocess.run, timeout: int = 120
                  ) -> list[dict]:
    """Drop the ended sign-in from the token cache and run the tool's session list once, which signs in afresh (it
    does when the cache is missing); that list. Each sign-in may sign her phone app out: call it only after a
    `SpeedianceSignedOutError`."""
    Path(cli_environment(creds)["SPEEDIANCE_TOKEN_CACHE"]).unlink(missing_ok=True)
    return get_workouts(creds, days, run=run, timeout=timeout) or []


def read_machine_sessions(creds: dict[str, str], days: int, run: Runner = subprocess.run, timeout: int = 120,
                          must_be_certain: bool = False) -> list[dict]:
    """Her GM2 sessions from the last `days` days (speediance-cli's `workouts`), signing in again once when an empty
    list came from an ended sign-in. Rows hold workout titles: never log them.

    Only an empty list is checked, by one read of her workout list (not a sign-in), and only a signed-out reply to it
    signs in again. Any other failure of that check keeps the empty list, or with `must_be_certain` (before a delete)
    raises it: an empty list nobody could confirm may hide a session she did."""
    sessions = get_workouts(creds, days, run=run, timeout=timeout) or []
    if sessions:
        return sessions
    try:
        list_custom_workouts(SpeedianceSession(creds))
    except SpeedianceSignedOutError:
        return sign_in_again(creds, days, run, timeout)
    except SpeedianceReadError:  # unreachable, unreadable or no cached session: can't tell, keep the tool's answer
        if must_be_certain:
            raise
    return sessions
