import csv
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from warbler_fallout.radar.sites import SITES
from warbler_fallout.radar.summary import (
    BinSpacingError,
    DuplicateBinError,
    VptsValueError,
    night_row,
    summarize_nights,
)
from warbler_fallout.radar.vpts import VPTS_COLUMNS

KMPX = SITES["KMPX"]
TEN_MINUTES = timedelta(minutes=10)
# Night of 2024-05-15 at KMPX: sunset 01:36 UTC, sunrise 10:45 UTC on 2024-05-16.
MAY_NIGHT = date(2024, 5, 15)
MAY_FIRST_SCAN = datetime(2024, 5, 16, 2, 0, tzinfo=UTC)

# Two 200 m bins of 100 birds/km³ flying north at 10 m/s:
# vid = 2 * 100 * 0.2 = 40 birds/km², mtr = 2 * 100 * 10 * 3.6 * 0.2 = 1440 birds/km/h.
BIRDS = {"dens": "100", "u": "0", "v": "10", "ff": "10", "dbz": "11", "dbz_all": "12"}
VID = 40.0
MTR = 1440.0


def _scan_times(first: datetime, count: int) -> list[datetime]:
    return [first + n * TEN_MINUTES for n in range(count)]


def _profile_rows(
    time: datetime, values: Mapping[str, str] = BIRDS, radar: str = "KMPX", source_file: str = ""
) -> list[dict[str, str]]:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        {"radar": radar, "datetime": stamp, "height": height, "source_file": source_file}
        | dict(values)
        for height in ("400.0", "600.0")
    ]


def _write(path: Path, rows: Iterable[Mapping[str, str]]) -> Path:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=VPTS_COLUMNS, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def _nights(path: Path, first: date, last: date | None = None) -> list[dict[str, str]]:
    return [night_row(summary) for summary in summarize_nights(path, KMPX, first, last or first)]


def test_night_summary_integrates_profiles_over_the_night(tmp_path: Path) -> None:
    peak_time = datetime(2024, 5, 16, 5, 0, tzinfo=UTC)
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 49):
        rows += _profile_rows(time, BIRDS | {"dens": "200"} if time == peak_time else BIRDS)
    rows += _profile_rows(datetime(2024, 5, 16, 12, 0, tzinfo=UTC), BIRDS | {"dens": "999"})
    rows += _profile_rows(MAY_FIRST_SCAN, BIRDS | {"dens": "999"}, radar="KFSD")

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    # 8 hours at 1440 birds/km/h, plus the peak scan's 10 minutes at double density.
    assert night == {
        "radar": "KMPX",
        "night": "2024-05-15",
        "night_start": "2024-05-16T01:35:34Z",
        "night_end": "2024-05-16T10:44:41Z",
        "scans": "49",
        "expected_scans": "55",
        "migration_traffic": f"{MTR * 8 + MTR / 6:.1f}",
        "peak_density": f"{2 * VID:.2f}",
        "peak_time": "2024-05-16T05:00:00Z",
        "direction": "0",
        "ground_speed": "10.0",
        "flight_height": "600",
        "rain_scans": "0",
        "gap_flag": "FALSE",
        "rain_flag": "FALSE",
    }


def test_night_summary_weights_heading_and_height_by_density(tmp_path: Path) -> None:
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 7):
        low, high = _profile_rows(time)
        rows += [
            low | {"dens": "300", "u": "10", "v": "0", "ff": "10"},
            high | {"dens": "100", "u": "0", "v": "10", "ff": "20"},
        ]

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    # u = 7.5, v = 2.5: heading atan2(7.5, 2.5); speed and height are weighted means.
    assert night["direction"] == "72"
    assert night["ground_speed"] == "12.5"
    assert night["flight_height"] == "550"


def test_night_summary_skips_unknown_cells_but_keeps_density(tmp_path: Path) -> None:
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 7):
        low, high = _profile_rows(time)
        rows += [low, high | {"u": "NaN", "v": "NaN", "ff": "NaN"}]
        rows += [{"radar": "KMPX", "datetime": low["datetime"], "height": "800.0"}]

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["peak_density"] == f"{VID:.2f}"
    assert night["migration_traffic"] == f"{MTR / 2:.1f}"
    assert night["flight_height"] == "600"


def test_night_across_utc_midnight_is_one_row(tmp_path: Path) -> None:
    # Night of 2024-12-21 at KMPX: sunset 22:36 UTC, sunrise 13:50 UTC on 2024-12-22.
    rows = []
    for time in _scan_times(datetime(2024, 12, 21, 23, 0, tzinfo=UTC), 85):
        rows += _profile_rows(time, BIRDS | {"dens": "200"} if time.hour == 3 else BIRDS)

    first, second = _nights(
        _write(tmp_path / "profiles.csv", rows), date(2024, 12, 21), date(2024, 12, 22)
    )

    assert first["night"] == "2024-12-21"
    assert first["scans"] == "85"
    assert first["migration_traffic"] == f"{MTR * 14 + MTR:.1f}"
    assert first["peak_time"] == "2024-12-22T03:00:00Z"
    assert first["gap_flag"] == "FALSE"
    assert second == second | {
        "night": "2024-12-22",
        "scans": "0",
        "expected_scans": "",
        "migration_traffic": "",
        "peak_density": "",
        "peak_time": "",
        "direction": "",
        "gap_flag": "TRUE",
        "rain_flag": "FALSE",
    }


