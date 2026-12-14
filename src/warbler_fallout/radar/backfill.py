"""Fetch, profile, and summarize many radar nights, resuming where an earlier run stopped."""

import csv
import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from itertools import islice
from pathlib import Path
from threading import Event
from time import sleep

from warbler_fallout.radar.archive import DownloadOutcome, ListingError, open_url
from warbler_fallout.radar.fetch import fetch_nights
from warbler_fallout.radar.night import Night, nights_between
from warbler_fallout.radar.profile import ProfileOutcome, profile_scans
from warbler_fallout.radar.sites import RadarSite
from warbler_fallout.radar.summary import (
    NIGHT_COLUMNS,
    BinSpacingError,
    DuplicateBinError,
    NightSummary,
    VptsValueError,
    night_row,
    summarize_night,
    summarize_nights,
)
from warbler_fallout.radar.vol2bird import DockerError, run_vol2bird
from warbler_fallout.radar.vpts import VptsHeaderError, VptsRowError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Season:
    name: str
    first_month: int
    first_day: int
    last_month: int
    last_day: int

    def nights(self, site: RadarSite, year: int) -> Iterator[Night]:
        first = date(year, self.first_month, self.first_day)
        last = date(year, self.last_month, self.last_day)
        return nights_between(site, first, last)


SEASONS = (Season("spring", 4, 15, 6, 10), Season("fall", 8, 10, 10, 15))
# A night is run only this long after it ends, so the archive holds all its scans. A night
# run early would be marked done with its late scans missing, and never run again.
ARCHIVE_LAG = timedelta(days=1)
# A few scans per night are truncated archive files vol2bird cannot read; only a larger share
# is worth a second look.
UNPROFILED_FLAG_PERCENT = 10


class ScanDownloadError(Exception):
    def __init__(self, night: Night, failed: int) -> None:
        super().__init__(
            f"radar backfill: {failed} scans of {night.site.id} night of {night.local_date} "
            "failed to download"
        )
        self.night = night
        self.failed = failed


_NIGHT_ERRORS = (
    ListingError,
    ScanDownloadError,
    DockerError,
    VptsHeaderError,
    VptsRowError,
    VptsValueError,
    BinSpacingError,
    DuplicateBinError,
)

type Fetcher = Callable[[Night, Path], tuple[Path, ...]]
# Returns how many scans have no profile.
type NightProfiler = Callable[[Sequence[Path], Path], int]
type Summarizer = Callable[[Night, Path], NightSummary]


@dataclass(frozen=True)
class NightSteps:
    fetch: Fetcher
    profile: NightProfiler
    summarize: Summarizer


@dataclass(frozen=True)
class BackfillPaths:
    scans: Path
    out: Path

    def profiles(self, night: Night) -> Path:
        return self.out / night.site.id / "profiles" / f"{night.local_date}.csv"

    def done_marker(self, night: Night) -> Path:
        """The night's summary row; its presence marks the night done."""
        return self.out / night.site.id / "done" / f"{night.local_date}.csv"

    def table(self, site_id: str) -> Path:
        return self.out / site_id / "nights.csv"


class NightStatus(StrEnum):
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class NightResult:
    """@param notes: reasons the night failed or is flagged.
    @param remarks: what the run log reports about a night without flagging it.
    """

    night: Night
    status: NightStatus
    notes: tuple[str, ...] = ()
    remarks: tuple[str, ...] = ()

    @property
    def is_flagged(self) -> bool:
        return self.status is NightStatus.DONE and bool(self.notes)


def season_nights(
    sites: Iterable[RadarSite], years: Iterable[int], seasons: Iterable[Season]
) -> tuple[Night, ...]:
    """Each night of each season, year, and site, once, by site then date."""
    nights = {
        night
        for site in sites
        for year in years
        for season in seasons
        for night in season.nights(site, year)
    }
    return tuple(sorted(nights, key=lambda night: (night.site.id, night.local_date)))


def ended_nights(nights: Iterable[Night], now: datetime) -> tuple[Night, ...]:
    """The nights that ended at least ``ARCHIVE_LAG`` before ``now``."""
    return tuple(night for night in nights if night.end + ARCHIVE_LAG <= now)


def pending_nights(nights: Sequence[Night], paths: BackfillPaths) -> tuple[Night, ...]:
    return tuple(night for night in nights if not paths.done_marker(night).exists())


def backfill_nights(
    nights: Sequence[Night],
    steps: NightSteps,
    paths: BackfillPaths,
    *,
    keep_scans: bool,
    workers: int,
    on_result: Callable[[NightResult], None],
    stop: Event,
) -> None:
    """Run each night on one of ``workers`` threads, passing each result to ``on_result``.

    Once ``stop`` is set, no new night starts and the nights in progress finish. An error
    does the same before it propagates. A KeyboardInterrupt propagates at once, leaving the
    nights in progress to run on unwaited.
    """
    queue = iter(nights)
    pool = ThreadPoolExecutor(max_workers=workers)

    def start(count: int) -> set[Future[NightResult]]:
        return {
            pool.submit(backfill_night, night, steps, paths, keep_scans=keep_scans)
            for night in islice(queue, count)
        }

    running = start(workers)
    try:
        while running:
            finished = next(as_completed(running))
            running.remove(finished)
            on_result(finished.result())
            if not stop.is_set():
                running |= start(1)
    except Exception:
        for future in as_completed(running):
            if _finished_cleanly(future):
                on_result(future.result())
        raise
    finally:
        # Never joins: after a KeyboardInterrupt the nights in progress are abandoned.
        pool.shutdown(wait=False)


