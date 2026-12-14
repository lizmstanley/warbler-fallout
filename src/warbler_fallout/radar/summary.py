"""One row per radar per night from VPTS CSV vertical profiles.

Quantities follow bioRad's ``integrate_profile`` with its defaults (no altitude limits,
no migration direction); see docs/method.md.
"""

import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

from warbler_fallout.radar.night import Night, nights_between
from warbler_fallout.radar.sites import RadarSite
from warbler_fallout.radar.vpts import read_rows

# bioRad integrate_profile: interval_max default, in seconds.
_INTERVAL_MAX = 3600.0
_METERS_PER_SECOND_TO_KM_PER_HOUR = 3.6
_GAP_SHARE = 0.6
_RAIN_SCAN_SHARE = 0.25
# A scan is rain-dominated when total reflectivity is at least 10 dB above bird
# reflectivity (birds under 10% of the echo) and averages at least 7 dBZ, about
# 0.1 mm/h of rain by Marshall-Palmer (Z = 200 R^1.6).
_RAIN_EXCESS_DB = 10.0
_RAIN_MIN_DBZ = 7.0

NIGHT_COLUMNS = (
    "radar",
    "night",
    "night_start",
    "night_end",
    "scans",
    "expected_scans",
    "migration_traffic",
    "peak_density",
    "peak_time",
    "direction",
    "ground_speed",
    "flight_height",
    "rain_scans",
    "gap_flag",
    "rain_flag",
)


class VptsValueError(Exception):
    def __init__(self, path: Path, column: str, text: str) -> None:
        super().__init__(f"radar nights: {path} has {text!r} in column {column}, not a number")
        self.path = path
        self.column = column
        self.text = text


class BinSpacingError(Exception):
    def __init__(self, scan_time: datetime, heights: Sequence[float]) -> None:
        super().__init__(
            f"radar nights: profile at {scan_time:%Y-%m-%dT%H:%M:%SZ} lacks evenly spaced "
            "altitude bins"
        )
        self.scan_time = scan_time
        self.heights = tuple(heights)


class DuplicateBinError(Exception):
    def __init__(self, scan_time: datetime) -> None:
        super().__init__(
            f"radar nights: profile at {scan_time:%Y-%m-%dT%H:%M:%SZ} has an altitude bin twice"
        )
        self.scan_time = scan_time


@dataclass(frozen=True)
class Bin:
    height: float
    dens: float | None
    u: float | None
    v: float | None
    ff: float | None
    dbz: float | None
    dbz_all: float | None


@dataclass(frozen=True)
class WeightedSum:
    total: float = 0.0
    weight: float = 0.0

    def plus(self, other: WeightedSum, scale: float = 1.0) -> WeightedSum:
        return WeightedSum(self.total + scale * other.total, self.weight + scale * other.weight)

    def mean(self) -> float | None:
        return self.total / self.weight if self.weight > 0 else None


@dataclass(frozen=True)
class ScanSummary:
    time: datetime
    vid: float
    mtr: float
    u: WeightedSum
    v: WeightedSum
    ff: WeightedSum
    height: WeightedSum
    is_rain_dominated: bool


@dataclass(frozen=True)
class NightSummary:
    night: Night
    scans: int
    expected_scans: float | None
    migration_traffic: float | None
    peak_density: float | None
    peak_time: datetime | None
    direction: float | None
    ground_speed: float | None
    flight_height: float | None
    rain_scans: int

    @property
    def is_gappy(self) -> bool:
        return self.expected_scans is None or self.scans < _GAP_SHARE * self.expected_scans

    @property
    def is_rainy(self) -> bool:
        return self.scans > 0 and self.rain_scans > _RAIN_SCAN_SHARE * self.scans


def summarize_nights(
    profiles: Path, site: RadarSite, first: date, last: date
) -> Iterator[NightSummary]:
    """One summary per night from ``first`` through ``last``, from ``site``'s profiles.

    A night with no profiles still yields a summary, with its quantities unknown.

    @throws VptsHeaderError, VptsRowError: ``profiles`` is not VPTS CSV 1.1.
    @throws VptsValueError: a numeric cell holds text that is not a number.
    @throws BinSpacingError: a profile's altitude bins are not evenly spaced.
    @throws DuplicateBinError: a profile repeats an altitude bin.
    """
    nights = tuple(nights_between(site, first, last))
    bins_by_night = _bins_by_night(profiles, site, nights)
    for night in nights:
        by_time = bins_by_night.get(night.local_date, {})
        scans = [summarize_scan(time, by_time[time]) for time in sorted(by_time)]
        yield summarize_night(night, scans)


