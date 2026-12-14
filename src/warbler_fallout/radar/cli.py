"""The ``radar`` command group."""

import argparse
import csv
import logging
import os
import signal
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Event
from time import sleep
from types import FrameType
from typing import NoReturn

from warbler_fallout.radar.archive import DownloadOutcome, ListingError, open_url
from warbler_fallout.radar.backfill import (
    ARCHIVE_LAG,
    NIGHT_STEPS,
    SEASONS,
    BackfillPaths,
    NightResult,
    NightStatus,
    backfill_nights,
    ended_nights,
    pending_nights,
    season_nights,
    write_run_log,
    write_tables,
)
from warbler_fallout.radar.fetch import fetch_nights
from warbler_fallout.radar.night import Night, nights_between
from warbler_fallout.radar.profile import (
    ProfileOutcome,
    ScanPathNotFoundError,
    find_scans,
    profile_scans,
)
from warbler_fallout.radar.sites import SITES, RadarSite
from warbler_fallout.radar.summary import (
    NIGHT_COLUMNS,
    BinSpacingError,
    DuplicateBinError,
    NightSummary,
    VptsValueError,
    night_row,
    summarize_nights,
)
from warbler_fallout.radar.vol2bird import (
    DockerError,
    ensure_image,
    run_vol2bird,
    stop_containers,
)
from warbler_fallout.radar.vpts import VptsHeaderError, VptsRowError

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = Path("data/nexrad")
DEFAULT_BACKFILL_DIR = Path("output/radar")
DEFAULT_WORKERS = 2
_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    radar = commands.add_parser("radar", help="NEXRAD weather radar data")
    radar_commands = radar.add_subparsers(dest="radar_command", required=True)
    fetch = radar_commands.add_parser(
        "fetch",
        help="save a site's scans from sunset to sunrise for each night in a date range",
    )
    fetch.add_argument("--site", required=True, type=str.upper, choices=sorted(SITES))
    fetch.add_argument(
        "--start", required=True, type=date.fromisoformat, help="first night, YYYY-MM-DD"
    )
    fetch.add_argument(
        "--end", required=True, type=date.fromisoformat, help="last night, YYYY-MM-DD"
    )
    fetch.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"folder for scans (default: {DEFAULT_DATA_DIR})",
    )
    fetch.set_defaults(handler=_run_fetch)
    profile = radar_commands.add_parser(
        "profile",
        help="run vol2bird in Docker on scans and append vertical profiles to a VPTS CSV file",
    )
    profile.add_argument(
        "scans", nargs="+", type=Path, help="scan files, or folders searched for scans"
    )
    profile.add_argument("--out", required=True, type=Path, help="VPTS CSV file to append to")
    profile.set_defaults(handler=_run_profile)
    nights = radar_commands.add_parser(
        "nights",
        help="summarize a site's VPTS CSV profiles as one row per night in a date range",
    )
    nights.add_argument("--profiles", required=True, type=Path, help="VPTS CSV file to read")
    nights.add_argument("--site", required=True, type=str.upper, choices=sorted(SITES))
    nights.add_argument(
        "--start", required=True, type=date.fromisoformat, help="first night, YYYY-MM-DD"
    )
    nights.add_argument(
        "--end", required=True, type=date.fromisoformat, help="last night, YYYY-MM-DD"
    )
    nights.add_argument("--out", required=True, type=Path, help="CSV file to write")
    nights.set_defaults(handler=_run_nights)
    _register_backfill(radar_commands)


def _register_backfill(
    radar_commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    backfill = radar_commands.add_parser(
        "backfill",
        help="fetch, profile, and summarize every night of migration seasons, resumably",
    )
    backfill.add_argument(
        "--sites",
        nargs="+",
        type=str.upper,
        choices=sorted(SITES),
        default=sorted(SITES),
        help="radars (default: all four)",
    )
    backfill.add_argument("--years", nargs="+", required=True, type=int, help="years to run")
    backfill.add_argument(
        "--season",
        choices=[*(season.name for season in SEASONS), "both"],
        default="both",
        help="spring is April 15 to June 10, fall August 10 to October 15 (default: both)",
    )
    backfill.add_argument(
        "--keep-scans", action="store_true", help="keep raw scans after a night is done"
    )
    backfill.add_argument(
        "--workers",
        type=_positive_int,
        default=DEFAULT_WORKERS,
        help=f"nights run at once (default: {DEFAULT_WORKERS})",
    )
    backfill.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"folder for scans (default: {DEFAULT_DATA_DIR})",
    )
    backfill.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_BACKFILL_DIR,
        help=f"folder for profiles, nightly tables, and run logs (default: {DEFAULT_BACKFILL_DIR})",
    )
    backfill.set_defaults(handler=_run_backfill)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is not a positive whole number")
    return value


