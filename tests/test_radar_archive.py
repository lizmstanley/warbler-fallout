from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from radar_fakes import FakeArchive, RecordingSleep, listing_url, object_url

from warbler_fallout.radar.archive import (
    DownloadOutcome,
    ListingFormatError,
    ListingUnavailableError,
    VolumeScan,
    download_scan,
    list_volume_scans,
)

PREFIX = "2024/12/22/KMPX/"
DAY = date(2024, 12, 22)


def _page(keys: list[str], next_page: str | None = None) -> bytes:
    contents = "".join(f"<Contents><Key>{key}</Key><Size>10</Size></Contents>" for key in keys)
    truncation = (
        f"<IsTruncated>true</IsTruncated><NextContinuationToken>{next_page}</NextContinuationToken>"
        if next_page
        else "<IsTruncated>false</IsTruncated>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"{truncation}{contents}</ListBucketResult>"
    ).encode()


def _scan(size: int = 8) -> VolumeScan:
    return VolumeScan(
        key=f"{PREFIX}KMPX20241222_000542_V06",
        site_id="KMPX",
        size=size,
        scan_time=datetime(2024, 12, 22, 0, 5, 42, tzinfo=UTC),
    )


def test_listing_yields_volume_scans_and_skips_metadata_files() -> None:
    archive = FakeArchive()
    archive.serve_listing(PREFIX, "KMPX-2024-12-22.xml")

    scans = list(list_volume_scans("KMPX", DAY, archive.open, RecordingSleep()))

    assert [scan.name for scan in scans] == [
        "KMPX20241222_000542_V06",
        "KMPX20241222_134430_V06",
        "KMPX20241222_135255_V06",
        "KMPX20241222_140118_V06",
    ]
    assert scans[0].size == 2022862
    assert scans[0].scan_time == datetime(2024, 12, 22, 0, 5, 42, tzinfo=UTC)


def test_listing_follows_continuation_tokens() -> None:
    archive = FakeArchive()
    archive.bodies[listing_url(PREFIX)] = _page(
        [f"{PREFIX}KMPX20241222_000100_V06", f"{PREFIX}KMPX20241222_000100_V06_MDM"],
        next_page="page/2+",
    )
    archive.bodies[listing_url(PREFIX, "page/2+")] = _page(
        [
            f"{PREFIX}KMPX20241222_000900_V08.gz",
            f"{PREFIX}KMPX20241222_001100_V03.gz",
            f"{PREFIX}KMPX20241222_001300.gz",
            f"{PREFIX}KMPX20241222_001700_V06.part",
        ]
    )

    scans = list(list_volume_scans("KMPX", DAY, archive.open, RecordingSleep()))

    assert [scan.name for scan in scans] == [
        "KMPX20241222_000100_V06",
        "KMPX20241222_000900_V08.gz",
        "KMPX20241222_001100_V03.gz",
        "KMPX20241222_001300.gz",
    ]


def test_listing_yields_one_scan_per_scan_time_when_the_folder_holds_it_twice() -> None:
    archive = FakeArchive()
    archive.bodies[listing_url(PREFIX)] = _page(
        [f"{PREFIX}KMPX20241222_000100_V06", f"{PREFIX}KMPX20241222_000100_V06.gz"],
        next_page="page/2",
    )
    archive.bodies[listing_url(PREFIX, "page/2")] = _page(
        [f"{PREFIX}KMPX20241222_000100_V08", f"{PREFIX}KMPX20241222_000900_V06.gz"]
    )

    scans = list(list_volume_scans("KMPX", DAY, archive.open, RecordingSleep()))

    assert [scan.name for scan in scans] == [
        "KMPX20241222_000100_V06",
        "KMPX20241222_000900_V06.gz",
    ]


def test_listing_entry_without_size_is_a_format_error() -> None:
    archive = FakeArchive()
    archive.bodies[listing_url(PREFIX)] = _page([f"{PREFIX}KMPX20241222_000100_V06"]).replace(
        b"<Size>10</Size>", b""
    )

    with pytest.raises(ListingFormatError, match="Size"):
        list(list_volume_scans("KMPX", DAY, archive.open, RecordingSleep()))


def test_listing_gives_up_after_three_attempts() -> None:
    archive = FakeArchive()
    archive.errors[listing_url(PREFIX)] = [OSError("reset")] * 3
    sleep = RecordingSleep()

    with pytest.raises(ListingUnavailableError, match=PREFIX) as error:
        list(list_volume_scans("KMPX", DAY, archive.open, sleep))
    assert isinstance(error.value.__cause__, OSError)
    assert len(archive.requests) == 3
    assert sleep.delays == [2.0, 4.0]


def test_download_saves_scan_under_its_archive_date(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    archive.serve_object(scan.key, scan.size)

    outcome = download_scan(scan, tmp_path, archive.open, RecordingSleep())

    target = tmp_path / "KMPX" / "2024" / "12" / "22" / "KMPX20241222_000542_V06"
    assert outcome is DownloadOutcome.DOWNLOADED
    assert target.read_bytes() == b"x" * scan.size
    assert list(target.parent.iterdir()) == [target]


def test_download_skips_file_already_saved_at_expected_size(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    target = scan.local_path(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"y" * scan.size)

    outcome = download_scan(scan, tmp_path, archive.open, RecordingSleep())

    assert outcome is DownloadOutcome.ALREADY_PRESENT
    assert archive.requests == []
    assert target.read_bytes() == b"y" * scan.size


def test_download_replaces_file_of_wrong_size(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    archive.serve_object(scan.key, scan.size)
    target = scan.local_path(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"y")

    outcome = download_scan(scan, tmp_path, archive.open, RecordingSleep())

    assert outcome is DownloadOutcome.DOWNLOADED
    assert target.read_bytes() == b"x" * scan.size


def test_download_retries_with_backoff_then_succeeds(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    archive.serve_object(scan.key, scan.size)
    archive.errors[object_url(scan.key)] = [OSError("reset"), TimeoutError("slow")]
    sleep = RecordingSleep()

    outcome = download_scan(scan, tmp_path, archive.open, sleep)

    assert outcome is DownloadOutcome.DOWNLOADED
    assert sleep.delays == [2.0, 4.0]


def test_download_reports_failure_after_three_attempts(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    archive.errors[object_url(scan.key)] = [OSError("reset")] * 3

    outcome = download_scan(scan, tmp_path, archive.open, RecordingSleep())

    assert outcome is DownloadOutcome.FAILED
    assert len(archive.requests) == 3
    assert list(scan.local_path(tmp_path).parent.iterdir()) == []


def test_download_of_short_body_fails_and_leaves_no_file(tmp_path: Path) -> None:
    archive = FakeArchive()
    scan = _scan()
    archive.serve_object(scan.key, scan.size - 1)

    outcome = download_scan(scan, tmp_path, archive.open, RecordingSleep())

    assert outcome is DownloadOutcome.FAILED
    assert len(archive.requests) == 3
    assert list(scan.local_path(tmp_path).parent.iterdir()) == []