def summarize_scan(time: datetime, bins: Sequence[Bin]) -> ScanSummary:
    """bioRad integrate_profile for one profile, with alt_min 0 and alt_max Inf."""
    dh = _bin_width_km(time, bins)
    vid = sum(b.dens * dh for b in bins if b.dens is not None)
    mtr = sum(
        b.dens * b.ff * _METERS_PER_SECOND_TO_KM_PER_HOUR * dh
        for b in bins
        if b.dens is not None and b.ff is not None
    )
    return ScanSummary(
        time=time,
        vid=vid,
        mtr=mtr,
        u=_density_weighted(bins, dh, lambda b: b.u),
        v=_density_weighted(bins, dh, lambda b: b.v),
        ff=_density_weighted(bins, dh, lambda b: b.ff),
        height=_density_weighted(bins, dh, lambda b: b.height + dh * 500),
        is_rain_dominated=_is_rain_dominated(bins),
    )


def summarize_night(night: Night, scans: Sequence[ScanSummary]) -> NightSummary:
    """Combine a night's profiles, each weighted by the time it stands for."""
    times = [scan.time for scan in scans]
    durations = _profile_hours(times)
    peak = max(scans, key=lambda scan: scan.vid, default=None)
    u = _night_weighted(scans, durations, lambda scan: scan.u).mean()
    v = _night_weighted(scans, durations, lambda scan: scan.v).mean()
    return NightSummary(
        night=night,
        scans=len(scans),
        expected_scans=_expected_scans(night, times),
        migration_traffic=(
            sum(scan.mtr * hours for scan, hours in zip(scans, durations, strict=True))
            if scans
            else None
        ),
        peak_density=peak.vid if peak else None,
        peak_time=peak.time if peak else None,
        direction=_direction(u, v),
        ground_speed=_night_weighted(scans, durations, lambda scan: scan.ff).mean(),
        flight_height=_night_weighted(scans, durations, lambda scan: scan.height).mean(),
        rain_scans=sum(scan.is_rain_dominated for scan in scans),
    )


def night_row(summary: NightSummary) -> dict[str, str]:
    night = summary.night
    return {
        "radar": night.site.id,
        "night": night.local_date.isoformat(),
        "night_start": _timestamp(night.start),
        "night_end": _timestamp(night.end),
        "scans": str(summary.scans),
        "expected_scans": _decimal(summary.expected_scans, 0),
        "migration_traffic": _decimal(summary.migration_traffic, 1),
        "peak_density": _decimal(summary.peak_density, 2),
        "peak_time": _timestamp(summary.peak_time) if summary.peak_time else "",
        "direction": "" if summary.direction is None else str(round(summary.direction) % 360),
        "ground_speed": _decimal(summary.ground_speed, 1),
        "flight_height": _decimal(summary.flight_height, 0),
        "rain_scans": str(summary.rain_scans),
        "gap_flag": "TRUE" if summary.is_gappy else "FALSE",
        "rain_flag": "TRUE" if summary.is_rainy else "FALSE",
    }


