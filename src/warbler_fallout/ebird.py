"""eBird Basic Dataset (EBD) reader: per-location, per-morning warbler measures.

Column names follow the EBD metadata and the EBD-format sample files shipped with the
Cornell Lab's auk package (https://github.com/CornellLabofOrnithology/auk, inst/extdata).
"""

import csv
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, time
from importlib.resources import files
from pathlib import Path

SAMPLING_EVENT = "SAMPLING EVENT IDENTIFIER"
GROUP = "GROUP IDENTIFIER"
LOCALITY = "LOCALITY ID"
COUNTY = "COUNTY CODE"
OBSERVATION_DATE = "OBSERVATION DATE"
START_TIME = "TIME OBSERVATIONS STARTED"
PROTOCOL = "PROTOCOL CODE"
DURATION = "DURATION MINUTES"
DISTANCE = "EFFORT DISTANCE KM"
OBSERVERS = "NUMBER OBSERVERS"
COMPLETE = "ALL SPECIES REPORTED"
SCIENTIFIC_NAME = "SCIENTIFIC NAME"
COUNT = "OBSERVATION COUNT"

SAMPLING_COLUMNS = (
    SAMPLING_EVENT,
    GROUP,
    LOCALITY,
    COUNTY,
    OBSERVATION_DATE,
    START_TIME,
    PROTOCOL,
    DURATION,
    DISTANCE,
    OBSERVERS,
    COMPLETE,
)
OBSERVATION_COLUMNS = (SAMPLING_EVENT, SCIENTIFIC_NAME, COUNT)

STATIONARY = "P21"
TRAVELING = "P22"
MAX_DURATION_MINUTES = 300.0
MAX_DISTANCE_KM = 5.0
MORNING_ENDS = time(12, 0)
PRESENT_WITHOUT_COUNT = "X"

MORNING_FIELDS = (
    "locality_id",
    "observation_date",
    "checklists",
    "birder_hours",
    "warbler_species",
    "warbler_individuals",
    "warblers_per_birder_hour",
)
ATTRIBUTION = (
    "Derived from the eBird Basic Dataset. eBird data courtesy of eBird.org, "
    "Cornell Lab of Ornithology, Ithaca, New York. Used under the eBird Data Access Terms: "
    "noncommercial use only, and data derived from it carries the same terms.\n"
)


class EbdMissingColumnError(ValueError):
    def __init__(self, path: Path, column: str) -> None:
        super().__init__(f"ebird: {path} has no {column!r} column")
        self.path = path
        self.column = column


class EbdValueError(ValueError):
    def __init__(self, path: Path, line: int, column: str, value: str) -> None:
        super().__init__(f"ebird: {path} line {line}: bad {column} value {value!r}")
        self.path = path
        self.line = line
        self.column = column
        self.value = value


@dataclass(frozen=True)
class MorningFilter:
    counties: frozenset[str]
    start: date
    end: date


@dataclass(frozen=True)
class Checklist:
    sampling_event_id: str
    locality_id: str
    observation_date: date
    birder_hours: float


@dataclass(frozen=True)
class Morning:
    locality_id: str
    observation_date: date
    checklists: int
    birder_hours: float
    warbler_species: int
    warbler_individuals: int

    @property
    def warblers_per_birder_hour(self) -> float:
        return self.warbler_individuals / self.birder_hours


@dataclass(frozen=True)
class _Row:
    path: Path
    line: int
    values: Mapping[str, str]

    def __getitem__(self, column: str) -> str:
        return self.values[column]

    def parse[T](self, column: str, parser: Callable[[str], T]) -> T | None:
        """The column's value through `parser`, or None when blank."""
        raw = self.values[column]
        if raw == "":
            return None
        try:
            return parser(raw)
        except ValueError as err:
            raise EbdValueError(self.path, self.line, column, raw) from err


def warbler_names() -> frozenset[str]:
    """Scientific names of the packaged wood-warbler (Parulidae) list."""
    text = files("warbler_fallout").joinpath("data/parulidae.csv").read_text(encoding="utf-8")
    return frozenset(row["scientific_name"] for row in csv.DictReader(text.splitlines()))


def read_rows(path: Path, required: Iterable[str]) -> Iterator[_Row]:
    """Stream a tab-separated EBD file as rows, after checking its header."""
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = reader.fieldnames or []
        for column in required:
            if column not in header:
                raise EbdMissingColumnError(path, column)
        for values in reader:
            yield _Row(path, reader.line_num, values)


