import csv
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
MISSING = "M"
SKY_COVERS = ("skyc1", "skyc2", "skyc3", "skyc4")
SKY_LEVELS = ("skyl1", "skyl2", "skyl3", "skyl4")
HOURLY_DATA = ("tmpf", "sknt", "drct", "p01i", "alti", *SKY_COVERS, *SKY_LEVELS)
HOURLY_COLUMNS = ["station", "valid", *HOURLY_DATA]


class IemFormatError(ValueError):
    """An IEM download no longer has the structure the parser expects."""

    def __init__(self, url: str, detail: str) -> None:
        super().__init__(f"IEM download {url}: {detail}")
        self.url = url
        self.detail = detail


@dataclass(frozen=True)
class SkyLayer:
    cover: str
    base_ft: float | None


@dataclass(frozen=True)
class HourlyObservation:
    observed_at: datetime
    temperature_f: float | None
    wind_speed_kt: float | None
    wind_direction_deg: float | None
    precip_in: float | None
    altimeter_inhg: float | None
    sky: tuple[SkyLayer, ...]


def hourly_url(station: str, starts_at: datetime, ends_at: datetime) -> str:
    """Routine hourly reports only, so each hour's precipitation counts once."""
    query = urlencode(
        [
            ("station", station),
            *(("data", name) for name in HOURLY_DATA),
            ("sts", _utc_text(starts_at)),
            ("ets", _utc_text(ends_at)),
            ("tz", "Etc/UTC"),
            ("format", "onlycomma"),
            ("latlon", "no"),
            ("elev", "no"),
            ("missing", MISSING),
            ("report_type", "3"),
        ]
    )
    return f"{IEM_URL}?{query}"


def parse_hourly(
    body: bytes, url: str, station: str, starts_at: datetime, ends_at: datetime
) -> tuple[HourlyObservation, ...]:
    """@raises IemFormatError: the header, a station, a value, or a timestamp is not what
    was asked for."""
    observations = tuple(_observation(row, url) for row in _rows(body, url, station))
    outside = [o.observed_at for o in observations if not starts_at <= o.observed_at < ends_at]
    if outside:
        raise IemFormatError(url, f"reports outside the window, first at {outside[0]}")
    return observations


def _observation(row: dict[str, str], url: str) -> HourlyObservation:
    return HourlyObservation(
        observed_at=_parsed(row["valid"], url, datetime.fromisoformat).replace(tzinfo=UTC),
        temperature_f=_reading(row["tmpf"], url),
        wind_speed_kt=_reading(row["sknt"], url),
        wind_direction_deg=_reading(row["drct"], url),
        precip_in=_reading(row["p01i"], url),
        altimeter_inhg=_reading(row["alti"], url),
        sky=tuple(
            SkyLayer(cover=row[cover].strip(), base_ft=_reading(row[level], url))
            for cover, level in zip(SKY_COVERS, SKY_LEVELS, strict=True)
            if row[cover].strip() not in ("", MISSING)
        ),
    )


def _rows(body: bytes, url: str, station: str) -> Iterator[dict[str, str]]:
    lines = [line for line in body.decode("utf-8").splitlines() if not line.startswith("#")]
    reader = csv.DictReader(lines)
    if reader.fieldnames != HOURLY_COLUMNS:
        raise IemFormatError(url, f"columns {reader.fieldnames}, expected {HOURLY_COLUMNS}")
    for row in reader:
        if None in row or None in row.values():
            raise IemFormatError(url, f"row at line {reader.line_num} has the wrong field count")
        if row["station"] != station:
            raise IemFormatError(url, f"row for station {row['station']!r}, asked for {station}")
        yield row


def _reading(text: str, url: str) -> float | None:
    if text == MISSING:
        return None
    return _parsed(text, url, float)


def _parsed[T](text: str, url: str, parse: Callable[[str], T]) -> T:
    try:
        return parse(text)
    except ValueError as err:
        raise IemFormatError(url, f"unreadable value {text!r}") from err


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")
