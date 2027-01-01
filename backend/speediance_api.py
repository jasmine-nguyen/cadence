"""Speediance's own API, read with the session speediance-cli left in its token cache.

The tool signs in (any command does) and leaves its token in the cache; these reads reuse it for what the tool
doesn't return (an exercise's accessories, a session's sets). The API is unofficial. Errors are fixed text plus a
status or code: never the session, her user id, a raw reply or the server's message.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from backend.db import NO_REDIRECT_OPENER
from backend.speediance_client import cli_environment

# Bases and headers as the pinned speediance-cli sends them.
_BASE_URLS = {"Global": "https://api2.speediance.com/api", "EU": "https://euapi.speediance.com/api"}
_HEADERS = {
    "User-Agent": "Dart/3.9 (dart:io)", "Content-Type": "application/json", "Utc_offset": "+0000", "Timezone": "GMT",
    "Versioncode": "40304", "Accept-Language": "en", "App_type": "SOFTWARE",
    "Mobiledevices": '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64","os":"","os_version":"31",'
                     '"manufacturer":"Google"}',
}


class SpeedianceReadError(Exception):
    """A read was refused or unreadable. Fixed text plus a status or code: never the server's message."""


class SpeedianceUnreachableError(SpeedianceReadError):
    """Speediance didn't answer (no connection or a time-out): the next read would most likely wait as long."""


def field_names(rows) -> str:
    """Every field name across the rows, sorted; never a value. Anything but an object is passed over."""
    return ", ".join(sorted({key for row in rows if isinstance(row, dict) for key in row})) or "(none)"


class SpeedianceSession:
    """GETs with the session speediance-cli left in its token cache.

    `opener` opens each request; by default this module's `NO_REDIRECT_OPENER`, looked up at each read."""

    def __init__(self, creds: dict[str, str], opener=None):
        environment = cli_environment(creds)
        self._base_url = _BASE_URLS.get(environment["SPEEDIANCE_REGION"], _BASE_URLS["Global"])
        self.device_type = environment["SPEEDIANCE_DEVICE_TYPE"]
        self._opener = opener
        try:
            cached = json.loads(Path(environment["SPEEDIANCE_TOKEN_CACHE"]).read_text(encoding="utf-8"))
            self._session_headers = {"Token": str(cached["token"]), "App_user_id": str(cached["user_id"])}
        except (OSError, ValueError, KeyError, TypeError):
            raise SpeedianceReadError("no Speediance session in the token cache") from None

    def get(self, path: str, params: list[tuple[str, Any]] | None = None, timeout: float = 30) -> Any:
        """The reply's `data`; `timeout` is in seconds."""
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        headers = {**_HEADERS, **self._session_headers, "Timestamp": str(int(time.time() * 1000))}
        request = urllib.request.Request(f"{self._base_url}/{path}{query}", headers=headers)
        opener = self._opener or NO_REDIRECT_OPENER
        try:
            with opener.open(request, timeout=timeout) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise SpeedianceReadError(f"HTTP {error.code}") from None
        except OSError:  # URLError and timeouts too
            raise SpeedianceUnreachableError("unreachable") from None
        except ValueError:
            raise SpeedianceReadError("unreadable reply") from None
        if not isinstance(reply, dict):
            raise SpeedianceReadError("unexpected reply")
        if reply.get("code") != 0:
            code = reply.get("code")
            raise SpeedianceReadError(f"refused, code {code}" if isinstance(code, int) else "refused")
        return reply.get("data")