def kept_birder_hours(row: _Row) -> float | None:
    """Birder-hours of a complete, stationary or traveling checklist started before noon and
    within effort limits; None for any other checklist."""
    if row[COMPLETE] != "1" or row[PROTOCOL] not in (STATIONARY, TRAVELING):
        return None
    start = row.parse(START_TIME, time.fromisoformat)
    if start is None or start >= MORNING_ENDS:
        return None
    duration = row.parse(DURATION, float)
    observers = row.parse(OBSERVERS, int)
    if duration is None or not 0 < duration <= MAX_DURATION_MINUTES:
        return None
    if observers is None or observers < 1:
        return None
    distance = row.parse(DISTANCE, float)
    if row[PROTOCOL] == TRAVELING and (distance is None or distance > MAX_DISTANCE_KM):
        return None
    return duration / 60 * observers


def kept_checklists(rows: Iterable[_Row], morning_filter: MorningFilter) -> dict[str, Checklist]:
    """Checklists that pass the filters, keyed by sampling event ID.

    A group checklist keeps only its copy with the lowest sampling event ID.
    """
    by_key: dict[str, Checklist] = {}
    for row in rows:
        if row[COUNTY] not in morning_filter.counties:
            continue
        day = row.parse(OBSERVATION_DATE, date.fromisoformat)
        if day is None or not morning_filter.start <= day <= morning_filter.end:
            continue
        birder_hours = kept_birder_hours(row)
        if birder_hours is None:
            continue
        checklist = Checklist(
            sampling_event_id=row[SAMPLING_EVENT],
            locality_id=row[LOCALITY],
            observation_date=day,
            birder_hours=birder_hours,
        )
        key = row[GROUP] or checklist.sampling_event_id
        held = by_key.get(key)
        if held is None or _event_order(checklist) < _event_order(held):
            by_key[key] = checklist
    return {c.sampling_event_id: c for c in by_key.values()}


def warbler_tallies(
    rows: Iterable[_Row], checklist_ids: frozenset[str], warblers: frozenset[str]
) -> dict[str, dict[str, int]]:
    """Warbler individuals per species per checklist; an `X` count is present with 0 individuals.

    Matching on the species-level scientific name merges subspecies groups and forms into
    their species and leaves out spuhs, slashes, and hybrids.
    """
    tallies: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        if row[SAMPLING_EVENT] not in checklist_ids or row[SCIENTIFIC_NAME] not in warblers:
            continue
        tallies[row[SAMPLING_EVENT]][row[SCIENTIFIC_NAME]] += _individuals(row)
    return tallies


def summarize_mornings(
    checklists: Iterable[Checklist], tallies: Mapping[str, Mapping[str, int]]
) -> list[Morning]:
    """One summary per location per morning; checklists with no warblers count as zeros."""
    grouped: dict[tuple[str, date], list[Checklist]] = defaultdict(list)
    for checklist in checklists:
        grouped[(checklist.locality_id, checklist.observation_date)].append(checklist)
    return [
        _morning(locality, day, grouped[(locality, day)], tallies)
        for locality, day in sorted(grouped)
    ]


def build_mornings(obs: Path, sampling: Path, morning_filter: MorningFilter) -> list[Morning]:
    checklists = kept_checklists(read_rows(sampling, SAMPLING_COLUMNS), morning_filter)
    tallies = warbler_tallies(
        read_rows(obs, OBSERVATION_COLUMNS), frozenset(checklists), warbler_names()
    )
    return summarize_mornings(checklists.values(), tallies)


def write_mornings(path: Path, mornings: Iterable[Morning]) -> Path:
    """Write the mornings CSV and an attribution file beside it; return the attribution path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    attribution = path.with_suffix(".attribution.txt")
    # Credit first, so the derived CSV never exists without it.
    attribution.write_text(ATTRIBUTION, encoding="utf-8")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(MORNING_FIELDS)
        writer.writerows(
            (
                m.locality_id,
                m.observation_date.isoformat(),
                m.checklists,
                round(m.birder_hours, 3),
                m.warbler_species,
                m.warbler_individuals,
                round(m.warblers_per_birder_hour, 3),
            )
            for m in mornings
        )
    return attribution


def _event_order(checklist: Checklist) -> tuple[int, str]:
    return (len(checklist.sampling_event_id), checklist.sampling_event_id)


def _individuals(row: _Row) -> int:
    if row[COUNT] == PRESENT_WITHOUT_COUNT:
        return 0
    individuals = row.parse(COUNT, int)
    if individuals is None:
        raise EbdValueError(row.path, row.line, COUNT, "")
    return individuals


def _morning(
    locality: str, day: date, checklists: list[Checklist], tallies: Mapping[str, Mapping[str, int]]
) -> Morning:
    per_checklist = [tallies.get(c.sampling_event_id, {}) for c in checklists]
    return Morning(
        locality_id=locality,
        observation_date=day,
        checklists=len(checklists),
        birder_hours=sum(c.birder_hours for c in checklists),
        warbler_species=len({name for species in per_checklist for name in species}),
        warbler_individuals=sum(sum(species.values()) for species in per_checklist),
    )
