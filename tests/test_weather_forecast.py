"""The forecast for her run (`backend/weather_forecast.py`), with a fake Open-Meteo: no network.

Seam: `read_forecast(day, run_time)`, with `_fetch_json` replaced. The app server's address
(`GET /weather/{date}`: date window, run time source, 503) is tested in test_app_api.py.
"""

from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

from backend import weather_forecast
from tests.support.fake_open_meteo import open_meteo_hours

DAY = date(2026, 11, 25)


def _serve(monkeypatch, **overrides):
    """Answer every Open-Meteo call with the fake hourly reply; returns the query of each call."""
    queries = []

    def fetch(url):
        queries.append(parse_qs(urlparse(url).query))
        return open_meteo_hours(url, **overrides)

    monkeypatch.setattr(weather_forecast, "_fetch_json", fetch)
    return queries


def test_the_forecast_asks_for_that_one_day_in_melbourne_local_hours(monkeypatch):
    # [A6] Without Melbourne local time the hourly slots would be UTC and the wrong hour would be read.
    queries = _serve(monkeypatch)
    weather_forecast.read_forecast(DAY, "18:00")
    (query,) = queries
    assert query["timezone"] == ["Australia/Melbourne"]
    assert (query["start_date"], query["end_date"]) == (["2026-11-25"], ["2026-11-25"])
    assert set(query["hourly"][0].split(",")) == {"temperature_2m", "precipitation_probability", "weather_code"}


@pytest.mark.parametrize(
    ("run_time", "hour", "temp_c"),
    [
        ("00:59", "00:00", 0),  # midnight hour, minutes dropped
        ("06:30", "06:00", 6),
        ("23:59", "23:00", 23),  # last slot of the day
    ],
)
def test_the_hour_is_the_run_times_hour_with_minutes_dropped(monkeypatch, run_time, hour, temp_c):
    # [A7]
    _serve(monkeypatch)
    forecast = weather_forecast.read_forecast(DAY, run_time)
    assert (forecast["time"], forecast["tempC"], forecast["rainChance"]) == (hour, temp_c, int(hour[:2]))


@pytest.mark.parametrize(
    ("temperature", "shown"),
    [(12.6, 13), (12.4, 12), (-0.4, 0), (-3.6, -4)],
)
def test_the_temperature_is_rounded_to_the_nearest_degree(monkeypatch, temperature, shown):
    # [A8]
    _serve(monkeypatch, temperature_2m=[temperature] * 24)
    assert weather_forecast.read_forecast(DAY, "18:00")["tempC"] == shown


@pytest.mark.parametrize(
    ("condition", "codes"),
    [
        ("clear", [0, 1]),
        ("partly-cloudy", [2]),
        ("cloudy", [3]),
        ("fog", [45, 48]),
        ("drizzle", [51, 53, 55, 56, 57]),
        ("rain", [61, 63, 65, 66, 67, 80, 81, 82]),  # 80–82: rain showers
        ("snow", [71, 73, 75, 77, 85, 86]),
        ("storm", [95, 96, 99]),
    ],
)
def test_weather_codes_read_as_the_apps_condition_words(monkeypatch, condition, codes):
    # [A9] Every WMO code Open-Meteo sends.
    seen = {}
    for code in codes:
        _serve(monkeypatch, weather_code=[code] * 24)
        seen[code] = weather_forecast.read_forecast(DAY, "18:00")["condition"]
    assert seen == dict.fromkeys(codes, condition)


@pytest.mark.parametrize(
    ("case", "reply"),
    [
        ("a weather code outside WMO's list", lambda url: open_meteo_hours(url, weather_code=[4] * 24)),
        ("a null rain chance", lambda url: open_meteo_hours(url, precipitation_probability=[None] * 24)),
        ("a series shorter than the hours", lambda url: open_meteo_hours(url, weather_code=[3] * 10)),
        ("an hourly block that is not an object", lambda url: {"hourly": "oops"}),
        ("a reply that is a list", lambda url: []),
    ],
)
def test_an_unreadable_reply_gives_no_forecast(monkeypatch, case, reply):
    # [A10] The app server turns None into a 503 and the app hides the weather.
    monkeypatch.setattr(weather_forecast, "_fetch_json", reply)
    assert weather_forecast.read_forecast(DAY, "18:00") is None, case
