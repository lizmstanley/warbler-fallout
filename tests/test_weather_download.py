import io
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from types import TracebackType
from typing import Self

import pytest

from warbler_fallout.weather import download
from warbler_fallout.weather.download import DownloadThrottledError, PoliteDownloader, cached

URL = "https://example.test/asos.py"


class _Response(io.BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()


def _throttled(retry_after: str | None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(URL, 429, "Too Many Requests", headers, io.BytesIO())


def _answers(
    monkeypatch: pytest.MonkeyPatch, answers: list[urllib.error.HTTPError | bytes]
) -> None:
    def urlopen(request: object, timeout: float) -> _Response:
        answer = answers.pop(0)
        if isinstance(answer, urllib.error.HTTPError):
            raise answer
        return _Response(answer)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def test_a_throttled_request_waits_as_asked_and_tries_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answers(monkeypatch, [_throttled("7"), _throttled(None), b"body"])
    waits: list[float] = []
    downloader = PoliteDownloader(min_interval_s=2.0, clock=lambda: 100.0, sleep=waits.append)
    assert downloader(URL) == b"body"
    assert waits == [7.0, 2.0, 10.0, 2.0]


def test_a_request_still_throttled_after_every_attempt_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answers(monkeypatch, [_throttled("1") for _ in range(download.MAX_ATTEMPTS)])
    downloader = PoliteDownloader(min_interval_s=0.0, sleep=lambda _s: None)
    with pytest.raises(DownloadThrottledError) as error:
        downloader(URL)
    assert error.value.attempts == download.MAX_ATTEMPTS
    assert error.value.status == 429


def test_only_https_is_downloaded() -> None:
    with pytest.raises(ValueError, match="only https"):
        PoliteDownloader(min_interval_s=0.0)("file:///etc/passwd")


def test_cached_saves_a_kept_download_and_reads_it_back(tmp_path: Path) -> None:
    path = tmp_path / "iem" / "MSP-2024-05.csv"
    calls: list[int] = []

    def fetch() -> bytes:
        calls.append(1)
        return b"body"

    assert cached(path, True, fetch) == b"body"
    assert cached(path, True, fetch) == b"body"
    assert len(calls) == 1
    assert path.read_bytes() == b"body"


def test_cached_downloads_an_unkept_copy_every_time(tmp_path: Path) -> None:
    path = tmp_path / "MSP-2024-05.csv"
    path.write_bytes(b"stale")
    assert cached(path, False, lambda: b"fresh") == b"fresh"
    assert path.read_bytes() == b"stale"
