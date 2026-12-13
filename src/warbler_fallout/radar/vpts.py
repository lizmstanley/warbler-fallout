"""vol2bird vertical profiles as VPTS CSV 1.1 rows (https://aloftdata.eu/vpts-csv/)."""

import csv
import io
import math
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

VPTS_COLUMNS = (
    "radar",
    "datetime",
    "height",
    "height_reference",
    "u",
    "v",
    "w",
    "ff",
    "dd",
    "sd_vvp",
    "gap",
    "eta",
    "dens",
    "dbz",
    "dbz_all",
    "n",
    "n_dbz",
    "n_all",
    "n_dbz_all",
    "rcs",
    "sd_vvp_threshold",
    "vcp",
    "radar_latitude",
    "radar_longitude",
    "radar_height",
    "radar_wavelength",
    "source_file",
)

# VPTS column -> ODIM quantity in a vol2bird profile.
_PROFILE_QUANTITIES = {
    "height": "HGHT",
    "u": "u",
    "v": "v",
    "w": "w",
    "ff": "ff",
    "dd": "dd",
    "sd_vvp": "sd_vvp",
    "gap": "gap",
    "eta": "eta",
    "dens": "dens",
    "dbz": "dbz",
    "dbz_all": "DBZH",
    "n": "n",
    "n_dbz": "n_dbz",
    "n_all": "n_all",
    "n_dbz_all": "n_dbz_all",
}
_INTEGER_COLUMNS = frozenset({"n", "n_dbz", "n_all", "n_dbz_all"})
# vol2bird adds the antenna height to each gate's height, so its bins count from sea level:
# at KMPX (antenna 288 m) the 0-200 m bin is always empty.
_HEIGHT_REFERENCE = "sea"
# vol2bird can stamp second 60 (seen on KMPX 2024-04-16), which datetime cannot hold.
_NOMINAL_TIME = re.compile(r"(?P<minute>[0-9]{12})(?P<second>[0-5][0-9]|60)")


class ProfileFormatError(Exception):
    def __init__(self, path: Path, missing: str) -> None:
        super().__init__(f"vpts: profile {path} lacks {missing}")
        self.path = path
        self.missing = missing


class VptsHeaderError(Exception):
    def __init__(self, path: Path, header: list[str]) -> None:
        super().__init__(f"vpts: {path} does not start with the VPTS CSV 1.1 header")
        self.path = path
        self.header = header


class VptsRowError(Exception):
    def __init__(self, path: Path, line: int) -> None:
        super().__init__(f"vpts: {path} line {line} does not have one cell per column")
        self.path = path
        self.line = line


