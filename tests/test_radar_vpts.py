import csv
import shutil
from pathlib import Path

import h5py
import pytest

from warbler_fallout.radar.vpts import (
    VPTS_COLUMNS,
    ProfileFormatError,
    VptsHeaderError,
    append_profile,
    recorded_source_files,
)

# vol2bird 0.5.0 profile of KMPX at 2024-05-16 04:04:48 UTC (23:04 CDT, night of 2024-05-15).
FIXTURE = Path(__file__).parent / "fixtures" / "vol2bird" / "KMPX20240516_040448_V06.h5"
SCAN = "KMPX20240516_040448_V06"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def test_append_profile_writes_header_and_one_row_per_altitude_bin(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "profiles.csv"

    assert append_profile(out, FIXTURE, SCAN) == 25

    assert out.read_text().splitlines()[0] == ",".join(VPTS_COLUMNS)
    rows = _rows(out)
    assert [row["height"] for row in rows[:3]] == ["0.0", "200.0", "400.0"]
    assert rows[2] == {
        "radar": "KMPX",
        "datetime": "2024-05-16T04:04:48Z",
        "height": "400.0",
        "height_reference": "sea",
        "u": "-5.7857065",
        "v": "13.588296",
        "w": "-105.249306",
        "ff": "14.768757",
        "dd": "336.93637",
        "sd_vvp": "4.010768",
        "gap": "FALSE",
        "eta": "1602.5579",
        "dens": "145.68707",
        "dbz": "18.700682",
        "dbz_all": "33.976856",
        "n": "44804",
        "n_dbz": "49766",
        "n_all": "110555",
        "n_dbz_all": "117063",
        "rcs": "11.0",
        "sd_vvp_threshold": "1.0",
        "vcp": "215",
        "radar_latitude": "44.84889",
        "radar_longitude": "-93.56555",
        "radar_height": "288.0",
        "radar_wavelength": "10.71",
        "source_file": SCAN,
    }


def test_append_profile_writes_nodata_blank_and_undetect_as_nan(tmp_path: Path) -> None:
    out = tmp_path / "profiles.csv"

    append_profile(out, FIXTURE, SCAN)

    lowest, undetected_speed = _rows(out)[:2]
    assert (lowest["dens"], lowest["gap"], lowest["n"]) == ("", "TRUE", "0")
    assert (undetected_speed["ff"], undetected_speed["dens"]) == ("NaN", "68.8666")


def test_append_profile_appends_below_existing_rows_without_a_second_header(
    tmp_path: Path,
) -> None:
    out = tmp_path / "profiles.csv"
    append_profile(out, FIXTURE, "first")

    append_profile(out, FIXTURE, "second")

    assert out.read_text().count("radar,datetime") == 1
    assert recorded_source_files(out) == {"first", "second"}
    assert len(_rows(out)) == 50


def test_recorded_source_files_is_empty_for_a_missing_file(tmp_path: Path) -> None:
    assert recorded_source_files(tmp_path / "absent.csv") == frozenset()


def test_append_profile_refuses_a_file_with_another_header(tmp_path: Path) -> None:
    out = tmp_path / "profiles.csv"
    out.write_text("night,sunset\n2024-05-15,20:30\n")

    with pytest.raises(VptsHeaderError, match="does not start with the VPTS CSV 1.1 header"):
        append_profile(out, FIXTURE, SCAN)

    assert out.read_text() == "night,sunset\n2024-05-15,20:30\n"


def test_append_profile_names_a_missing_quantity(tmp_path: Path) -> None:
    profile = tmp_path / "profile.h5"
    shutil.copy(FIXTURE, profile)
    with h5py.File(profile, "r+") as handle:
        for name, group in list(handle["dataset1"].items()):
            if name.startswith("data") and group["what"].attrs["quantity"] == b"dens":
                del handle["dataset1"][name]
    out = tmp_path / "profiles.csv"

    with pytest.raises(ProfileFormatError, match="lacks quantity dens"):
        append_profile(out, profile, SCAN)

    assert not out.exists()


def test_append_profile_prefers_the_node_identifier_for_radar(tmp_path: Path) -> None:
    profile = tmp_path / "profile.h5"
    shutil.copy(FIXTURE, profile)
    with h5py.File(profile, "r+") as handle:
        handle["what"].attrs["source"] = b"WMO:00000,RAD:XX99,NOD:usmpx"
    out = tmp_path / "profiles.csv"

    append_profile(out, profile, SCAN)

    assert {row["radar"] for row in _rows(out)} == {"usmpx"}


def _with_nominal_time(tmp_path: Path, date: bytes, time: bytes) -> Path:
    profile = tmp_path / "profile.h5"
    shutil.copy(FIXTURE, profile)
    with h5py.File(profile, "r+") as handle:
        handle["what"].attrs["date"] = date
        handle["what"].attrs["time"] = time
    return profile


@pytest.mark.parametrize(
    ("date", "time", "expected"),
    [
        pytest.param(b"20240516", b"040460", "2024-05-16T04:05:00Z", id="next-minute"),
        pytest.param(b"20240416", b"235960", "2024-04-17T00:00:00Z", id="next-day"),
    ],
)
def test_append_profile_carries_second_60_into_the_next_minute(
    tmp_path: Path, date: bytes, time: bytes, expected: str
) -> None:
    out = tmp_path / "profiles.csv"

    append_profile(out, _with_nominal_time(tmp_path, date, time), SCAN)

    assert {row["datetime"] for row in _rows(out)} == {expected}


@pytest.mark.parametrize(
    ("date", "time"),
    [
        pytest.param(b"20240516", b"040461", id="second-61"),
        pytest.param(b"20240532", b"040448", id="day-32"),
        pytest.param(b"20240516", b"0404", id="short"),
    ],
)
def test_append_profile_names_an_invalid_nominal_time(
    tmp_path: Path, date: bytes, time: bytes
) -> None:
    out = tmp_path / "profiles.csv"

    with pytest.raises(ProfileFormatError, match="lacks a valid nominal time"):
        append_profile(out, _with_nominal_time(tmp_path, date, time), SCAN)

    assert not out.exists()


def test_append_profile_refuses_a_truncated_profile(tmp_path: Path) -> None:
    profile = tmp_path / "profile.h5"
    profile.write_bytes(FIXTURE.read_bytes()[:4096])
    out = tmp_path / "profiles.csv"

    with pytest.raises(ProfileFormatError, match="lacks a readable ODIM HDF5 profile"):
        append_profile(out, profile, SCAN)

    assert not out.exists()


def test_append_profile_refuses_a_quantity_without_its_gain(tmp_path: Path) -> None:
    profile = tmp_path / "profile.h5"
    shutil.copy(FIXTURE, profile)
    with h5py.File(profile, "r+") as handle:
        del handle["dataset1"]["data1"]["what"].attrs["gain"]
    out = tmp_path / "profiles.csv"

    with pytest.raises(ProfileFormatError, match="lacks a readable ODIM HDF5 profile"):
        append_profile(out, profile, SCAN)

    assert not out.exists()
