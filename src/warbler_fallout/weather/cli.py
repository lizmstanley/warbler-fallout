import argparse
from datetime import UTC, date, datetime
from pathlib import Path

from warbler_fallout.weather.download import PoliteDownloader
from warbler_fallout.weather.nights import nights_weather, write_csv

CACHE_DIR = Path("data/iem")
# IEM answers requests a bare second apart with HTTP 429.
MIN_INTERVAL_S = 2.0


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    weather = commands.add_parser("weather", help="Overnight weather at Minneapolis-St. Paul.")
    actions = weather.add_subparsers(dest="weather_command", required=True)
    nights = actions.add_parser(
        "nights", help="Summarize each night's hourly airport weather (MSP) to a CSV file."
    )
    nights.add_argument("--start", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    nights.add_argument("--end", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    nights.add_argument("--out", type=Path, required=True, help="CSV file to write")
    nights.set_defaults(handler=_run_nights, parser=nights)


def _run_nights(args: argparse.Namespace) -> int:
    start: date = args.start
    end: date = args.end
    if start > end:
        args.parser.error(f"--start {start} is after --end {end}")
    nights = nights_weather(
        start, end, CACHE_DIR, PoliteDownloader(MIN_INTERVAL_S), datetime.now(UTC)
    )
    out_path: Path = args.out
    partial = out_path.with_name(f"{out_path.name}.partial")
    try:
        with partial.open("w", encoding="utf-8", newline="") as out:
            write_csv(nights, out)
        partial.replace(out_path)
    finally:
        partial.unlink(missing_ok=True)
    return 0