def recorded_source_files(out: Path) -> frozenset[str]:
    """The ``source_file`` of every row already in ``out``; empty when ``out`` does not exist."""
    if not out.exists():
        return frozenset()
    with out.open(newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            return frozenset()
        _check_header(out, header)
        source_index = VPTS_COLUMNS.index("source_file")
        return frozenset(row[source_index] for row in reader)


def read_rows(path: Path) -> Iterator[dict[str, str]]:
    """Each row of a VPTS CSV 1.1 file, keyed by column.

    @throws VptsHeaderError: ``path`` holds something other than VPTS CSV 1.1.
    @throws VptsRowError: a row has more or fewer cells than the header.
    """
    with path.open(newline="") as handle:
        reader = csv.reader(handle)
        _check_header(path, next(reader, []))
        for row in reader:
            if len(row) != len(VPTS_COLUMNS):
                raise VptsRowError(path, reader.line_num)
            yield dict(zip(VPTS_COLUMNS, row, strict=True))


def append_profile(out: Path, profile: Path, source_file: str) -> int:
    """Append one row per altitude bin of a vol2bird ODIM HDF5 ``profile`` to ``out``.

    @param source_file: the ``source_file`` value, the scan's file name.
    @returns: the number of rows written.
    @throws ProfileFormatError: the profile lacks a quantity or attribute VPTS needs.
    @throws VptsHeaderError: ``out`` holds something other than VPTS CSV 1.1.
    """
    rows = list(_profile_rows(profile, source_file))
    buffer = io.StringIO()
    csv.DictWriter(buffer, fieldnames=VPTS_COLUMNS, lineterminator="\n").writerows(rows)
    needs_header = not _has_header(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", newline="") as handle:
        if needs_header:
            handle.write(",".join(VPTS_COLUMNS) + "\n")
        # One write per scan, so an interrupted run leaves whole scans.
        handle.write(buffer.getvalue())
    return len(rows)


def _has_header(out: Path) -> bool:
    if not out.exists():
        return False
    with out.open(newline="") as handle:
        header = next(csv.reader(handle), None)
    if header is None:
        return False
    _check_header(out, header)
    return True


def _check_header(out: Path, header: list[str]) -> None:
    if tuple(header) != VPTS_COLUMNS:
        raise VptsHeaderError(out, header)


def _profile_rows(path: Path, source_file: str) -> Iterator[dict[str, str]]:
    try:
        with h5py.File(path, "r") as profile:
            constants = _constant_columns(path, profile, source_file)
            columns = _quantity_columns(path, profile)
    # h5py raises OSError on a file it cannot open and KeyError on a missing group or attribute.
    except (OSError, KeyError) as err:
        raise ProfileFormatError(path, f"a readable ODIM HDF5 profile ({err})") from err
    for index in range(len(columns["height"])):
        yield constants | {name: values[index] for name, values in columns.items()}


def _constant_columns(path: Path, profile: h5py.File, source_file: str) -> dict[str, str]:
    what = _attributes(path, profile, "what")
    where = _attributes(path, profile, "where")
    how = _attributes(path, profile, "how")
    nominal = _nominal_time(path, f"{_text(path, what, 'date')}{_text(path, what, 'time')}")
    return {
        "radar": _radar_id(path, _text(path, what, "source")),
        "datetime": nominal.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "height_reference": _HEIGHT_REFERENCE,
        "rcs": _number(_attribute(path, how, "rcs_bird")),
        "sd_vvp_threshold": _number(_attribute(path, how, "sd_vvp_thresh")),
        "vcp": str(int(_attribute(path, how, "vcp"))),
        "radar_latitude": _number(_attribute(path, where, "lat")),
        "radar_longitude": _number(_attribute(path, where, "lon")),
        "radar_height": _number(_attribute(path, where, "height")),
        "radar_wavelength": _number(_attribute(path, how, "wavelength")),
        "source_file": source_file,
    }


def _nominal_time(path: Path, stamp: str) -> datetime:
    invalid = ProfileFormatError(
        path, f"a valid nominal time in what/date and what/time, not {stamp}"
    )
    parts = _NOMINAL_TIME.fullmatch(stamp)
    if parts is None:
        raise invalid
    try:
        minute = datetime.strptime(parts["minute"], "%Y%m%d%H%M").replace(tzinfo=UTC)
    except ValueError as err:
        raise invalid from err
    return minute + timedelta(seconds=int(parts["second"]))


def _quantity_columns(path: Path, profile: h5py.File) -> dict[str, list[str]]:
    by_quantity: dict[str, h5py.Group] = {}
    for name, group in profile["dataset1"].items():
        if name.startswith("data"):
            by_quantity[_text(path, group["what"].attrs, "quantity")] = group
    columns: dict[str, list[str]] = {}
    for column, quantity in _PROFILE_QUANTITIES.items():
        group = by_quantity.get(quantity)
        if group is None:
            raise ProfileFormatError(path, f"quantity {quantity}")
        columns[column] = _formatted(column, group)
    return columns


def _formatted(column: str, group: h5py.Group) -> list[str]:
    attributes = group["what"].attrs
    gain = float(attributes["gain"])
    offset = float(attributes["offset"])
    nodata = float(attributes["nodata"])
    undetect = float(attributes["undetect"])
    values = [float(raw) for raw in np.asarray(group["data"]).reshape(-1)]
    return [_cell(column, raw, gain, offset, nodata, undetect) for raw in values]


def _cell(
    column: str, raw: float, gain: float, offset: float, nodata: float, undetect: float
) -> str:
    # VPTS CSV: no data is empty, measured but nothing detected is NaN.
    if raw == nodata or math.isnan(raw):
        return ""
    if raw == undetect:
        return "NaN"
    value = raw * gain + offset
    if column == "gap":
        return "TRUE" if value else "FALSE"
    if column in _INTEGER_COLUMNS:
        return str(round(value))
    return _number(value)


def _number(value: float) -> str:
    # vol2bird computes in single precision; the shortest float32 form drops float64 noise.
    return str(np.float32(value))


def _radar_id(path: Path, source: str) -> str:
    fields = dict(item.split(":", 1) for item in source.split(",") if ":" in item)
    for key in ("NOD", "RAD"):
        if key in fields:
            return fields[key]
    raise ProfileFormatError(path, "a NOD or RAD radar identifier in what/source")


def _attributes(path: Path, profile: h5py.File, group: str) -> h5py.AttributeManager:
    if group not in profile:
        raise ProfileFormatError(path, f"group {group}")
    return profile[group].attrs


def _attribute(path: Path, attributes: Mapping[str, object], name: str) -> float:
    value = attributes.get(name)
    if not isinstance(value, int | float | np.number):
        raise ProfileFormatError(path, f"attribute {name}")
    return float(value)


def _text(path: Path, attributes: Mapping[str, object], name: str) -> str:
    value = attributes.get(name)
    if not isinstance(value, bytes | str):
        raise ProfileFormatError(path, f"attribute {name}")
    return value.decode() if isinstance(value, bytes) else value
