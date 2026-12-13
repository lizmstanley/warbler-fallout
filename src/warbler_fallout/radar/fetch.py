"""Save every volume scan a radar recorded during a run of nights."""

from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from warbler_fallout.radar.archive import (
    DownloadOutcome,
    Opener,
    Sleep,
    VolumeScan,
    download_scan,
    list_volume_scans,
)
from warbler_fallout.radar.night import Night


@dataclass(frozen=True)
class ScanResult:
    night: Night
    scan: VolumeScan
    outcome: DownloadOutcome


def fetch_nights(
    nights: Sequence[Night], data_dir: Path, opener: Opener, sleep: Sleep
) -> Iterator[ScanResult]:
    """Download each night's scans, listing each archive day folder once.

    ``nights`` are consecutive nights at one site, in date order.
    """
    nights = tuple(nights)
    starts = [night.start for night in nights]
    days = sorted({day for night in nights for day in night.utc_days()})
    for day in days:
        for scan in list_volume_scans(nights[0].site.id, day, opener, sleep):
            night = _night_containing(nights, starts, scan.scan_time)
            if night is not None:
                yield ScanResult(night, scan, download_scan(scan, data_dir, opener, sleep))


def _night_containing(
    nights: Sequence[Night], starts: Sequence[datetime], moment: datetime
) -> Night | None:
    index = bisect_right(starts, moment) - 1
    if index < 0 or not nights[index].contains(moment):
        return None
    return nights[index]
