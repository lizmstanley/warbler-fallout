import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

J2000_NOON = datetime(2000, 1, 1, 12, tzinfo=UTC)
J2000_ORDINAL = date(2000, 1, 1).toordinal()
# Upper limb at the horizon, with standard refraction.
SUNRISE_ALTITUDE_DEG = -0.833
EARTH_TILT_DEG = 23.4397


@dataclass(frozen=True)
class SunTimes:
    sunrise: datetime
    sunset: datetime


def sun_times(day: date, latitude: float, longitude: float) -> SunTimes:
    """Sunrise and sunset in UTC by the NOAA sunrise equation, within a minute or two.

    @param day: the local date, by the place's solar noon.
    @param longitude: degrees east; west is negative.
    """
    mean_noon = day.toordinal() - J2000_ORDINAL + 0.0008 - longitude / 360
    anomaly = math.radians((357.5291 + 0.98560028 * mean_noon) % 360)
    center = (
        1.9148 * math.sin(anomaly) + 0.02 * math.sin(2 * anomaly) + 0.0003 * math.sin(3 * anomaly)
    )
    ecliptic = math.radians((math.degrees(anomaly) + center + 180 + 102.9372) % 360)
    transit = mean_noon + 0.0053 * math.sin(anomaly) - 0.0069 * math.sin(2 * ecliptic)
    sin_declination = math.sin(ecliptic) * math.sin(math.radians(EARTH_TILT_DEG))
    cos_declination = math.sqrt(1 - sin_declination**2)
    phi = math.radians(latitude)
    cos_hour_angle = (
        math.sin(math.radians(SUNRISE_ALTITUDE_DEG)) - math.sin(phi) * sin_declination
    ) / (math.cos(phi) * cos_declination)
    half_day = math.degrees(math.acos(cos_hour_angle)) / 360
    return SunTimes(sunrise=_moment(transit - half_day), sunset=_moment(transit + half_day))


def _moment(days_since_j2000: float) -> datetime:
    return J2000_NOON + timedelta(days=days_since_j2000)