def _run_fetch(args: argparse.Namespace) -> int:
    site: RadarSite = SITES[args.site]
    start: date = args.start
    end: date = args.end
    data_dir: Path = args.data_dir
    if end < start:
        logger.error("radar fetch: --end %s is before --start %s", end, start)
        return 2
    nights = tuple(nights_between(site, start, end))
    tallies: Counter[tuple[date, DownloadOutcome]] = Counter()
    listing_failed = False
    try:
        for result in fetch_nights(nights, data_dir, open_url, sleep):
            tallies[(result.night.local_date, result.outcome)] += 1
    except ListingError as err:
        logger.error("radar fetch: %s; nights below may be incomplete", err)
        listing_failed = True
    for night in nights:
        _report_night(night, tallies)
    failed = sum(
        count for (_, outcome), count in tallies.items() if outcome is DownloadOutcome.FAILED
    )
    return 1 if failed or listing_failed else 0


def _report_night(night: Night, tallies: Counter[tuple[date, DownloadOutcome]]) -> None:
    zone = night.site.zone
    logger.info(
        "%s night of %s (%s to %s): %d downloaded, %d already present, %d failed",
        night.site.id,
        night.local_date,
        night.start.astimezone(zone).strftime("%H:%M %Z"),
        night.end.astimezone(zone).strftime("%H:%M %Z"),
        tallies[(night.local_date, DownloadOutcome.DOWNLOADED)],
        tallies[(night.local_date, DownloadOutcome.ALREADY_PRESENT)],
        tallies[(night.local_date, DownloadOutcome.FAILED)],
    )


def _run_profile(args: argparse.Namespace) -> int:
    out: Path = args.out
    try:
        scans = find_scans(args.scans)
        tallies, rows = _profile(scans, out)
    except (ScanPathNotFoundError, VptsHeaderError) as err:
        logger.error("%s", err)
        return 2
    except DockerError as err:
        logger.error("%s; scans profiled before this are kept in %s", err, out)
        return 1
    if not scans:
        logger.error("radar profile: no volume scans found")
        return 2
    logger.info(
        "radar profile: %d scans profiled (%d rows), %d already in %s, %d failed",
        tallies[ProfileOutcome.PROFILED],
        rows,
        tallies[ProfileOutcome.ALREADY_PRESENT],
        out,
        tallies[ProfileOutcome.FAILED],
    )
    return 1 if tallies[ProfileOutcome.FAILED] else 0


def _profile(scans: tuple[Path, ...], out: Path) -> tuple[Counter[ProfileOutcome], int]:
    tallies: Counter[ProfileOutcome] = Counter()
    rows = 0
    if not scans:
        return tallies, rows
    ensure_image()
    for result in profile_scans(scans, out, run_vol2bird):
        tallies[result.outcome] += 1
        rows += result.rows
        if result.outcome is ProfileOutcome.FAILED:
            logger.error("radar profile: no profile from %s", result.scan)
    return tallies, rows


def _run_nights(args: argparse.Namespace) -> int:
    profiles: Path = args.profiles
    out: Path = args.out
    start: date = args.start
    end: date = args.end
    if end < start:
        logger.error("radar nights: --end %s is before --start %s", end, start)
        return 2
    if not profiles.is_file():
        logger.error("radar nights: %s does not exist", profiles)
        return 2
    if out.exists() and out.samefile(profiles):
        logger.error("radar nights: --out %s would replace the profiles it reads", out)
        return 2
    try:
        summaries = tuple(summarize_nights(profiles, SITES[args.site], start, end))
    except (
        VptsHeaderError,
        VptsRowError,
        VptsValueError,
        BinSpacingError,
        DuplicateBinError,
    ) as err:
        logger.error("%s", err)
        return 2
    _write_nights(out, summaries)
    logger.info(
        "radar nights: %d nights written to %s, %d flagged for gaps, %d flagged for rain",
        len(summaries),
        out,
        sum(summary.is_gappy for summary in summaries),
        sum(summary.is_rainy for summary in summaries),
    )
    return 0


