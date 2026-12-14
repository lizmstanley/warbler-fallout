"""NOAA NEXRAD Level II archive on AWS, read anonymously over HTTPS."""

import http.client
import logging
import os
import re
import shutil
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import BinaryIO
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

ARCHIVE_URL = "https://unidata-nexrad-level2.s3.amazonaws.com"
_S3_NAMESPACE = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
# Volume scans only, in every archive era: _V06 and _V08 now, _V03.gz and plain .gz in
# older years. Drops _MDM metadata files and anything else in the folder.
VOLUME_SCAN_NAME = re.compile(
    r"^(?P<site>[A-Z]{4})(?P<stamp>\d{8}_\d{6})(?:_V\d{2})?(?:\.gz)?$",
)
# A site writes about 300 objects a day; S3 returns up to 1000 a page.
_MAX_LISTING_PAGES = 10
_RETRY_DELAYS_SECONDS = (2.0, 4.0)
_TIMEOUT_SECONDS = 60

type Opener = Callable[[str], BinaryIO]
type Sleep = Callable[[float], None]


class ListingError(Exception):
    """A day folder could not be listed."""


class ListingUnavailableError(ListingError):
    def __init__(self, prefix: str, cause: Exception) -> None:
        super().__init__(f"radar archive: could not list {prefix}: {cause}")
        self.prefix = prefix


class ListingFormatError(ListingError):
    def __init__(self, prefix: str, element: str) -> None:
        super().__init__(f"radar archive: listing for {prefix} lacks {element}")
        self.prefix = prefix
        self.element = element


class ListingTooLongError(ListingError):
    def __init__(self, prefix: str, pages: int) -> None:
        super().__init__(f"radar archive: listing for {prefix} ran past {pages} pages")
        self.prefix = prefix
        self.pages = pages


class IncompleteScanError(Exception):
    def __init__(self, key: str, expected_size: int, actual_size: int) -> None:
        super().__init__(
            f"radar archive: {key} arrived with {actual_size} bytes, expected {expected_size}"
        )
        self.key = key
        self.expected_size = expected_size
        self.actual_size = actual_size


_TRANSIENT_ERRORS = (OSError, http.client.HTTPException, IncompleteScanError)


class DownloadOutcome(StrEnum):
    DOWNLOADED = "downloaded"
    ALREADY_PRESENT = "already present"
    FAILED = "failed"


@dataclass(frozen=True)
class VolumeScan:
    key: str
    site_id: str
    size: int
    scan_time: datetime

    @property
    def name(self) -> str:
        return self.key.rsplit("/", 1)[-1]

    def local_path(self, data_dir: Path) -> Path:
        """Mirrors the archive layout: ``<data_dir>/<SITE>/<YYYY>/<MM>/<DD>/<name>``, UTC date."""
        return data_dir / self.site_id / self.scan_time.strftime("%Y/%m/%d") / self.name


def open_url(url: str) -> BinaryIO:
    # Every URL is built on the fixed https ARCHIVE_URL.
    response: http.client.HTTPResponse = urllib.request.urlopen(url, timeout=_TIMEOUT_SECONDS)  # noqa: S310
    return response


def list_volume_scans(
    site_id: str, day: date, opener: Opener, sleep: Sleep
) -> Iterator[VolumeScan]:
    """Volume scans in the archive's ``day`` folder for ``site_id``, in key order.

    A folder can hold one scan twice, as ``_V06`` and ``_V06.gz``; only the first in key
    order is yielded for each site and scan time.
    """
    prefix = f"{day:%Y/%m/%d}/{site_id}/"
    token: str | None = None
    seen: set[tuple[str, datetime]] = set()
    for _ in range(_MAX_LISTING_PAGES):
        try:
            page = _with_retries(partial(_read_listing_page, prefix, token, opener), sleep)
        except (*_TRANSIENT_ERRORS, ElementTree.ParseError) as err:
            raise ListingUnavailableError(prefix, err) from err
        for scan in _volume_scans(page, prefix):
            if (scan.site_id, scan.scan_time) not in seen:
                seen.add((scan.site_id, scan.scan_time))
                yield scan
        token = page.findtext("s3:NextContinuationToken", namespaces=_S3_NAMESPACE)
        if token is None:
            return
    raise ListingTooLongError(prefix, _MAX_LISTING_PAGES)


def download_scan(
    scan: VolumeScan, data_dir: Path, opener: Opener, sleep: Sleep
) -> DownloadOutcome:
    """Save ``scan`` under ``data_dir`` unless a file of the expected size is already there."""
    target = scan.local_path(data_dir)
    if target.is_file() and target.stat().st_size == scan.size:
        return DownloadOutcome.ALREADY_PRESENT
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _with_retries(partial(_download_once, scan, target, opener), sleep)
    except _TRANSIENT_ERRORS as err:
        logger.error("radar archive: giving up on %s: %s", scan.key, err)
        return DownloadOutcome.FAILED
    return DownloadOutcome.DOWNLOADED


def _read_listing_page(prefix: str, token: str | None, opener: Opener) -> ElementTree.Element:
    query = {"list-type": "2", "prefix": prefix}
    if token is not None:
        query["continuation-token"] = token
    with opener(f"{ARCHIVE_URL}/?{urllib.parse.urlencode(query)}") as response:
        # Trusted source over HTTPS; Python's bundled expat refuses entity-expansion attacks.
        return ElementTree.fromstring(response.read())  # noqa: S314


def _volume_scans(page: ElementTree.Element, prefix: str) -> Iterator[VolumeScan]:
    for entry in page.iterfind("s3:Contents", _S3_NAMESPACE):
        key = _required_text(entry, "Key", prefix)
        name = key.removeprefix(prefix)
        match = VOLUME_SCAN_NAME.fullmatch(name)
        if match is None or not key.startswith(prefix):
            continue
        yield VolumeScan(
            key=key,
            site_id=match["site"],
            size=int(_required_text(entry, "Size", prefix)),
            scan_time=datetime.strptime(match["stamp"], "%Y%m%d_%H%M%S").replace(tzinfo=UTC),
        )


def _required_text(entry: ElementTree.Element, tag: str, prefix: str) -> str:
    text = entry.findtext(f"s3:{tag}", namespaces=_S3_NAMESPACE)
    if text is None:
        raise ListingFormatError(prefix, tag)
    return text


def _download_once(scan: VolumeScan, target: Path, opener: Opener) -> None:
    # The process id keeps two runs on overlapping nights off each other's partial file.
    partial_file = target.with_name(f"{target.name}.{os.getpid()}.part")
    try:
        with opener(f"{ARCHIVE_URL}/{scan.key}") as response, partial_file.open("wb") as out:
            shutil.copyfileobj(response, out)
        written = partial_file.stat().st_size
        if written != scan.size:
            raise IncompleteScanError(scan.key, scan.size, written)
        partial_file.replace(target)
    finally:
        partial_file.unlink(missing_ok=True)


def _with_retries[T](action: Callable[[], T], sleep: Sleep) -> T:
    for delay in _RETRY_DELAYS_SECONDS:
        try:
            return action()
        except _TRANSIENT_ERRORS as err:
            logger.warning("radar archive: %s; retrying in %.0f s", err, delay)
            sleep(delay)
    return action()
