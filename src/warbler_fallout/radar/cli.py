"""The ``radar`` command group."""

import argparse
import logging
from collections import Counter
from datetime import date
from pathlib import Path
from time import sleep

from warbler_fallout.radar.archive import DownloadOutcome, ListingError, open_url
from warbler_fallout.radar.fetch import fetch_nights
from warbler_fallout.radar.night import Night, nights_between
from warbler_fallout.radar.sites import SITES, RadarSite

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
