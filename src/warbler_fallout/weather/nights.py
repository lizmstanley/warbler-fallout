import csv
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo

from warbler_fallout.weather.download import cached
from warbler_fallout.weather.iem import HourlyObservation, hourly_url, parse_hourly
from warbler_fallout.weather.sun import sun_times

STATION = "MSP"
LATITUDE = 44.8831
LONGITUDE = -93.2289
LOCAL = ZoneInfo("America/Chicago")
# Routine reports come at :53, so every target time has one within half an hour.
SAMPLE_TOLERANCE = timedelta(minutes=40)
# Longer than this between reports, or from a span's edge to its nearest report, means a
# missed hourly report, so the span's totals are unknown.
MAX_REPORT_GAP = timedelta(minutes=70)
PREDAWN_LEAD = timedelta(hours=1)
LATE_RAIN_FROM = time(2)
LATE_RAIN_UNTIL = time(6)
SOUTH_ARC_DEG = (120.0, 240.0)
NORTH_ARC_FROM_DEG = 300.0
NORTH_ARC_UNTIL_DEG = 60.0
MIN_SHIFT_SPEED_MS = 3.0
CEILING_COVERS = frozenset({"BKN", "OVC", "VV"})
# IEM fills in late and corrected reports for a few days after the hour.
SETTLED_AFTER = timedelta(days=3)

MS_PER_KNOT = 0.514444
MM_PER_INCH = 25.4
HPA_PER_INHG = 33.8639
M_PER_FOOT = 0.3048

COLUMNS = (
    "night",
    "sunset",
    "sunrise",
    "wind_dusk_ms",
    "wind_dusk_deg",
    "wind_midnight_ms",
    "wind_midnight_deg",
    "wind_predawn_ms",
    "wind_predawn_deg",
    "north_shift",
    "rain_mm",
    "rain_hours",
    "rain_2_6am_mm",
    "temp_drop_c",
    "pressure_change_hpa",
    "ceiling_dawn_m",
)


@dataclass(frozen=True)
class Wind:
    speed_ms: float | None
    direction_deg: float | None


@dataclass(frozen=True)
class NightWeather:
    """One night, sunset to sunrise in America/Chicago, named by the date it begins."""

    night: date
    sunset: datetime
    sunrise: datetime
    wind_dusk: Wind
    wind_midnight: Wind
    wind_predawn: Wind
    is_north_shift: bool | None
    rain_mm: float | None
    rain_hours: int | None
    rain_2_6am_mm: float | None
    temp_drop_c: float | None
    pressure_change_hpa: float | None
    ceiling_dawn_m: float | None


def nights_weather(
    start: date, end: date, cache_dir: Path, download: Callable[[str], bytes], now: datetime
) -> Iterator[NightWeather]:
    """Each night from `start` to `end`, inclusive, one IEM request per calendar month.

    A month whose reports have settled is saved in `cache_dir` and read from there after.

    @raises IemFormatError: a download does not parse.
    """
    for month in _months(start, end):
        starts_at, ends_at = _month_window(month)
        url = hourly_url(STATION, starts_at, ends_at)
        body = cached(
            cache_dir / f"{STATION}-{month:%Y-%m}.csv",
            now >= ends_at + SETTLED_AFTER,
            partial(_parsed_download, download, url, starts_at, ends_at),
        )
        observations = parse_hourly(body, url, STATION, starts_at, ends_at)
        last = min(end, _next_month(month) - timedelta(days=1))
        for offset in range((last - max(start, month)).days + 1):
            yield night_weather(max(start, month) + timedelta(days=offset), observations)


def _parsed_download(
    download: Callable[[str], bytes], url: str, starts_at: datetime, ends_at: datetime
) -> bytes:
    """A download that parses, so a bad one is never saved.

    @raises IemFormatError: it does not parse.
    """
    body = download(url)
    parse_hourly(body, url, STATION, starts_at, ends_at)
    return body


def night_weather(night: date, observations: Sequence[HourlyObservation]) -> NightWeather:
    """@param observations: reports from at least an hour before sunset to an hour after
    sunrise, in time order."""
    sunset = sun_times(night, LATITUDE, LONGITUDE).sunset
    sunrise = sun_times(night + timedelta(days=1), LATITUDE, LONGITUDE).sunrise
    morning = night + timedelta(days=1)
    late_from = datetime.combine(morning, LATE_RAIN_FROM, tzinfo=LOCAL)
    late_until = datetime.combine(morning, LATE_RAIN_UNTIL, tzinfo=LOCAL)
    overnight = [o for o in observations if sunset <= o.observed_at < sunrise]
    late = [o for o in observations if late_from <= o.observed_at < late_until]
    is_overnight_covered = _is_covered(overnight, sunset, sunrise)
    dusk = _nearest(observations, sunset)
    dawn = _nearest(observations, sunrise)
    midnight = datetime.combine(morning, time(), tzinfo=LOCAL)
    rain_mm = _precip_mm(overnight) if is_overnight_covered else None
    is_north_shift = _is_north_shift(overnight)
    return NightWeather(
        night=night,
        sunset=sunset,
        sunrise=sunrise,
        wind_dusk=_wind(dusk),
        wind_midnight=_wind(_nearest(observations, midnight)),
        wind_predawn=_wind(_nearest(observations, sunrise - PREDAWN_LEAD)),
        is_north_shift=is_north_shift if is_north_shift or is_overnight_covered else None,
        rain_mm=rain_mm,
        rain_hours=None if rain_mm is None else sum(1 for o in overnight if o.precip_in),
        rain_2_6am_mm=_precip_mm(late) if _is_covered(late, late_from, late_until) else None,
        temp_drop_c=_temp_drop_c(dusk, dawn),
        pressure_change_hpa=_pressure_change_hpa(dusk, dawn),
        ceiling_dawn_m=_ceiling_m(dawn),
    )