def _bins_by_night(
    profiles: Path, site: RadarSite, nights: Sequence[Night]
) -> dict[date, dict[datetime, list[Bin]]]:
    """Each night's bins by scan time.

    Profiles can hold two source files at one scan time, as when an archive folder held the
    scan as both ``_V06`` and ``_V06.gz``; only the first source file by name is kept.
    """
    by_date = {night.local_date: night for night in nights}
    found: dict[date, dict[datetime, dict[str, list[Bin]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for row in read_rows(profiles):
        if row["radar"].upper() != site.id:
            continue
        time = _scan_time(profiles, row["datetime"])
        night = _night_holding(by_date, site.zone, time)
        if night is not None:
            found[night.local_date][time][row["source_file"]].append(_bin(profiles, row))
    return {
        night_date: {time: sources[min(sources)] for time, sources in by_time.items()}
        for night_date, by_time in found.items()
    }


def _scan_time(path: Path, text: str) -> datetime:
    try:
        time = datetime.fromisoformat(text)
    except ValueError as err:
        raise VptsValueError(path, "datetime", text) from err
    if time.tzinfo is None:
        raise VptsValueError(path, "datetime", text)
    return time.astimezone(UTC)


def _night_holding(by_date: Mapping[date, Night], zone: ZoneInfo, time: datetime) -> Night | None:
    # Sunset falls after local noon and sunrise before it, so noon to noon holds one night.
    local_date = (time.astimezone(zone) - timedelta(hours=12)).date()
    night = by_date.get(local_date)
    return night if night is not None and night.contains(time) else None


def _bin(path: Path, row: Mapping[str, str]) -> Bin:
    height = _number(path, row, "height")
    if height is None:
        raise VptsValueError(path, "height", row["height"])
    return Bin(
        height=height,
        dens=_number(path, row, "dens"),
        u=_number(path, row, "u"),
        v=_number(path, row, "v"),
        ff=_number(path, row, "ff"),
        dbz=_number(path, row, "dbz"),
        dbz_all=_number(path, row, "dbz_all"),
    )


def _number(path: Path, row: Mapping[str, str], column: str) -> float | None:
    """A VPTS cell's value; blank (no data) and NaN (undetected) are both unknown."""
    text = row[column]
    if text == "":
        return None
    try:
        value = float(text)
    except ValueError as err:
        raise VptsValueError(path, column, text) from err
    return None if math.isnan(value) else value


def _bin_width_km(time: datetime, bins: Sequence[Bin]) -> float:
    heights = sorted({b.height for b in bins})
    if len(heights) != len(bins):
        raise DuplicateBinError(time)
    steps = {round(upper - lower, 3) for lower, upper in zip(heights, heights[1:], strict=False)}
    if len(steps) != 1:
        raise BinSpacingError(time, heights)
    return steps.pop() / 1000


def _density_weighted(
    bins: Iterable[Bin], dh: float, value_of: Callable[[Bin], float | None]
) -> WeightedSum:
    pairs = [
        (b.dens * dh, value)
        for b in bins
        if b.dens is not None and (value := value_of(b)) is not None
    ]
    return WeightedSum(sum(w * value for w, value in pairs), sum(w for w, _ in pairs))


def _is_rain_dominated(bins: Iterable[Bin]) -> bool:
    measured = [b for b in bins if b.dbz_all is not None]
    if not measured:
        return False
    total = sum(_linear(b.dbz_all) for b in measured if b.dbz_all is not None)
    birds = sum(_linear(b.dbz) for b in measured if b.dbz is not None)
    mean_dbz = 10 * math.log10(total / len(measured))
    return mean_dbz >= _RAIN_MIN_DBZ and total >= _linear(_RAIN_EXCESS_DB) * birds


def _linear(dbz: float) -> float:
    return 10 ** (dbz / 10)


def _profile_hours(times: Sequence[datetime]) -> list[float]:
    """bioRad integrate_profile: each profile stands for half the gap on each side.

    Gaps of ``_INTERVAL_MAX`` or more count as the mean of the shorter gaps, as bioRad's
    documentation states. bioRad's code instead caps every profile at that mean, which
    undercounts nights that mix 5- and 10-minute scans.
    """
    if not times:
        return []
    gaps = [(later - earlier).total_seconds() for earlier, later in pairwise(times)]
    short = [gap for gap in gaps if gap < _INTERVAL_MAX]
    replacement = statistics.fmean(short) if short else _INTERVAL_MAX
    padded = [0.0, *(gap if gap < _INTERVAL_MAX else replacement for gap in gaps), 0.0]
    return [(before + after) / 2 / 3600 for before, after in pairwise(padded)]


def _night_weighted(
    scans: Sequence[ScanSummary],
    hours: Sequence[float],
    part_of: Callable[[ScanSummary], WeightedSum],
) -> WeightedSum:
    combined = WeightedSum()
    for scan, scan_hours in zip(scans, hours, strict=True):
        combined = combined.plus(part_of(scan), scan_hours)
    return combined


def _expected_scans(night: Night, times: Sequence[datetime]) -> float | None:
    if len(times) < 2:
        return None
    interval = statistics.median(
        (later - earlier).total_seconds() for earlier, later in pairwise(times)
    )
    return (night.end - night.start).total_seconds() / interval


def _direction(u: float | None, v: float | None) -> float | None:
    """Degrees clockwise from north that birds fly toward."""
    if u is None or v is None:
        return None
    return math.degrees(math.atan2(u, v)) % 360


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decimal(value: float | None, places: int) -> str:
    return "" if value is None else f"{value:.{places}f}"
