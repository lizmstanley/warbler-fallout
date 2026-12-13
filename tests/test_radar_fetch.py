from datetime import date
from pathlib import Path

from radar_fakes import RecordingSleep, december_archive, listing_url

from warbler_fallout.radar.archive import DownloadOutcome
from warbler_fallout.radar.fetch import fetch_nights
from warbler_fallout.radar.night import nights_between
from warbler_fallout.radar.sites import SITES

KMPX = SITES["KMPX"]


def _names_by_night(results: list[tuple[date, str]]) -> dict[date, list[str]]:
    grouped: dict[date, list[str]] = {}
    for night_date, name in results:
        grouped.setdefault(night_date, []).append(name)
    return grouped


def test_fetch_saves_scans_between_sunset_and_sunrise_across_utc_midnight(
    tmp_path: Path,
) -> None:
    archive = december_archive()
    nights = tuple(nights_between(KMPX, date(2024, 12, 21), date(2024, 12, 21)))

    results = list(fetch_nights(nights, tmp_path, archive.open, RecordingSleep()))

    assert [result.scan.name for result in results] == [
        "KMPX20241221_223715_V06",
        "KMPX20241221_225456_V06",
        "KMPX20241221_235652_V06",
        "KMPX20241222_000542_V06",
        "KMPX20241222_134430_V06",
    ]
    assert {result.outcome for result in results} == {DownloadOutcome.DOWNLOADED}
    assert sorted(path.name for path in tmp_path.rglob("*") if path.is_file()) == [
        result.scan.name for result in results
    ]


def test_fetch_lists_each_archive_day_once_and_assigns_scans_to_their_night(
    tmp_path: Path,
) -> None:
    archive = december_archive()
    nights = tuple(nights_between(KMPX, date(2024, 12, 20), date(2024, 12, 21)))

    results = list(fetch_nights(nights, tmp_path, archive.open, RecordingSleep()))

    listing_requests = [url for url in archive.requests if "?" in url]
    assert listing_requests == [
        listing_url("2024/12/20/KMPX/"),
        listing_url("2024/12/21/KMPX/"),
        listing_url("2024/12/22/KMPX/"),
    ]
    by_night = _names_by_night([(r.night.local_date, r.scan.name) for r in results])
    assert by_night[date(2024, 12, 20)] == ["KMPX20241221_000727_V06"]
    assert len(by_night[date(2024, 12, 21)]) == 5


def test_second_fetch_skips_scans_already_saved(tmp_path: Path) -> None:
    nights = tuple(nights_between(KMPX, date(2024, 12, 21), date(2024, 12, 21)))
    list(fetch_nights(nights, tmp_path, december_archive().open, RecordingSleep()))
    archive = december_archive()

    results = list(fetch_nights(nights, tmp_path, archive.open, RecordingSleep()))

    assert len(results) == 5
    assert {result.outcome for result in results} == {DownloadOutcome.ALREADY_PRESENT}
    assert archive.object_requests() == []
