import io
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from warbler_fallout.weather.iem import HourlyObservation, IemFormatError, parse_hourly
from warbler_fallout.weather.nights import (
    NightWeather,
    Wind,
    night_weather,
    nights_weather,
    write_csv,
)

FIXTURE = Path(__file__).parent / "fixtures" / "iem_msp_2024-05-21.csv"
SETTLED_NOW = datetime(2025, 1, 1, tzinfo=UTC)


def _recorded() -> tuple[HourlyObservation, ...]:
    return parse_hourly(
        FIXTURE.read_bytes(),
        "fixture",
        "MSP",
        datetime(2024, 5, 20, tzinfo=UTC),
        datetime(2024, 5, 23, tzinfo=UTC),
    )


def _report(hour: int, speed_kt: float = 0.0, direction: float = 0.0) -> HourlyObservation:
    return HourlyObservation(
        observed_at=datetime(2024, 5, 21, hour, 53, tzinfo=UTC),
        temperature_f=60.0,
        wind_speed_kt=speed_kt,
        wind_direction_deg=direction,
        precip_in=0.0,
        altimeter_inhg=30.0,
        sky=(),
    )


def _night_of_may_20(winds: dict[int, tuple[float, float]]) -> list[HourlyObservation]:
    """Hourly reports from dusk (01:53 UTC) past dawn (10:53 UTC), calm unless given."""
    return [_report(hour, *winds.get(hour, (0.0, 0.0))) for hour in range(1, 11)]


def test_a_night_with_a_shift_to_north_wind_and_rain_before_midnight() -> None:
    night = night_weather(date(2024, 5, 20), _recorded())
    assert night.wind_dusk.speed_ms == pytest.approx(3.087, abs=0.01)
    assert night.wind_dusk.direction_deg == 40.0
    assert night.wind_midnight.speed_ms == pytest.approx(4.63, abs=0.01)
    assert night.wind_midnight.direction_deg == 60.0
    assert night.wind_predawn.speed_ms == pytest.approx(7.20, abs=0.01)
    assert night.wind_predawn.direction_deg == 80.0
    assert night.is_north_shift
    assert night.rain_mm == pytest.approx(0.1902 * 25.4)
    assert night.rain_hours == 3
    assert night.rain_2_6am_mm == pytest.approx(0.0001 * 25.4)
    assert night.temp_drop_c == pytest.approx(8 * 5 / 9)
    assert night.pressure_change_hpa == pytest.approx(-0.11 * 33.8639)
    assert night.ceiling_dawn_m == pytest.approx(22000 * 0.3048)


def test_a_rainy_night_with_rising_pressure_and_no_dawn_ceiling() -> None:
    night = night_weather(date(2024, 5, 21), _recorded())
    assert night.sunset.astimezone(UTC).replace(second=0, microsecond=0) == datetime(
        2024, 5, 22, 1, 42, tzinfo=UTC
    )
    assert night.wind_dusk.direction_deg == 220.0
    assert not night.is_north_shift
    assert night.rain_mm == pytest.approx(0.32 * 25.4)
    assert night.rain_hours == 5
    assert night.rain_2_6am_mm == 0.0
    assert night.temp_drop_c == pytest.approx(9 * 5 / 9)
    assert night.pressure_change_hpa == pytest.approx(0.24 * 33.8639)
    assert night.ceiling_dawn_m is None


@pytest.mark.parametrize(
    ("winds", "is_shift"),
    [
        pytest.param([(6, 180), (6, 350)], True, id="south-then-north"),
        pytest.param([(6, 120), (6, 60)], True, id="arc-edges"),
        pytest.param([(6, 350), (6, 180)], False, id="north-then-south"),
        pytest.param([(5, 180), (6, 350)], False, id="south-too-light"),
        pytest.param([(6, 180), (5, 350)], False, id="north-too-light"),
        pytest.param([(6, 180), (6, 290)], False, id="west-not-north"),
    ],
)
def test_north_shift_needs_a_south_wind_then_a_north_one_of_3_ms(
    winds: list[tuple[float, float]], is_shift: bool
) -> None:
    reports = _night_of_may_20({3 + i: wind for i, wind in enumerate(winds)})
    assert night_weather(date(2024, 5, 20), reports).is_north_shift is is_shift


def test_a_night_without_reports_has_unknown_values() -> None:
    night = night_weather(date(2024, 5, 20), [])
    assert night.wind_dusk == Wind(speed_ms=None, direction_deg=None)
    assert night.is_north_shift is None
    assert night.rain_mm is None
    assert night.rain_hours is None
    assert night.rain_2_6am_mm is None
    assert night.temp_drop_c is None
    assert night.pressure_change_hpa is None


