"""Turn local volume scans into VPTS CSV vertical profiles of birds aloft."""

import logging
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import groupby
from pathlib import Path

from warbler_fallout.radar.archive import VOLUME_SCAN_NAME
from warbler_fallout.radar.vpts import ProfileFormatError, append_profile, recorded_source_files

logger = logging.getLogger(__name__)

type Profiler = Callable[[Path, Sequence[str], Path], Mapping[str, Path]]


class ProfileOutcome(StrEnum):
    PROFILED = "profiled"
    ALREADY_PRESENT = "already present"
    FAILED = "failed"


@dataclass(frozen=True)
class ProfileResult:
    scan: Path
    outcome: ProfileOutcome
    rows: int = 0


class ScanPathNotFoundError(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__(f"radar profile: {path} does not exist")
        self.path = path


def find_scans(paths: Iterable[Path]) -> tuple[Path, ...]:
    """Each named file and every volume scan under each named folder, sorted by file name.

    Rows name their scan by file name, so of two scans with one name only the first is kept.

    @throws ScanPathNotFoundError: a named path does not exist.
    """
    by_name: dict[str, Path] = {}
    for path in paths:
        if not path.exists():
            raise ScanPathNotFoundError(path)
        found = (
            sorted(
                candidate
                for candidate in path.rglob("*")
                if candidate.is_file() and VOLUME_SCAN_NAME.fullmatch(candidate.name)
            )
            if path.is_dir()
            else [path]
        )
        for scan in found:
            by_name.setdefault(scan.name, scan)
    return tuple(by_name[name] for name in sorted(by_name))


def profile_scans(scans: Sequence[Path], out: Path, profiler: Profiler) -> Iterator[ProfileResult]:
    """Profile each scan not yet in ``out`` and append its rows, one profiler run per folder.

    A scan counts as present when a row in ``out`` names its file. A scan fails when vol2bird
    makes no profile from it or its profile cannot be converted to rows.
    """
    recorded = recorded_source_files(out)
    pending = []
    for scan in scans:
        if scan.name in recorded:
            yield ProfileResult(scan, ProfileOutcome.ALREADY_PRESENT)
        else:
            pending.append(scan)
    for folder, batch in groupby(sorted(pending, key=lambda scan: scan.parent), lambda s: s.parent):
        yield from _profile_folder(folder, tuple(batch), out, profiler)


def _profile_folder(
    folder: Path, scans: Sequence[Path], out: Path, profiler: Profiler
) -> Iterator[ProfileResult]:
    with tempfile.TemporaryDirectory(prefix="vol2bird-") as profile_dir:
        profiles = profiler(folder, [scan.name for scan in scans], Path(profile_dir))
        for scan in scans:
            profile = profiles.get(scan.name)
            if profile is None:
                yield ProfileResult(scan, ProfileOutcome.FAILED)
                continue
            try:
                rows = append_profile(out, profile, scan.name)
            except ProfileFormatError as err:
                logger.warning("%s", err)
                yield ProfileResult(scan, ProfileOutcome.FAILED)
                continue
            yield ProfileResult(scan, ProfileOutcome.PROFILED, rows)
