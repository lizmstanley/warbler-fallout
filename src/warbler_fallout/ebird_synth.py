"""Synthetic EBD files built from a sighting list that has no effort data.

The effort on each checklist is invented, so per-birder-hour rates from this output mean
nothing. It exists to run the morning pipeline at full scale without an EBD download.
"""

import csv
import hashlib
import random
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import TextIO

from warbler_fallout.ebird import (
    COMPLETE,
    COUNT,
    COUNTY,
    DISTANCE,
    DURATION,
    LOCALITY,
    MAX_DISTANCE_KM,
    MAX_DURATION_MINUTES,
    MORNING_ENDS,
    OBSERVATION_DATE,
    OBSERVERS,
    PRESENT_WITHOUT_COUNT,
    PROTOCOL,
    SAMPLING_EVENT,
    SCIENTIFIC_NAME,
    START_TIME,
    STATIONARY,
    TRAVELING,
)

COMMON_NAME = "COMMON NAME"
SIGHTING_COLUMNS = (
    "observer_key",
    "location_key",
    "county_code",
    "observation_date",
    "common_name",
    "scientific_name",
    "count",
)
REQUIRED_VALUES = (
    "observer_key",
    "location_key",
    "county_code",
    "observation_date",
    "scientific_name",
)
OBS_FILE = "synthetic_ebd_obs.txt"
SAMPLING_FILE = "synthetic_ebd_sampling.txt"
ATTRIBUTION_FILE = "synthetic_ebd.attribution.txt"
ATTRIBUTION = (
    "Synthetic EBD-format files with invented effort, built from a sighting list that may "
    "include eBird data. eBird data courtesy of eBird.org, Cornell Lab of Ornithology, Ithaca, "
    "New York. Used under the eBird Data Access Terms: noncommercial use only, and data "
    "derived from it carries the same terms.\n"
)
DEFAULT_SEED = 0
EARLIEST_START_MINUTE = 5 * 60
MIN_DISTANCE_KM = 0.1

# Every EBD header line ends in a tab, so each file has a last column with an empty name.
_CHECKLIST_COLUMNS = (
    "LAST EDITED DATE",
    "COUNTRY",
    "COUNTRY CODE",
    "STATE",
    "STATE CODE",
    "COUNTY",
    COUNTY,
    "IBA CODE",
    "BCR CODE",
    "USFWS CODE",
    "ATLAS BLOCK",
    "LOCALITY",
    LOCALITY,
    "LOCALITY TYPE",
    "LATITUDE",
    "LONGITUDE",
    OBSERVATION_DATE,
    START_TIME,
    "OBSERVER ID",
    "OBSERVER ORCID ID",
    SAMPLING_EVENT,
    "OBSERVATION TYPE",
    "PROTOCOL NAME",
    PROTOCOL,
    "PROJECT NAMES",
    "PROJECT IDENTIFIERS",
    DURATION,
    DISTANCE,
    "EFFORT AREA HA",
    OBSERVERS,
    COMPLETE,
    "GROUP IDENTIFIER",
)
SAMPLING_HEADER = (*_CHECKLIST_COLUMNS, "CHECKLIST COMMENTS", "")
OBS_HEADER = (
    "GLOBAL UNIQUE IDENTIFIER",
    "LAST EDITED DATE",
    "TAXONOMIC ORDER",
    "CATEGORY",
    "TAXON CONCEPT ID",
    COMMON_NAME,
    SCIENTIFIC_NAME,
    "SUBSPECIES COMMON NAME",
    "SUBSPECIES SCIENTIFIC NAME",
    "EXOTIC CODE",
    COUNT,
    "BREEDING CODE",
    "BREEDING CATEGORY",
    "BEHAVIOR CODE",
    "AGE/SEX",
    *_CHECKLIST_COLUMNS[1:],
    "HAS MEDIA",
    "APPROVED",
    "REVIEWED",
    "REASON",
    "CHECKLIST COMMENTS",
    "SPECIES COMMENTS",
    "",
)


class SightingsMissingColumnError(ValueError):
    def __init__(self, path: Path, column: str) -> None:
        super().__init__(f"sightings: {path} has no {column!r} column")
        self.path = path
        self.column = column


