"""Command-line entry point."""

import argparse
from collections.abc import Callable, Sequence

from warbler_fallout import ebird_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="warbler-fallout",
        description="Forecast warbler fallouts in the Minneapolis-St. Paul area.",
    )
    commands = parser.add_subparsers(dest="command")
    ebird_cli.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], int] | None = getattr(args, "handler", None)
    if handler is None:
        return 0
    return handler(args)
