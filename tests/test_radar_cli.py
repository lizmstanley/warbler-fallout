import logging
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
