import logging
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from radar_fakes import FakeArchive, RecordingSleep, december_archive, listing_url, object_url

from warbler_fallout.cli import main


def _fetch_args(tmp_path: Path, start: str = "2024-12-21", end: str = "2024-12-21") -> list[str]:
    return [
        "radar",
        "fetch",
        "--site",
        "kmpx",
        "--start",
        start,
        "--end",
        end,
        "--data-dir",
        str(tmp_path),
    ]


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch) -> FakeArchive:
    fake = december_archive()
    monkeypatch.setattr("warbler_fallout.radar.cli.open_url", fake.open)
    monkeypatch.setattr("warbler_fallout.radar.cli.sleep", RecordingSleep())
    return fake


def test_fetch_command_saves_night_and_reports_it(
    archive: FakeArchive, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    assert main(_fetch_args(tmp_path)) == 0

    assert len(list(tmp_path.rglob("KMPX*_V06"))) == 5
    assert "KMPX night of 2024-12-21 (16:35 CST to 07:49 CST): 5 downloaded" in caplog.text


def test_fetch_command_exits_nonzero_when_a_scan_fails(
    archive: FakeArchive, tmp_path: Path
) -> None:
    archive.errors[object_url("2024/12/22/KMPX/KMPX20241222_000542_V06")] = [OSError("reset")] * 3

    assert main(_fetch_args(tmp_path)) == 1

    assert len(list(tmp_path.rglob("KMPX*_V06"))) == 4


def test_fetch_command_reports_saved_scans_and_exits_nonzero_when_a_listing_fails(
    archive: FakeArchive, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    archive.errors[listing_url("2024/12/22/KMPX/")] = [OSError("reset")] * 3

    assert main(_fetch_args(tmp_path)) == 1

    assert "could not list 2024/12/22/KMPX/: reset" in caplog.text
    assert "KMPX night of 2024-12-21 (16:35 CST to 07:49 CST): 3 downloaded" in caplog.text


def test_fetch_command_rejects_end_before_start(archive: FakeArchive, tmp_path: Path) -> None:
    assert main(_fetch_args(tmp_path, start="2024-12-21", end="2024-12-20")) == 2

    assert archive.requests == []


def test_fetch_command_rejects_unknown_site(tmp_path: Path) -> None:
    args = _fetch_args(tmp_path)
    args[3] = "KXYZ"

    with pytest.raises(SystemExit) as exit_info:
        main(args)
    assert exit_info.value.code == 2


FIXTURE = Path(__file__).parent / "fixtures" / "vol2bird" / "KMPX20240516_040448_V06.h5"


def _fake_vol2bird(
    scan_dir: Path, scan_names: Sequence[str], profile_dir: Path
) -> Mapping[str, Path]:
    return {
        name: Path(shutil.copy(FIXTURE, profile_dir / f"{name}.h5"))
        for name in scan_names
        if "bad" not in name
    }


@pytest.fixture
def vol2bird(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)
    monkeypatch.setattr("warbler_fallout.radar.cli.run_vol2bird", _fake_vol2bird)


def test_profile_command_appends_profiles_and_reports_counts(
    vol2bird: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    scan = tmp_path / "scans" / "KMPX20240516_040448_V06"
    scan.parent.mkdir()
    scan.write_bytes(b"scan")
    out = tmp_path / "profiles.csv"

    assert main(["radar", "profile", str(scan.parent), "--out", str(out)]) == 0
    assert main(["radar", "profile", str(scan), "--out", str(out)]) == 0

    assert len(out.read_text().splitlines()) == 26
    assert "1 scans profiled (25 rows), 0 already in" in caplog.text
    assert "0 scans profiled (0 rows), 1 already in" in caplog.text


def test_profile_command_exits_nonzero_when_a_scan_has_no_profile(
    vol2bird: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("bad_scan", "good_scan"):
        (tmp_path / name).write_bytes(b"scan")
    out = tmp_path / "profiles.csv"

    assert (
        main(
            [
                "radar",
                "profile",
                str(tmp_path / "bad_scan"),
                str(tmp_path / "good_scan"),
                "--out",
                str(out),
            ]
        )
        == 1
    )

    assert "vol2bird made no profile from" in caplog.text
    assert len(out.read_text().splitlines()) == 26


def test_profile_command_rejects_a_missing_scan_path(
    vol2bird: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    out = tmp_path / "profiles.csv"

    assert main(["radar", "profile", str(tmp_path / "absent"), "--out", str(out)]) == 2

    assert "absent does not exist" in caplog.text
    assert not out.exists()


def test_profile_command_rejects_a_folder_without_scans(
    vol2bird: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "notes.txt").write_text("no scans")

    assert main(["radar", "profile", str(tmp_path), "--out", str(tmp_path / "p.csv")]) == 2

    assert "no volume scans found" in caplog.text


def test_profile_command_reports_missing_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    scan = tmp_path / "KMPX20240516_040448_V06"
    scan.write_bytes(b"scan")

    assert main(["radar", "profile", str(scan), "--out", str(tmp_path / "p.csv")]) == 1

    assert "the docker command was not found" in caplog.text
