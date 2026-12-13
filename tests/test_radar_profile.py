import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import h5py
import pytest

from warbler_fallout.radar.profile import (
    ProfileOutcome,
    ScanPathNotFoundError,
    find_scans,
    profile_scans,
)
from warbler_fallout.radar.vpts import recorded_source_files

FIXTURE = Path(__file__).parent / "fixtures" / "vol2bird" / "KMPX20240516_040448_V06.h5"


class FakeProfiler:
    """Writes the recorded profile for each scan not named in ``failing``."""

    def __init__(
        self, failing: frozenset[str] = frozenset(), unreadable: frozenset[str] = frozenset()
    ) -> None:
        self.failing = failing
        self.unreadable = unreadable
        self.calls: list[tuple[Path, tuple[str, ...]]] = []

    def __call__(
        self, scan_dir: Path, scan_names: Sequence[str], profile_dir: Path
    ) -> Mapping[str, Path]:
        self.calls.append((scan_dir, tuple(scan_names)))
        profiles = {}
        for name in scan_names:
            if name in self.failing:
                continue
            profiles[name] = Path(shutil.copy(FIXTURE, profile_dir / f"{name}.h5"))
            if name in self.unreadable:
                with h5py.File(profiles[name], "r+") as handle:
                    handle["what"].attrs["time"] = b"040461"
        return profiles


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"scan")
    return path


def test_find_scans_keeps_volume_scans_in_nested_folders_and_named_files(tmp_path: Path) -> None:
    day = tmp_path / "KMPX" / "2024" / "05" / "16"
    late = _touch(day / "KMPX20240516_041047_V06")
    early = _touch(day / "KMPX20240516_040448_V06")
    _touch(day / "KMPX20240516_040448_V06_MDM")
    _touch(day / "KMPX20240516_041653_V06.1234.part")
    elsewhere = _touch(tmp_path / "loose" / "any-name")

    assert find_scans([tmp_path / "KMPX", elsewhere]) == (early, late, elsewhere)


def test_find_scans_keeps_the_first_of_two_scans_with_one_name(tmp_path: Path) -> None:
    first = _touch(tmp_path / "a" / "KMPX20240516_040448_V06")
    _touch(tmp_path / "b" / "KMPX20240516_040448_V06")

    assert find_scans([tmp_path / "a", tmp_path / "b"]) == (first,)


def test_find_scans_refuses_a_path_that_does_not_exist(tmp_path: Path) -> None:
    with pytest.raises(ScanPathNotFoundError, match="does not exist"):
        find_scans([tmp_path / "missing"])


def test_profile_scans_runs_once_per_folder_and_appends_each_profile(tmp_path: Path) -> None:
    one = _touch(tmp_path / "16" / "KMPX20240516_040448_V06")
    two = _touch(tmp_path / "16" / "KMPX20240516_041047_V06")
    three = _touch(tmp_path / "17" / "KMPX20240517_040000_V06")
    out = tmp_path / "profiles.csv"
    profiler = FakeProfiler()

    results = list(profile_scans((one, two, three), out, profiler))

    assert profiler.calls == [
        (tmp_path / "16", (one.name, two.name)),
        (tmp_path / "17", (three.name,)),
    ]
    assert [(r.scan, r.outcome, r.rows) for r in results] == [
        (one, ProfileOutcome.PROFILED, 25),
        (two, ProfileOutcome.PROFILED, 25),
        (three, ProfileOutcome.PROFILED, 25),
    ]
    assert recorded_source_files(out) == {one.name, two.name, three.name}


def test_profile_scans_skips_scans_already_in_the_output(tmp_path: Path) -> None:
    done = _touch(tmp_path / "KMPX20240516_040448_V06")
    new = _touch(tmp_path / "KMPX20240516_041047_V06")
    out = tmp_path / "profiles.csv"
    list(profile_scans((done,), out, FakeProfiler()))
    profiler = FakeProfiler()

    results = list(profile_scans((done, new), out, profiler))

    assert profiler.calls == [(tmp_path, (new.name,))]
    assert [(r.scan, r.outcome) for r in results] == [
        (done, ProfileOutcome.ALREADY_PRESENT),
        (new, ProfileOutcome.PROFILED),
    ]
    assert len(out.read_text().splitlines()) == 1 + 2 * 25


def test_profile_scans_reports_a_scan_without_a_profile_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    bad = _touch(tmp_path / "KMPX20240516_040448_V06")
    good = _touch(tmp_path / "KMPX20240516_041047_V06")
    out = tmp_path / "profiles.csv"

    results = list(profile_scans((bad, good), out, FakeProfiler(frozenset({bad.name}))))

    assert [(r.scan, r.outcome) for r in results] == [
        (bad, ProfileOutcome.FAILED),
        (good, ProfileOutcome.PROFILED),
    ]
    assert recorded_source_files(out) == {good.name}


def test_profile_scans_fails_a_scan_whose_profile_cannot_be_read_and_keeps_the_rest(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bad = _touch(tmp_path / "KMPX20240516_040448_V06")
    good = _touch(tmp_path / "KMPX20240516_041047_V06")
    out = tmp_path / "profiles.csv"

    results = list(profile_scans((bad, good), out, FakeProfiler(unreadable=frozenset({bad.name}))))

    assert [(r.scan, r.outcome) for r in results] == [
        (bad, ProfileOutcome.FAILED),
        (good, ProfileOutcome.PROFILED),
    ]
    assert recorded_source_files(out) == {good.name}
    assert "lacks a valid nominal time" in caplog.text
