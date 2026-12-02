"""A pretend Open-Meteo hourly forecast reply, for the weather module and the app server's weather address."""

from urllib.parse import parse_qs, urlparse


def open_meteo_hours(url, **overrides):
    """A fake Open-Meteo hourly reply for the url's start_date: at hour H it's H.4°, H% rain chance, overcast.

    `overrides` replace whole hourly series (e.g. `weather_code=[61] * 24`)."""
    day = parse_qs(urlparse(url).query)["start_date"][0]
    hourly = {
        "time": [f"{day}T{hour:02d}:00" for hour in range(24)],
        "temperature_2m": [hour + 0.4 for hour in range(24)],
        "precipitation_probability": list(range(24)),
        "weather_code": [3] * 24,
    }
    return {"hourly": {**hourly, **overrides}}