def test_a_missed_hourly_report_makes_the_spans_totals_unknown() -> None:
    complete = _night_of_may_20({3: (6, 180)})
    assert night_weather(date(2024, 5, 20), complete).rain_mm == 0.0
    night = night_weather(date(2024, 5, 20), [r for r in complete if r.observed_at.hour != 8])
    assert night.rain_mm is None
    assert night.rain_hours is None
    assert night.rain_2_6am_mm is None
    assert night.is_north_shift is None


def test_a_shift_seen_despite_a_missed_report_still_counts() -> None:
    reports = _night_of_may_20({3: (6, 180), 4: (6, 350)})
    night = night_weather(date(2024, 5, 20), [r for r in reports if r.observed_at.hour != 8])
    assert night.is_north_shift is True


def test_rain_is_unknown_when_an_overnight_report_lacks_precipitation() -> None:
    reports = _night_of_may_20({})
    reports[3] = HourlyObservation(**{**vars(reports[3]), "precip_in": None})
    night = night_weather(date(2024, 5, 20), reports)
    assert night.rain_mm is None
    assert night.rain_hours is None
    assert night.rain_2_6am_mm == 0.0


def test_a_calm_report_has_no_direction() -> None:
    assert night_weather(date(2024, 5, 20), [_report(1)]).wind_dusk == Wind(0.0, None)


def test_nights_weather_downloads_each_month_once_and_reuses_the_saved_copy(
    tmp_path: Path,
) -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        return FIXTURE.read_bytes()

    first = list(
        nights_weather(date(2024, 5, 20), date(2024, 5, 21), tmp_path, download, SETTLED_NOW)
    )
    again = list(
        nights_weather(date(2024, 5, 20), date(2024, 5, 21), tmp_path, download, SETTLED_NOW)
    )
    assert [n.night for n in first] == [date(2024, 5, 20), date(2024, 5, 21)]
    assert again == first
    assert len(urls) == 1
    assert "sts=2024-05-01T17%3A00Z" in urls[0]
    assert "ets=2024-06-01T17%3A00Z" in urls[0]
    assert (tmp_path / "MSP-2024-05.csv").read_bytes() == FIXTURE.read_bytes()


def test_nights_weather_does_not_save_a_download_that_does_not_parse(tmp_path: Path) -> None:
    def download(url: str) -> bytes:
        return b"<html>Service unavailable</html>"

    with pytest.raises(IemFormatError):
        list(nights_weather(date(2024, 5, 21), date(2024, 5, 21), tmp_path, download, SETTLED_NOW))
    assert list(tmp_path.iterdir()) == []


def test_nights_weather_does_not_save_a_month_still_being_filled_in(tmp_path: Path) -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        return FIXTURE.read_bytes()

    recent = datetime(2024, 6, 1, 17, tzinfo=UTC) + timedelta(days=2)
    for _ in range(2):
        list(nights_weather(date(2024, 5, 21), date(2024, 5, 21), tmp_path, download, recent))
    assert len(urls) == 2
    assert list(tmp_path.iterdir()) == []


def test_nights_weather_requests_each_month_the_range_spans(tmp_path: Path) -> None:
    urls: list[str] = []

    def download(url: str) -> bytes:
        urls.append(url)
        return FIXTURE.read_bytes().splitlines(keepends=True)[0]

    nights = list(
        nights_weather(date(2024, 4, 30), date(2024, 6, 1), tmp_path, download, SETTLED_NOW)
    )
    assert [n.night for n in nights][:2] == [date(2024, 4, 30), date(2024, 5, 1)]
    assert nights[-1].night == date(2024, 6, 1)
    assert len(nights) == 33
    assert len(urls) == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "MSP-2024-04.csv",
        "MSP-2024-05.csv",
        "MSP-2024-06.csv",
    ]


def test_write_csv_writes_one_row_per_night_with_blanks_for_unknowns() -> None:
    nights: list[NightWeather] = [
        night_weather(date(2024, 5, 20), _recorded()),
        night_weather(date(2024, 5, 21), _recorded()),
    ]
    out = io.StringIO()
    write_csv(nights, out)
    lines = out.getvalue().splitlines()
    assert lines[0].startswith("night,sunset,sunrise,wind_dusk_ms,wind_dusk_deg,")
    assert lines[1] == (
        "2024-05-20,2024-05-20T20:41-05:00,2024-05-21T05:38-05:00,3.1,40,4.6,60,7.2,80,"
        "true,4.83,3,0.00,4.4,-3.7,6706"
    )
    assert lines[2] == (
        "2024-05-21,2024-05-21T20:42-05:00,2024-05-22T05:38-05:00,2.6,220,6.7,310,7.7,280,"
        "false,8.13,5,0.00,5.0,8.1,"
    )