RAIN = {"dbz": "10", "dbz_all": "30"}


@pytest.mark.parametrize(
    ("rain_scans", "rain_flag"),
    [
        pytest.param(13, "TRUE", id="over-a-quarter"),
        pytest.param(12, "FALSE", id="under-a-quarter"),
    ],
)
def test_rain_night_is_flagged_and_kept(tmp_path: Path, rain_scans: int, rain_flag: str) -> None:
    rows = []
    for n, time in enumerate(_scan_times(MAY_FIRST_SCAN, 49)):
        rows += _profile_rows(time, BIRDS | RAIN if n < rain_scans else BIRDS)

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["rain_scans"] == str(rain_scans)
    assert night["rain_flag"] == rain_flag
    assert night["migration_traffic"] == f"{MTR * 8:.1f}"


@pytest.mark.parametrize(
    "echo",
    [
        pytest.param({"dbz": "", "dbz_all": "5"}, id="weak-echo-without-birds"),
        pytest.param({"dbz": "28", "dbz_all": "30"}, id="strong-echo-from-birds"),
    ],
)
def test_scan_is_not_rain_dominated(tmp_path: Path, echo: dict[str, str]) -> None:
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 7):
        rows += _profile_rows(time, BIRDS | echo)

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["rain_scans"] == "0"


def test_night_missing_most_scans_is_flagged_and_kept(tmp_path: Path) -> None:
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 7) + _scan_times(MAY_FIRST_SCAN.replace(hour=7), 7):
        rows += _profile_rows(time)

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    # The four-hour hole counts as one 10-minute interval, as in bioRad: 130 minutes in all.
    assert night["scans"] == "14"
    assert night["migration_traffic"] == f"{MTR * 130 / 60:.1f}"
    assert night["gap_flag"] == "TRUE"


def test_night_with_one_scan_is_flagged(tmp_path: Path) -> None:
    [night] = _nights(_write(tmp_path / "profiles.csv", _profile_rows(MAY_FIRST_SCAN)), MAY_NIGHT)

    assert night["scans"] == "1"
    assert night["migration_traffic"] == "0.0"
    assert night["peak_density"] == f"{VID:.2f}"
    assert night["gap_flag"] == "TRUE"


def test_uneven_altitude_bins_are_rejected(tmp_path: Path) -> None:
    low, high = _profile_rows(MAY_FIRST_SCAN)
    rows = [low, high, high | {"height": "1000.0"}]

    with pytest.raises(BinSpacingError):
        _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)


@pytest.mark.parametrize(
    ("column", "text"),
    [
        pytest.param("dens", "many", id="number"),
        pytest.param("datetime", "2024-05-16T02:00:00", id="time-without-zone"),
    ],
)
def test_malformed_cell_is_rejected(tmp_path: Path, column: str, text: str) -> None:
    rows = [row | {column: text} for row in _profile_rows(MAY_FIRST_SCAN)]

    with pytest.raises(VptsValueError, match=column) as error:
        _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)
    assert error.value.text == text


def test_night_mixing_scan_intervals_counts_every_hour(tmp_path: Path) -> None:
    rows = []
    five_minute = [MAY_FIRST_SCAN + timedelta(minutes=5 * n) for n in range(37)]
    ten_minute = _scan_times(datetime(2024, 5, 16, 5, 10, tzinfo=UTC), 30)
    for time in five_minute + ten_minute:
        rows += _profile_rows(time)

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["migration_traffic"] == f"{MTR * 8:.1f}"


def test_heading_just_west_of_north_reads_zero(tmp_path: Path) -> None:
    rows = []
    for time in _scan_times(MAY_FIRST_SCAN, 7):
        rows += _profile_rows(time, BIRDS | {"u": "-0.05"})

    [night] = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["direction"] == "0"


def test_repeated_altitude_bin_is_rejected(tmp_path: Path) -> None:
    rows = _profile_rows(MAY_FIRST_SCAN) * 2

    with pytest.raises(DuplicateBinError):
        _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)


def test_scan_profiled_from_two_copies_counts_once_from_the_first_by_name(
    tmp_path: Path,
) -> None:
    rows = [
        *_profile_rows(MAY_FIRST_SCAN, BIRDS | {"dens": "50"}, source_file="KMPX_V06.gz"),
        *_profile_rows(MAY_FIRST_SCAN, source_file="KMPX_V06"),
    ]

    (night,) = _nights(_write(tmp_path / "profiles.csv", rows), MAY_NIGHT)

    assert night["scans"] == "1"
    assert night["peak_density"] == f"{VID:.2f}"
