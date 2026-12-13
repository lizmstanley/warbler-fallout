import csv
from datetime import date
from pathlib import Path

import pytest

from warbler_fallout.cli import main
from warbler_fallout.ebird import (
    ATTRIBUTION,
    EbdMissingColumnError,
    EbdValueError,
    MorningFilter,
    build_mornings,
    warbler_names,
)

FIXTURES = Path(__file__).parent / "fixtures"
OBS = FIXTURES / "ebd_obs_sample.txt"
SAMPLING = FIXTURES / "ebd_sampling_sample.txt"
MAY_2025 = MorningFilter(
    counties=frozenset({"US-MN-053", "US-MN-123"}), start=date(2025, 5, 1), end=date(2025, 5, 31)
)


def run_mornings(out: Path, *, start: str = "2025-05-01", end: str = "2025-05-31") -> int:
    return main(
        [
            "ebird",
            "mornings",
            "--obs",
            str(OBS),
            "--sampling",
            str(SAMPLING),
            "--counties",
            "US-MN-053, US-MN-123",
            "--start",
            start,
            "--end",
            end,
            "--out",
            str(out),
        ]
    )


def test_mornings_command_writes_effort_adjusted_rows(tmp_path: Path) -> None:
    out = tmp_path / "output" / "mornings.csv"

    assert run_mornings(out) == 0

    with out.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows == [
        [
            "locality_id",
            "observation_date",
            "checklists",
            "birder_hours",
            "warbler_species",
            "warbler_individuals",
            "warblers_per_birder_hour",
        ],
        # S1 (traveling, 2 observers x 1.5 h) and S2 (no warblers); X counts as a species only.
        ["L1", "2025-05-15", "2", "4.0", "3", "9", "2.25"],
        # Group G1 counted once (3 observers x 2 h) plus S12 at the 5 h and 5 km limits.
        ["L2", "2025-05-16", "2", "11.0", "4", "9", "0.818"],
        ["L4", "2025-05-31", "1", "0.5", "1", "7", "14.0"],
        ["L5", "2025-05-20", "1", "1.0", "0", "0", "0.0"],
        # Group G2 keeps S17 (1 observer), not S18 (2 observers). Nothing on 2025-05-22 is
        # kept: a noon start, no observer count, no traveling distance, and 0 minutes.
        ["L6", "2025-05-21", "1", "1.0", "1", "1", "1.0"],
    ]
    assert (tmp_path / "output" / "mornings.attribution.txt").read_text(
        encoding="utf-8"
    ) == ATTRIBUTION


def test_mornings_are_sorted_by_location_then_date() -> None:
    mornings = build_mornings(OBS, SAMPLING, MAY_2025)

    keys = [(m.locality_id, m.observation_date) for m in mornings]
    assert keys == sorted(keys)


def test_end_before_start_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "mornings.csv"

    assert run_mornings(out, start="2025-05-31", end="2025-05-01") == 2
    assert "--end is before --start" in capsys.readouterr().err
    assert not out.exists()


def test_missing_column_names_the_column(tmp_path: Path) -> None:
    sampling = tmp_path / "sampling.txt"
    lines = SAMPLING.read_text(encoding="utf-8").splitlines()
    sampling.write_text(
        "\n".join(line.replace("PROTOCOL CODE", "PROTOCOL") for line in lines),
        encoding="utf-8",
    )

    with pytest.raises(EbdMissingColumnError) as error:
        build_mornings(OBS, sampling, MAY_2025)
    assert error.value.column == "PROTOCOL CODE"


def test_non_numeric_count_names_the_line(tmp_path: Path) -> None:
    obs = tmp_path / "obs.txt"
    text = OBS.read_text(encoding="utf-8")
    obs.write_text(
        text.replace("Setophaga palmarum\t\t\t\t7", "Setophaga palmarum\t\t\t\tmany"),
        encoding="utf-8",
    )

    with pytest.raises(EbdValueError) as error:
        build_mornings(obs, SAMPLING, MAY_2025)
    assert (error.value.column, error.value.value) == ("OBSERVATION COUNT", "many")
    assert error.value.line == 18


def test_unreadable_input_returns_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "ebird",
            "mornings",
            "--obs",
            str(tmp_path / "missing.txt"),
            "--sampling",
            str(SAMPLING),
            "--counties",
            "US-MN-053",
            "--start",
            "2025-05-01",
            "--end",
            "2025-05-31",
            "--out",
            str(tmp_path / "mornings.csv"),
        ]
    )

    assert code == 1
    assert "missing.txt" in capsys.readouterr().err


def test_warbler_list_is_parulidae_only() -> None:
    names = warbler_names()

    assert {"Setophaga aestiva", "Setophaga coronata", "Seiurus aurocapilla"} <= names
    assert "Icteria virens" not in names
    assert "Peucedramus taeniatus" not in names
