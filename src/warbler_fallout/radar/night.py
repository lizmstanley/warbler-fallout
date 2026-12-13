"""Night windows at a radar: local sunset to the next local sunrise."""

import calendar
import math
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from warbler_fallout.radar.sites import RadarSite

# Refraction plus the sun's radius: the sun's center sits this far below the horizon
# at the published sunrise and sunset.
_HORIZON_ALTITUDE_DEGREES = -0.833
# Each pass re-evaluates the sun's position at the previous estimate; three passes
# settle well under a minute.
_PASSES = 3


@dataclass(frozen=True)
class Night:
    site: RadarSite
    local_date: date
    start: datetime
    end: datetime

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end

    def utc_days(self) -> tuple[date, ...]:
        first = self.start.astimezone(UTC).date()
        last = self.end.astimezone(UTC).date()
        return tuple(first + timedelta(days=n) for n in range((last - first).days + 1))


def night_of(site: RadarSite, local_date: date) -> Night:
    """The night that starts at sunset on ``local_date`` at ``site``."""
    return Night(
        site=site,
        local_date=local_date,
        start=sunset_utc(local_date, site.latitude, site.longitude),
        end=sunrise_utc(local_date + timedelta(days=1), site.latitude, site.longitude),
    )


def nights_between(site: RadarSite, first: date, last: date) -> Iterator[Night]:
    for offset in range((last - first).days + 1):
        yield night_of(site, first + timedelta(days=offset))


def sunrise_utc(local_date: date, latitude: float, longitude: float) -> datetime:
    return _sun_crossing_utc(local_date, latitude, longitude, hour_angle_sign=-1)


def sunset_utc(local_date: date, latitude: float, longitude: float) -> datetime:
    return _sun_crossing_utc(local_date, latitude, longitude, hour_angle_sign=1)


def _sun_crossing_utc(
    local_date: date, latitude: float, longitude: float, hour_angle_sign: int
) -> datetime:
    """NOAA general solar position formula (NOAA Global Monitoring Laboratory)."""
    midnight = datetime.combine(local_date, time(), tzinfo=UTC)
    estimate = midnight + timedelta(minutes=720 - 4 * longitude)
    for _ in range(_PASSES):
        equation_of_time, declination = _solar_terms(estimate)
        hour_angle = _hour_angle_degrees(latitude, declination)
        minutes = 720 - 4 * (longitude - hour_angle_sign * hour_angle) - equation_of_time
        estimate = midnight + timedelta(minutes=minutes)
    return estimate


def _solar_terms(moment: datetime) -> tuple[float, float]:
    """Equation of time in minutes and solar declination in radians at ``moment``."""
    days_in_year = 366 if calendar.isleap(moment.year) else 365
    hours = moment.hour + moment.minute / 60 + moment.second / 3600
    day_of_year = moment.timetuple().tm_yday
    gamma = 2 * math.pi / days_in_year * (day_of_year - 1 + (hours - 12) / 24)
    equation_of_time = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    declination = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    return equation_of_time, declination


def _hour_angle_degrees(latitude: float, declination: float) -> float:
    lat = math.radians(latitude)
    zenith = math.radians(90 - _HORIZON_ALTITUDE_DEGREES)
    cos_hour_angle = math.cos(zenith) / (math.cos(lat) * math.cos(declination)) - math.tan(
        lat
    ) * math.tan(declination)
    return math.degrees(math.acos(cos_hour_angle))
