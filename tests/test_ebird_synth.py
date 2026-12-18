from datetime import date
from pathlib import Path

import pytest

from warbler_fallout.cli import main
from warbler_fallout.ebird import MorningFilter, build_mornings
from warbler_fallout.ebird_synth import (
    ATTRIBUTION,
    OBS_FILE,
    SAMPLING_FILE,
    ChecklistKey,
    SightingsMissingColumnError,
    SightingsRowShapeError,
    SightingsValueError,
    locality_id,
    write_synthetic_ebd,
)

FIXTURES = Path(__file__).parent / "fixtures"
HEADER = "observer_key,location_key,county_code,observation_date,common_name,scientific_name,count"
SIGHTINGS = f"""{HEADER}
observer-secret-1,park-a,US-MN-053,2025-05-15,Yellow-rumped Warbler,Setophaga coronata,5
observer-secret-1,park-a,US-MN-053,2025-05-15,Palm Warbler,Setophaga palmarum,
observer-secret-1,park-a,US-MN-053,2025-05-15,American Robin,Turdus migratorius,3
observer-secret-2,park-a,US-MN-053,2025-05-15,Yellow-rumped Warbler,Setophaga coronata,2
observer-secret-1,park-b,US-MN-123,2025-05-16,"Warbler, Tennessee",Leiothlypis peregrina,4
observer-secret-3,park-c,US-MN-123,2025-05-17,American Robin,Turdus migratorius,1
"""
OVENBIRD = "Ovenbird,Seiurus aurocapilla"
GOOD_ROW = f"o,park,US-MN-053,2025-05-15,{OVENBIRD},1"
MAY_2025 = MorningFilter(
    counties=frozenset({"US-MN-053", "US-MN-123"}), start=date(2025, 5, 1), end=date(2025, 5, 31)
)