def write_csv(nights: Iterable[NightWeather], out: TextIO) -> None:
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(_csv_row(n) for n in nights)


def _csv_row(n: NightWeather) -> list[str]:
    return [
        n.night.isoformat(),
        _local_text(n.sunset),
        _local_text(n.sunrise),
        *_wind_cells(n.wind_dusk),
        *_wind_cells(n.wind_midnight),
        *_wind_cells(n.wind_predawn),
        "" if n.is_north_shift is None else str(n.is_north_shift).lower(),
        _number(n.rain_mm, 2),
        "" if n.rain_hours is None else str(n.rain_hours),
        _number(n.rain_2_6am_mm, 2),
        _number(n.temp_drop_c, 1),
        _number(n.pressure_change_hpa, 1),
        _number(n.ceiling_dawn_m, 0),
    ]


def _wind_cells(wind: Wind) -> tuple[str, str]:
    return _number(wind.speed_ms, 1), _number(wind.direction_deg, 0)


def _number(value: float | None, places: int) -> str:
    return "" if value is None else f"{value:.{places}f}"


def _local_text(moment: datetime) -> str:
    return moment.astimezone(LOCAL).isoformat(timespec="minutes")


def _months(start: date, end: date) -> Iterator[date]:
    month = start.replace(day=1)
    while month <= end:
        yield month
        month = _next_month(month)


def _next_month(month: date) -> date:
    return (month.replace(day=1) + timedelta(days=32)).replace(day=1)


def _month_window(month: date) -> tuple[datetime, datetime]:
    """Local noon on the month's first day to local noon on the next month's first day."""
    noon = time(12)
    return (
        datetime.combine(month, noon, tzinfo=LOCAL),
        datetime.combine(_next_month(month), noon, tzinfo=LOCAL),
    )


def _nearest(
    observations: Sequence[HourlyObservation], target: datetime
) -> HourlyObservation | None:
    near = [o for o in observations if abs(o.observed_at - target) <= SAMPLE_TOLERANCE]
    return min(near, key=lambda o: abs(o.observed_at - target), default=None)


def _is_covered(
    observations: Sequence[HourlyObservation], starts_at: datetime, ends_at: datetime
) -> bool:
    """Whether the reports in a span leave no hourly report missing."""
    moments = [starts_at, *(o.observed_at for o in observations), ends_at]
    return all(later - earlier <= MAX_REPORT_GAP for earlier, later in pairwise(moments))


def _wind(observation: HourlyObservation | None) -> Wind:
    """A calm report has no direction."""
    if observation is None or observation.wind_speed_kt is None:
        return Wind(speed_ms=None, direction_deg=None)
    speed_ms = observation.wind_speed_kt * MS_PER_KNOT
    return Wind(speed_ms=speed_ms, direction_deg=observation.wind_direction_deg or None)


def _is_north_shift(overnight: Sequence[HourlyObservation]) -> bool:
    """A wind from the north arc after one from the south arc, both at least
    `MIN_SHIFT_SPEED_MS`."""
    winds = [_wind(o) for o in overnight]
    directions = [
        w.direction_deg
        for w in winds
        if w.direction_deg is not None
        and w.speed_ms is not None
        and w.speed_ms >= MIN_SHIFT_SPEED_MS
    ]
    first_south = next(
        (i for i, d in enumerate(directions) if SOUTH_ARC_DEG[0] <= d <= SOUTH_ARC_DEG[1]),
        None,
    )
    if first_south is None:
        return False
    return any(
        d >= NORTH_ARC_FROM_DEG or d <= NORTH_ARC_UNTIL_DEG for d in directions[first_south + 1 :]
    )


def _precip_mm(observations: Sequence[HourlyObservation]) -> float | None:
    """None when any report lacks a precipitation reading."""
    amounts = [o.precip_in for o in observations]
    if None in amounts:
        return None
    return sum(a for a in amounts if a is not None) * MM_PER_INCH


def _temp_drop_c(dusk: HourlyObservation | None, dawn: HourlyObservation | None) -> float | None:
    if dusk is None or dawn is None or dusk.temperature_f is None or dawn.temperature_f is None:
        return None
    return (dusk.temperature_f - dawn.temperature_f) * 5 / 9


def _pressure_change_hpa(
    dusk: HourlyObservation | None, dawn: HourlyObservation | None
) -> float | None:
    if dusk is None or dawn is None or dusk.altimeter_inhg is None or dawn.altimeter_inhg is None:
        return None
    return (dawn.altimeter_inhg - dusk.altimeter_inhg) * HPA_PER_INHG


def _ceiling_m(dawn: HourlyObservation | None) -> float | None:
    """The lowest broken, overcast, or obscured layer; None when there is none."""
    if dawn is None:
        return None
    bases = [
        layer.base_ft
        for layer in dawn.sky
        if layer.cover in CEILING_COVERS and layer.base_ft is not None
    ]
    return min(bases) * M_PER_FOOT if bases else None
