"""An in-memory stand-in for the NEXRAD archive's HTTPS endpoint."""

import io
import re
import urllib.parse
from pathlib import Path
from typing import BinaryIO

from warbler_fallout.radar.archive import ARCHIVE_URL

FIXTURES = Path(__file__).parent / "fixtures" / "s3"
EMPTY_LISTING = (
    b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
    b"<IsTruncated>false</IsTruncated></ListBucketResult>"
)


def listing_url(prefix: str, token: str | None = None) -> str:
    query = {"list-type": "2", "prefix": prefix}
    if token is not None:
        query["continuation-token"] = token
    return f"{ARCHIVE_URL}/?{urllib.parse.urlencode(query)}"


def object_url(key: str) -> str:
    return f"{ARCHIVE_URL}/{key}"


class FakeArchive:
    """Serves bodies by URL; queued errors for a URL are raised before its body is served."""

    def __init__(self) -> None:
        self.bodies: dict[str, bytes] = {}
        self.errors: dict[str, list[Exception]] = {}
        self.requests: list[str] = []

    def serve_listing(self, prefix: str, fixture: str) -> None:
        self.bodies[listing_url(prefix)] = (FIXTURES / fixture).read_bytes()

    def serve_object(self, key: str, size: int) -> None:
        self.bodies[object_url(key)] = b"x" * size

    def open(self, url: str) -> BinaryIO:
        self.requests.append(url)
        pending = self.errors.get(url)
        if pending:
            raise pending.pop(0)
        if url not in self.bodies:
            raise OSError(f"fake archive: nothing at {url}")
        return io.BytesIO(self.bodies[url])

    def object_requests(self) -> list[str]:
        return [url for url in self.requests if "?" not in url]


class RecordingSleep:
    def __init__(self) -> None:
        self.delays: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def december_archive() -> FakeArchive:
    archive = FakeArchive()
    archive.bodies[listing_url("2024/12/20/KMPX/")] = EMPTY_LISTING
    for day in (21, 22):
        fixture = f"KMPX-2024-12-{day}.xml"
        archive.serve_listing(f"2024/12/{day}/KMPX/", fixture)
        text = (FIXTURES / fixture).read_text()
        for key, size in re.findall(r"<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", text):
            archive.serve_object(key, int(size))
    return archive
