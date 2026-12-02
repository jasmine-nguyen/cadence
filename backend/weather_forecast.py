"""The forecast for her run: Open-Meteo's hourly forecast at a fixed Melbourne point.

Why Open-Meteo: free for non-commercial use (about 10k calls a day), no API key to keep
secret, and its hourly forecast includes the rain chance the Workout Detail card shows.
Only this file knows the service, so switching means changing this file.

The location is a fixed Melbourne CBD point in code: nothing about where she is is stored
or sent. Imports only the standard library, so the app server's cold start stays light.
"""

import http.client
import json
import urllib.parse
import urllib.request
from datetime import date
from typing import Any

MELBOURNE_LATITUDE = -37.81
MELBOURNE_LONGITUDE = 144.96
FORECAST_TIMEZONE = "Australia/Melbourne"
FORECAST_DAYS = 7  # Open-Meteo's default window, today included
_TIMEOUT_S = 3  # well inside the API Lambda's 15s
_URL = "https://api.open-meteo.com/v1/forecast"


def _fetch_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=_TIMEOUT_S) as response:
        return json.load(response)


def _condition(code: int) -> str:
    """A WMO weather code as one of the app's condition words."""
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly-cloudy"
    if code == 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if 51 <= code <= 57:
        return "drizzle"
    if 61 <= code <= 67 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or 85 <= code <= 86:
        return "snow"
    if 95 <= code <= 99:
        return "storm"
    raise ValueError("unknown weather code")


def read_forecast(day: date, run_time: str) -> dict[str, Any] | None:
    """The forecast for `day` at the hour of `run_time` ('HH:MM', minutes rounded down), or None on any failure."""
    hour = f"{run_time[:2]}:00"
    query = urllib.parse.urlencode({
        "latitude": MELBOURNE_LATITUDE,
        "longitude": MELBOURNE_LONGITUDE,
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "timezone": FORECAST_TIMEZONE,
        "start_date": day.isoformat(),
        "end_date": day.isoformat(),
    })
    try:
        # Looked up at call time so tests can replace it.
        hourly = _fetch_json(f"{_URL}?{query}")["hourly"]
        slot = hourly["time"].index(f"{day.isoformat()}T{hour}")
        return {
            "date": day.isoformat(),
            "time": hour,
            "tempC": round(hourly["temperature_2m"][slot]),
            "rainChance": int(hourly["precipitation_probability"][slot]),
            "condition": _condition(int(hourly["weather_code"][slot])),
        }
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError):
        return None  # never logs the URL or reply
