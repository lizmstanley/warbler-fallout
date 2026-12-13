"""Command-line entry point."""

import argparse
import logging
from collections.abc import Callable, Sequence

from warbler_fallout import ebird_cli
from warbler_fallout.radar import cli as radar_cli
from warbler_fallout.weather import cli as weather_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="warbler-fallout",
        description="Forecast warbler fallouts in the Minneapolis-St. Paul area.",
    )
    commands = parser.add_subparsers(dest="command")
    ebird_cli.register(commands)
    weather_cli.register(commands)
    radar_cli.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], int] | None = getattr(args, "handler", None)
    if handler is None:
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return handler(args)
