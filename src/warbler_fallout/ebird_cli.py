"""`warbler-fallout ebird` commands."""

import argparse
import sys
from datetime import date
from pathlib import Path

from warbler_fallout.ebird import (
    EbdMissingColumnError,
    EbdValueError,
    MorningFilter,
    build_mornings,
    write_mornings,
)
from warbler_fallout.ebird_synth import (
    DEFAULT_SEED,
    SightingsMissingColumnError,
    SightingsRowShapeError,
    SightingsValueError,
    write_synthetic_ebd,
)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    ebird = commands.add_parser("ebird", help="Read eBird Basic Dataset downloads.")
    ebird_commands = ebird.add_subparsers(dest="ebird_command", required=True)
    mornings = ebird_commands.add_parser(
        "mornings",
        help="Per-location, per-morning warbler measures adjusted for birder effort.",
    )
    mornings.add_argument("--obs", type=Path, required=True, help="EBD observations file")
    mornings.add_argument("--sampling", type=Path, required=True, help="EBD sampling event file")
    mornings.add_argument(
        "--counties",
        type=_county_codes,
        required=True,
        help="Comma-separated eBird county codes, e.g. US-MN-053,US-MN-123",
    )
    mornings.add_argument("--start", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    mornings.add_argument("--end", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    mornings.add_argument("--out", type=Path, required=True, help="Output CSV path")
    mornings.set_defaults(handler=_run_mornings)
    synth = ebird_commands.add_parser(
        "synth",
        help="Synthetic EBD files with invented effort from a sighting list, for pipeline tests.",
    )
    synth.add_argument(
        "--sightings",
        type=Path,
        required=True,
        help="CSV with observer_key, location_key, county_code, observation_date, "
        "common_name, scientific_name, count",
    )
    synth.add_argument("--out-dir", type=Path, required=True, help="Output directory")
    synth.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help=f"Effort seed (default {DEFAULT_SEED})"
    )
    synth.set_defaults(handler=_run_synth)


def _county_codes(value: str) -> frozenset[str]:
    codes = frozenset(code.strip() for code in value.split(",") if code.strip())
    if not codes:
        raise argparse.ArgumentTypeError("expected at least one county code")
    return codes


def _run_mornings(args: argparse.Namespace) -> int:
    if args.end < args.start:
        sys.stderr.write("warbler-fallout ebird mornings: --end is before --start\n")
        return 2
    morning_filter = MorningFilter(counties=args.counties, start=args.start, end=args.end)
    try:
        mornings = build_mornings(args.obs, args.sampling, morning_filter)
        attribution = write_mornings(args.out, mornings)
    except (OSError, EbdMissingColumnError, EbdValueError) as err:
        sys.stderr.write(f"warbler-fallout ebird mornings: {err}\n")
        return 1
    sys.stdout.write(f"Wrote {len(mornings)} mornings to {args.out} (credit: {attribution})\n")
    return 0


def _run_synth(args: argparse.Namespace) -> int:
    try:
        result = write_synthetic_ebd(args.sightings, args.out_dir, args.seed)
    except (
        OSError,
        UnicodeDecodeError,
        SightingsMissingColumnError,
        SightingsRowShapeError,
        SightingsValueError,
    ) as err:
        sys.stderr.write(f"warbler-fallout ebird synth: {err}\n")
        return 1
    sys.stdout.write(
        f"Wrote {result.sightings} sightings on {result.checklists} synthetic checklists "
        f"to {result.obs} and {result.sampling} (credit: {result.attribution})\n"
    )
    return 0