def _write_nights(out: Path, summaries: tuple[NightSummary, ...]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=NIGHT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(night_row(summary) for summary in summaries)


def _run_backfill(args: argparse.Namespace) -> int:
    seasons = [season for season in SEASONS if args.season in (season.name, "both")]
    in_range = season_nights((SITES[site_id] for site_id in args.sites), args.years, seasons)
    nights = ended_nights(in_range, datetime.now(UTC))
    if len(nights) < len(in_range):
        logger.info(
            "radar backfill: leaving out %d nights that have not ended at least %d day(s) ago",
            len(in_range) - len(nights),
            ARCHIVE_LAG.days,
        )
    paths = BackfillPaths(scans=args.data_dir, out=args.out_dir)
    return _backfill(nights, paths, keep_scans=args.keep_scans, workers=args.workers)


def _backfill(
    nights: tuple[Night, ...], paths: BackfillPaths, *, keep_scans: bool, workers: int
) -> int:
    started = datetime.now(UTC)
    pending = pending_nights(nights, paths)
    logger.info(
        "radar backfill: %d nights in range, %d already done, %d to run",
        len(nights),
        len(nights) - len(pending),
        len(pending),
    )
    if pending:
        try:
            ensure_image()
        except DockerError as err:
            logger.error("%s", err)
            return 2
    results: list[NightResult] = []

    def record(result: NightResult) -> None:
        results.append(result)
        _report_result(result, len(results), len(pending))

    stop = Event()
    try:
        with _stop_on_signals(stop) as signals:
            try:
                backfill_nights(
                    pending,
                    NIGHT_STEPS,
                    paths,
                    keep_scans=keep_scans,
                    workers=workers,
                    on_result=record,
                    stop=stop,
                )
                write_tables(paths, sorted({night.site.id for night in nights}))
            finally:
                run_log = write_run_log(
                    paths.out, started, len(nights) - len(pending), len(pending), results
                )
                logger.info("radar backfill: run log in %s", run_log)
    except KeyboardInterrupt:
        _exit_now(128 + signals[-1])
    if signals:
        return 128 + signals[0]
    return 1 if any(result.status is NightStatus.FAILED for result in results) else 0


@contextmanager
def _stop_on_signals(stop: Event) -> Iterator[list[int]]:
    """While open, a first SIGINT or SIGTERM sets ``stop``; a second removes the vol2bird
    containers and raises KeyboardInterrupt.

    @returns: the signals received, in order.
    """
    signals: list[int] = []

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        signals.append(signum)
        if len(signals) == 1:
            stop.set()
            logger.warning(
                "radar backfill: stopping after the nights in progress; stop again to stop now"
            )
            return
        for each in _STOP_SIGNALS:
            signal.signal(each, signal.SIG_IGN)
        logger.warning("radar backfill: stopping now")
        stop_containers()
        raise KeyboardInterrupt

    previous = {each: signal.signal(each, on_signal) for each in _STOP_SIGNALS}
    try:
        yield signals
    finally:
        for each, handler in previous.items():
            signal.signal(each, handler)


def _exit_now(status: int) -> NoReturn:
    """End the process without joining the worker threads, which may be mid-download."""
    os._exit(status)


def _report_result(result: NightResult, position: int, total: int) -> None:
    log = logger.error if result.status is NightStatus.FAILED else logger.info
    log(
        "radar backfill: [%d/%d] %s night of %s %s%s",
        position,
        total,
        result.night.site.id,
        result.night.local_date,
        "flagged" if result.is_flagged else result.status,
        "".join(f"; {note}" for note in result.notes)
        + "".join(f"; note: {remark}" for remark in result.remarks),
    )