def write_sightings(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "sightings.csv"
    path.write_text(text, encoding="utf-8")
    return path


def run_synth(sightings: Path, out_dir: Path, *seed: str) -> int:
    return main(["ebird", "synth", "--sightings", str(sightings), "--out-dir", str(out_dir), *seed])


def locality(location_key: str, county_code: str) -> str:
    return locality_id(ChecklistKey("any", location_key, county_code, date(2025, 5, 1)))


def test_synth_output_runs_through_mornings(tmp_path: Path) -> None:
    out = tmp_path / "synthetic"

    assert run_synth(write_sightings(tmp_path, SIGHTINGS), out) == 0

    mornings = build_mornings(out / OBS_FILE, out / SAMPLING_FILE, MAY_2025)
    measures = {
        (m.locality_id, m.observation_date.isoformat()): (
            m.checklists,
            m.warbler_species,
            m.warbler_individuals,
        )
        for m in mornings
    }
    assert measures == {
        # Two observers make two checklists; the empty Palm Warbler count is present as X.
        (locality("park-a", "US-MN-053"), "2025-05-15"): (2, 2, 7),
        (locality("park-b", "US-MN-123"), "2025-05-16"): (1, 1, 4),
        (locality("park-c", "US-MN-123"), "2025-05-17"): (1, 0, 0),
    }


def test_every_synthetic_checklist_passes_the_effort_filters(tmp_path: Path) -> None:
    rows = [
        f"observer-{n},park-{n % 7},US-MN-053,2025-05-{n % 28 + 1:02},{OVENBIRD},1"
        for n in range(500)
    ]
    out = tmp_path / "synthetic"

    result = write_synthetic_ebd(write_sightings(tmp_path, "\n".join([HEADER, *rows])), out, 7)

    mornings = build_mornings(result.obs, result.sampling, MAY_2025)
    assert result.checklists == 500
    assert sum(m.checklists for m in mornings) == 500
    assert sum(m.warbler_individuals for m in mornings) == 500


def test_same_seed_gives_identical_files_and_another_seed_does_not(tmp_path: Path) -> None:
    sightings = write_sightings(tmp_path, SIGHTINGS)

    assert run_synth(sightings, tmp_path / "a", "--seed", "11") == 0
    assert run_synth(sightings, tmp_path / "b", "--seed", "11") == 0
    assert run_synth(sightings, tmp_path / "c", "--seed", "12") == 0

    for name in (OBS_FILE, SAMPLING_FILE):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    a_sampling = (tmp_path / "a" / SAMPLING_FILE).read_bytes()
    assert a_sampling != (tmp_path / "c" / SAMPLING_FILE).read_bytes()


def test_headers_match_the_ebd_files_and_observer_keys_stay_out(tmp_path: Path) -> None:
    out = tmp_path / "synthetic"

    assert run_synth(write_sightings(tmp_path, SIGHTINGS), out) == 0

    for name, fixture in (
        (OBS_FILE, "ebd_obs_sample.txt"),
        (SAMPLING_FILE, "ebd_sampling_sample.txt"),
    ):
        text = (out / name).read_text(encoding="utf-8")
        expected = (FIXTURES / fixture).read_text(encoding="utf-8").splitlines()[0]
        assert text.splitlines()[0] == expected
        assert "observer-secret" not in text


@pytest.mark.parametrize(
    ("row", "column", "value"),
    [
        ("o,park,US-MN-053,2025-05-15,Ovenbird,,1", "scientific_name", ""),
        ("o,park,US-MN-053,2025-05-15,Ovenbird,Seiurus aurocapilla,many", "count", "many"),
        ("o,park,US-MN-053,2025-05-15,Ovenbird,Seiurus aurocapilla,0", "count", "0"),
        (
            "o,park,US-MN-053,15 May 2025,Ovenbird,Seiurus aurocapilla,1",
            "observation_date",
            "15 May 2025",
        ),
        (
            'o,"park\tside",US-MN-053,2025-05-15,Ovenbird,Seiurus aurocapilla,1',
            "location_key",
            "park\tside",
        ),
        (
            "o,park,US-MN-053,20250515,Ovenbird,Seiurus aurocapilla,1",
            "observation_date",
            "20250515",
        ),
    ],
    ids=[
        "blank-scientific-name",
        "word-count",
        "zero-count",
        "bad-date",
        "tab-in-key",
        "basic-iso-date",
    ],
)
def test_bad_value_names_the_line_and_writes_nothing(
    tmp_path: Path, row: str, column: str, value: str
) -> None:
    sightings = write_sightings(tmp_path, f"{HEADER}\n{GOOD_ROW}\n{row}\n")
    out = tmp_path / "synthetic"

    with pytest.raises(SightingsValueError) as error:
        write_synthetic_ebd(sightings, out, 0)

    assert (error.value.line, error.value.column, error.value.value) == (3, column, value)
    assert list(out.iterdir()) == []


def test_missing_column_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sightings = write_sightings(tmp_path, SIGHTINGS.replace("scientific_name", "species"))

    with pytest.raises(SightingsMissingColumnError) as error:
        write_synthetic_ebd(sightings, tmp_path / "synthetic", 0)
    assert error.value.column == "scientific_name"

    assert run_synth(sightings, tmp_path / "synthetic") == 1
    assert "no 'scientific_name' column" in capsys.readouterr().err


def test_ebird_is_credited_and_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    sightings = tmp_path / "sightings.csv"
    sightings.write_text(SIGHTINGS, encoding="utf-8-sig")
    out = tmp_path / "synthetic"

    result = write_synthetic_ebd(sightings, out, 0)

    assert result.checklists == 4
    assert result.attribution.read_text(encoding="utf-8") == ATTRIBUTION


@pytest.mark.parametrize(
    ("row", "fields"),
    [(f"{GOOD_ROW},000", 8), ("o,park,US-MN-053,2025-05-15,Ovenbird,Seiurus aurocapilla", 6)],
    ids=["extra-field", "missing-count-field"],
)
def test_row_with_the_wrong_field_count_is_rejected(tmp_path: Path, row: str, fields: int) -> None:
    sightings = write_sightings(tmp_path, f"{HEADER}\n{GOOD_ROW}\n{row}\n")

    with pytest.raises(SightingsRowShapeError) as error:
        write_synthetic_ebd(sightings, tmp_path / "synthetic", 0)

    assert (error.value.line, error.value.fields, error.value.columns) == (3, fields, 7)
    assert not (tmp_path / "synthetic" / OBS_FILE).exists()