class SightingsRowShapeError(ValueError):
    def __init__(self, path: Path, line: int, fields: int, columns: int) -> None:
        super().__init__(f"sightings: {path} line {line}: {fields} fields, header has {columns}")
        self.path = path
        self.line = line
        self.fields = fields
        self.columns = columns


class SightingsValueError(ValueError):
    def __init__(self, path: Path, line: int, column: str, value: str) -> None:
        super().__init__(f"sightings: {path} line {line}: bad {column} value {value!r}")
        self.path = path
        self.line = line
        self.column = column
        self.value = value


@dataclass(frozen=True)
class ChecklistKey:
    observer_key: str
    location_key: str
    county_code: str
    observation_date: date


@dataclass(frozen=True)
class Sighting:
    checklist: ChecklistKey
    common_name: str
    scientific_name: str
    count: str


@dataclass(frozen=True)
class Effort:
    start: time
    protocol: str
    duration_minutes: int
    distance_km: float | None


@dataclass(frozen=True)
class SynthResult:
    obs: Path
    sampling: Path
    attribution: Path
    checklists: int
    sightings: int


def read_sightings(path: Path) -> Iterator[Sighting]:
    """Stream the sighting list, checking each value before it reaches a tab-separated file."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        for column in SIGHTING_COLUMNS:
            if column not in header:
                raise SightingsMissingColumnError(path, column)
        for values in reader:
            yield _sighting(path, reader.line_num, values)


def sampling_event_id(key: ChecklistKey) -> str:
    return "Ssyn" + _digest(
        key.observer_key, key.location_key, key.county_code, key.observation_date.isoformat()
    )


def locality_id(key: ChecklistKey) -> str:
    return "Lsyn" + _digest(key.location_key, key.county_code)


def invent_effort(event_id: str, seed: int) -> Effort:
    """Effort inside the loader's morning limits, the same for an event ID and seed every run.

    Each checklist draws from its own generator, so adding a sighting elsewhere in the
    list leaves the effort of every other checklist unchanged.
    """
    rng = random.Random(f"{seed}:{event_id}")  # noqa: S311 - invented test data, not security
    last_start_minute = MORNING_ENDS.hour * 60 + MORNING_ENDS.minute - 1
    start_minute = rng.randint(EARLIEST_START_MINUTE, last_start_minute)
    protocol = rng.choice((STATIONARY, TRAVELING))
    duration = rng.randint(1, int(MAX_DURATION_MINUTES))
    distance = (
        round(rng.uniform(MIN_DISTANCE_KM, MAX_DISTANCE_KM), 3) if protocol == TRAVELING else None
    )
    return Effort(
        start=time(start_minute // 60, start_minute % 60),
        protocol=protocol,
        duration_minutes=duration,
        distance_km=distance,
    )


def write_synthetic_ebd(sightings: Path, out_dir: Path, seed: int) -> SynthResult:
    """Write the synthetic observations and sampling event files into `out_dir`.

    Both files move into place only after the whole sighting list passes its checks, so a
    bad row never leaves a partial file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    obs = out_dir / OBS_FILE
    sampling = out_dir / SAMPLING_FILE
    obs_partial = obs.with_name(obs.name + ".partial")
    sampling_partial = sampling.with_name(sampling.name + ".partial")
    attribution = out_dir / ATTRIBUTION_FILE
    try:
        checklists, written = _write_obs(sightings, obs_partial, seed)
        _write_sampling(checklists, sampling_partial)
        # The sightings may come from eBird, so credit lands before either file does.
        attribution.write_text(ATTRIBUTION, encoding="utf-8")
        obs_partial.replace(obs)
        sampling_partial.replace(sampling)
    finally:
        obs_partial.unlink(missing_ok=True)
        sampling_partial.unlink(missing_ok=True)
    return SynthResult(
        obs=obs,
        sampling=sampling,
        attribution=attribution,
        checklists=len(checklists),
        sightings=written,
    )


