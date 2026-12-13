from pathlib import Path

import pytest

from warbler_fallout.cli import main
from warbler_fallout.weather import cli as weather_cli

FIXTURE = Path(__file__).parent / "fixtures" / "iem_msp_2024-05-21.csv"


class _RecordedDownloader:
    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = min_interval_s

    def __call__(self, url: str) -> bytes:
        return FIXTURE.read_bytes()


def test_weather_nights_writes_one_row_per_night(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(weather_cli, "PoliteDownloader", _RecordedDownloader)
    monkeypatch.setattr(weather_cli, "CACHE_DIR", tmp_path / "iem")
    out = tmp_path / "weather_nights.csv"
    status = main(
        ["weather", "nights", "--start", "2024-05-20", "--end", "2024-05-21", "--out", str(out)]
    )
    assert status == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert [line.split(",")[0] for line in lines] == ["night", "2024-05-20", "2024-05-21"]
    assert (tmp_path / "iem" / "MSP-2024-05.csv").exists()


def test_weather_nights_rejects_a_start_after_the_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "weather_nights.csv"
    with pytest.raises(SystemExit) as exit_info:
        main(
            ["weather", "nights", "--start", "2024-05-22", "--end", "2024-05-21", "--out", str(out)]
        )
    assert exit_info.value.code == 2
    assert "is after --end" in capsys.readouterr().err
    assert not out.exists()


def test_weather_nights_keeps_the_old_output_when_a_download_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _FailingDownloader:
        def __init__(self, min_interval_s: float) -> None:
            self.min_interval_s = min_interval_s

        def __call__(self, url: str) -> bytes:
            raise OSError("network down")

    monkeypatch.setattr(weather_cli, "PoliteDownloader", _FailingDownloader)
    monkeypatch.setattr(weather_cli, "CACHE_DIR", tmp_path / "iem")
    out = tmp_path / "weather_nights.csv"
    out.write_text("earlier run\n", encoding="utf-8")
    with pytest.raises(OSError, match="network down"):
        main(
            ["weather", "nights", "--start", "2024-05-20", "--end", "2024-05-21", "--out", str(out)]
        )
    assert out.read_text(encoding="utf-8") == "earlier run\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["weather_nights.csv"]