def _finished_cleanly(future: Future[NightResult]) -> bool:
    return future.done() and not future.cancelled() and future.exception() is None


def backfill_night(
    night: Night, steps: NightSteps, paths: BackfillPaths, *, keep_scans: bool
) -> NightResult:
    """Fetch, profile, and summarize one night, then mark it done.

    A failed step leaves no done marker, so the next run retries the night. Scans stay on
    disk until the night is done, so a retry profiles only the scans not yet in its profiles.
    """
    profiles = paths.profiles(night)
    try:
        scans = steps.fetch(night, paths.scans)
        unprofiled = steps.profile(scans, profiles) if scans else 0
        summary = steps.summarize(night, profiles)
    except _NIGHT_ERRORS as err:
        return NightResult(night, NightStatus.FAILED, (str(err),))
    _write_rows(paths.done_marker(night), [night_row(summary)])
    if not keep_scans:
        for scan in scans:
            scan.unlink(missing_ok=True)
    return _done_result(night, summary, unprofiled, len(scans))


def write_tables(paths: BackfillPaths, site_ids: Iterable[str]) -> None:
    """Rewrite each site's nightly table from every night it has marked done."""
    for site_id in site_ids:
        markers = sorted((paths.out / site_id / "done").glob("*.csv"))
        if markers:
            _write_rows(paths.table(site_id), [row for m in markers for row in _read_rows(m)])


def write_run_log(
    out: Path, started: datetime, already_done: int, to_run: int, results: Sequence[NightResult]
) -> Path:
    """A short log of the run: counts, then each flagged or failed night with its reasons,
    then each night's remarks.

    @param to_run: how many nights the run set out to run; fewer results mean it stopped early.
    """
    done = [result for result in results if result.status is NightStatus.DONE]
    ordered = sorted(results, key=lambda r: (r.night.site.id, r.night.local_date))
    not_run = to_run - len(results)
    lines = [
        f"radar backfill started {started:%Y-%m-%dT%H:%M:%SZ}",
        f"{len(done)} done ({sum(r.is_flagged for r in done)} flagged), "
        f"{already_done} already done, "
        f"{sum(r.status is NightStatus.FAILED for r in results)} failed",
        *([f"stopped early: {not_run} nights not run"] if not_run else []),
        *(
            f"{r.night.site.id} {r.night.local_date} "
            f"{'flagged' if r.status is NightStatus.DONE else r.status}: {'; '.join(r.notes)}"
            for r in ordered
            if r.notes
        ),
        *(
            f"{r.night.site.id} {r.night.local_date} note: {'; '.join(r.remarks)}"
            for r in ordered
            if r.remarks
        ),
    ]
    log = out / f"backfill-{started:%Y%m%dT%H%M%SZ}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(lines) + "\n")
    return log


def fetch_night(night: Night, data_dir: Path) -> tuple[Path, ...]:
    """Download the night's scans and return where each one is saved.

    @throws ListingError: an archive day folder could not be listed.
    @throws ScanDownloadError: a scan failed to download.
    """
    results = tuple(fetch_nights((night,), data_dir, open_url, sleep))
    failed = sum(result.outcome is DownloadOutcome.FAILED for result in results)
    if failed:
        raise ScanDownloadError(night, failed)
    return tuple(result.scan.local_path(data_dir) for result in results)


def profile_night(scans: Sequence[Path], out: Path) -> int:
    return sum(
        result.outcome is ProfileOutcome.FAILED
        for result in profile_scans(scans, out, run_vol2bird)
    )


def summarize_night_profiles(night: Night, profiles: Path) -> NightSummary:
    if not profiles.exists():
        return summarize_night(night, ())
    (summary,) = summarize_nights(profiles, night.site, night.local_date, night.local_date)
    return summary


NIGHT_STEPS = NightSteps(fetch_night, profile_night, summarize_night_profiles)


def _done_result(night: Night, summary: NightSummary, unprofiled: int, scans: int) -> NightResult:
    """Flag the night for scans with no profile only above ``UNPROFILED_FLAG_PERCENT`` of its
    scans; fewer become a remark."""
    note = f"no profile from {unprofiled} of {scans} scans"
    if 100 * unprofiled > UNPROFILED_FLAG_PERCENT * scans:
        return NightResult(night, NightStatus.DONE, (*_notes(summary), note))
    return NightResult(night, NightStatus.DONE, _notes(summary), (note,) if unprofiled else ())


def _notes(summary: NightSummary) -> tuple[str, ...]:
    notes = []
    if summary.is_gappy:
        expected = _count(summary.expected_scans)
        notes.append(f"gap: {summary.scans} of about {expected} expected scans")
    if summary.is_rainy:
        notes.append(f"rain: {summary.rain_scans} of {summary.scans} scans rain-dominated")
    return tuple(notes)


def _count(value: float | None) -> str:
    return "?" if value is None else str(round(value))


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _write_rows(path: Path, rows: Sequence[dict[str, str]]) -> None:
    """Write through a temporary file so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    with partial.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=NIGHT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    partial.replace(path)
