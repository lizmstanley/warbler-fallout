from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from warbler_fallout.weather.nights import LATITUDE, LONGITUDE
from warbler_fallout.weather.sun import sun_times

CENTRAL = ZoneInfo("America/Chicago")
TOLERANCE = timedelta(minutes=3)


@pytest.mark.parametrize(
    ("day", "sunrise", "sunset"),
    [
        pytest.param(date(2024, 6, 20), (5, 26), (21, 3), id="summer-solstice-cdt"),
        pytest.param(date(2024, 12, 21), (7, 48), (16, 34), id="winter-solstice-cst"),
    ],
)
def test_sun_times_match_published_minneapolis_times(
    day: date, sunrise: tuple[int, int], sunset: tuple[int, int]
) -> None:
    times = sun_times(day, LATITUDE, LONGITUDE)
    assert abs(times.sunrise - datetime(*day.timetuple()[:3], *sunrise, tzinfo=CENTRAL)) < TOLERANCE
    assert abs(times.sunset - datetime(*day.timetuple()[:3], *sunset, tzinfo=CENTRAL)) < TOLERANCE
