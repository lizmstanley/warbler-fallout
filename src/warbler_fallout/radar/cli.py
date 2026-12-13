"""The ``radar`` command group."""

import argparse
import csv
import logging
from collections import Counter
from datetime import date
from pathlib import Path
from time import sleep

from warbler_fallout.radar.archive import DownloadOutcome, ListingError, open_url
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
from warbler_fallout.radar.vol2bird import DockerError, ensure_image, run_vol2bird
from warbler_fallout.radar.vpts import ProfileFormatError, VptsHeaderError, VptsRowError

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = Path("data/nexrad")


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
    except (DockerError, ProfileFormatError) as err:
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
            logger.error("radar profile: vol2bird made no profile from %s", result.scan)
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