def _write_obs(sightings: Path, path: Path, seed: int) -> tuple[dict[str, Mapping[str, str]], int]:
    """Write one observation line per sighting; return the checklists seen and the line count."""
    checklists: dict[str, Mapping[str, str]] = {}
    written = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        _write_line(handle, OBS_HEADER)
        for sighting in read_sightings(sightings):
            event_id = sampling_event_id(sighting.checklist)
            if event_id not in checklists:
                checklists[event_id] = _checklist_values(
                    sighting.checklist, event_id, invent_effort(event_id, seed)
                )
            written += 1
            _write_line(handle, _obs_line(checklists[event_id], sighting, written))
    return checklists, written


def _write_sampling(checklists: Mapping[str, Mapping[str, str]], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        _write_line(handle, SAMPLING_HEADER)
        for event_id in sorted(checklists):
            _write_line(handle, [checklists[event_id].get(c, "") for c in SAMPLING_HEADER])


def _sighting(path: Path, line: int, row: Mapping[str | None, object]) -> Sighting:
    values = _fields(path, line, row)
    for column in REQUIRED_VALUES:
        if not values[column]:
            raise SightingsValueError(path, line, column, "")
    observation_date = values["observation_date"]
    try:
        day = date.fromisoformat(observation_date)
    except ValueError as err:
        raise SightingsValueError(path, line, "observation_date", observation_date) from err
    if day.isoformat() != observation_date:
        raise SightingsValueError(path, line, "observation_date", observation_date)
    return Sighting(
        checklist=ChecklistKey(
            observer_key=values["observer_key"],
            location_key=values["location_key"],
            county_code=values["county_code"],
            observation_date=day,
        ),
        common_name=values["common_name"],
        scientific_name=values["scientific_name"],
        count=_ebd_count(path, line, values["count"]),
    )


def _fields(path: Path, line: int, row: Mapping[str | None, object]) -> dict[str, str]:
    """The row's values, once it has exactly the sighting columns and nothing that would
    break a tab-separated line."""
    _check_shape(path, line, row)
    values: dict[str, str] = {}
    for column in SIGHTING_COLUMNS:
        value = str(row[column])
        if any(char in value for char in "\t\r\n"):
            raise SightingsValueError(path, line, column, value)
        values[column] = value
    return values


def _check_shape(path: Path, line: int, row: Mapping[str | None, object]) -> None:
    # DictReader files surplus fields as a list under None and fills missing ones with None.
    surplus = row.get(None)
    columns = [value for key, value in row.items() if key is not None]
    present = sum(value is not None for value in columns)
    extra = len(surplus) if isinstance(surplus, list) else 0
    if extra or present < len(columns):
        raise SightingsRowShapeError(path, line, present + extra, len(columns))


def _ebd_count(path: Path, line: int, count: str) -> str:
    if count == "":
        return PRESENT_WITHOUT_COUNT
    if not count.isdecimal() or int(count) < 1:
        raise SightingsValueError(path, line, "count", count)
    return str(int(count))


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _checklist_values(key: ChecklistKey, event_id: str, effort: Effort) -> dict[str, str]:
    return {
        COUNTY: key.county_code,
        LOCALITY: locality_id(key),
        OBSERVATION_DATE: key.observation_date.isoformat(),
        START_TIME: effort.start.isoformat(),
        SAMPLING_EVENT: event_id,
        PROTOCOL: effort.protocol,
        DURATION: str(effort.duration_minutes),
        DISTANCE: "" if effort.distance_km is None else str(effort.distance_km),
        OBSERVERS: "1",
        COMPLETE: "1",
    }


def _obs_line(checklist: Mapping[str, str], sighting: Sighting, number: int) -> list[str]:
    values = {
        **checklist,
        "GLOBAL UNIQUE IDENTIFIER": f"URN:synthetic:OBS{number}",
        COMMON_NAME: sighting.common_name,
        SCIENTIFIC_NAME: sighting.scientific_name,
        COUNT: sighting.count,
    }
    return [values.get(column, "") for column in OBS_HEADER]


def _write_line(handle: TextIO, values: Sequence[str]) -> None:
    handle.write("\t".join(values) + "\n")
