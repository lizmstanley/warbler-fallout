import csv
import signal
import threading
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from warbler_fallout.cli import main
from warbler_fallout.radar.backfill import (
    ARCHIVE_LAG,
    SEASONS,
    BackfillPaths,
    NightResult,
    NightStatus,
    NightSteps,
    ScanDownloadError,
    backfill_nights,
    ended_nights,
    pending_nights,
    season_nights,
    write_run_log,
    write_tables,
)
from warbler_fallout.radar.night import Night, night_of
from warbler_fallout.radar.sites import SITES
from warbler_fallout.radar.summary import NightSummary
from warbler_fallout.radar.vol2bird import ContainerRunError

KMPX = SITES["KMPX"]
KARX = SITES["KARX"]


class StubSteps:
    """Fetch writes ``scans`` scan files per night, ``unprofiled`` of which get no profile;
    nights in ``fail_fetch`` fail once each."""

    def __init__(
        self,
        fail_fetch: Sequence[date] = (),
        fail_profile: Sequence[date] = (),
        expected_scans: float = 2.0,
        scans: int = 2,
        unprofiled: int = 0,
    ) -> None:
        self.fail_fetch = set(fail_fetch)
        self.fail_profile = set(fail_profile)
        self.expected_scans = expected_scans
        self.scans = scans
        self.unprofiled = unprofiled
        self.fetched: Counter[tuple[str, date]] = Counter()
        self._lock = threading.Lock()

    def steps(self) -> NightSteps:
        return NightSteps(self.fetch, self.profile, self.summarize)

    def fetch(self, night: Night, data_dir: Path) -> tuple[Path, ...]:
        with self._lock:
            self.fetched[(night.site.id, night.local_date)] += 1
            if night.local_date in self.fail_fetch:
                self.fail_fetch.discard(night.local_date)
                raise ScanDownloadError(night, 3)
        folder = data_dir / night.site.id / str(night.local_date)
        folder.mkdir(parents=True, exist_ok=True)
        scans = tuple(folder / f"scan-{n}" for n in range(1, self.scans + 1))
        for scan in scans:
            scan.write_bytes(b"scan")
        return scans

    def profile(self, scans: Sequence[Path], out: Path) -> int:
        if any(scan.parent.name in {str(day) for day in self.fail_profile} for scan in scans):
            raise ContainerRunError(scans[0].parent, 125, "docker daemon not running")
        return self.unprofiled

    def summarize(self, night: Night, profiles: Path) -> NightSummary:
        return NightSummary(
            night=night,
            scans=2,
            expected_scans=self.expected_scans,
            migration_traffic=100.0,
            peak_density=5.0,
            peak_time=night.start + timedelta(hours=3),
            direction=10.0,
            ground_speed=40.0,
            flight_height=600.0,
            rain_scans=0,
        )


def _nights(*days: int) -> tuple[Night, ...]:
    return tuple(night_of(KMPX, date(2024, 5, day)) for day in days)


def _paths(tmp_path: Path) -> BackfillPaths:
    return BackfillPaths(scans=tmp_path / "scans", out=tmp_path / "out")


def _run(
    nights: Sequence[Night],
    stub: StubSteps,
    paths: BackfillPaths,
    *,
    keep_scans: bool = False,
    workers: int = 2,
) -> list[NightResult]:
    results: list[NightResult] = []
    backfill_nights(
        pending_nights(nights, paths),
        stub.steps(),
        paths,
        keep_scans=keep_scans,
        workers=workers,
        on_result=results.append,
        stop=threading.Event(),
    )
    return results


def test_resume_skips_nights_already_done(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    first = StubSteps()
    _run(_nights(14, 15), first, paths)

    second = StubSteps()
    results = _run(_nights(14, 15, 16), second, paths)

    assert list(second.fetched) == [("KMPX", date(2024, 5, 16))]
    assert [result.night.local_date for result in results] == [date(2024, 5, 16)]


def test_failed_night_has_no_done_marker_and_runs_again_next_time(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    stub = StubSteps(fail_fetch=[date(2024, 5, 15)])

    first = {result.night.local_date: result for result in _run(_nights(14, 15), stub, paths)}
    assert first[date(2024, 5, 15)].status is NightStatus.FAILED
    assert "3 scans of KMPX night of 2024-05-15 failed" in first[date(2024, 5, 15)].notes[0]
    assert pending_nights(_nights(14, 15), paths) == _nights(15)

    second = _run(_nights(14, 15), stub, paths)

    assert [(r.night.local_date, r.status) for r in second] == [
        (date(2024, 5, 15), NightStatus.DONE)
    ]
    assert stub.fetched[("KMPX", date(2024, 5, 15))] == 2
    assert stub.fetched[("KMPX", date(2024, 5, 14))] == 1


def test_workers_run_each_night_once(tmp_path: Path) -> None:
    stub = StubSteps()
    nights = tuple(night_of(KMPX, date(2024, 5, 1) + timedelta(days=n)) for n in range(20))

    results = _run(nights, stub, _paths(tmp_path), workers=4)

    assert sorted(stub.fetched.values()) == [1] * 20
    assert sorted(result.night.local_date for result in results) == [n.local_date for n in nights]


def test_an_unexpected_error_cancels_nights_not_yet_started(tmp_path: Path) -> None:
    stub = StubSteps()
    nights = tuple(night_of(KMPX, date(2024, 5, 1) + timedelta(days=n)) for n in range(20))

    def failing_fetch(night: Night, data_dir: Path) -> tuple[Path, ...]:
        stub.fetch(night, data_dir)
        raise OSError("disk full")

    steps = NightSteps(failing_fetch, stub.profile, stub.summarize)
    with pytest.raises(OSError, match="disk full"):
        backfill_nights(
            nights,
            steps,
            _paths(tmp_path),
            keep_scans=False,
            workers=1,
            on_result=print,
            stop=threading.Event(),
        )

    assert sum(stub.fetched.values()) < 20


def test_a_night_still_running_when_another_raises_is_passed_on(tmp_path: Path) -> None:
    stub = StubSteps()
    paths = _paths(tmp_path)
    nights = _nights(14, 15, 16, 17)
    second_started = threading.Event()

    def fetch(night: Night, data_dir: Path) -> tuple[Path, ...]:
        if night.local_date != date(2024, 5, 15):
            second_started.wait(timeout=5)
            raise OSError("disk full")
        second_started.set()
        time.sleep(0.2)
        return stub.fetch(night, data_dir)

    steps = NightSteps(fetch, stub.profile, stub.summarize)
    results: list[NightResult] = []
    with pytest.raises(OSError, match="disk full"):
        backfill_nights(
            nights,
            steps,
            paths,
            keep_scans=False,
            workers=2,
            on_result=results.append,
            stop=threading.Event(),
        )

    assert [(r.night.local_date, r.status) for r in results] == [
        (date(2024, 5, 15), NightStatus.DONE)
    ]
    assert list(stub.fetched) == [("KMPX", date(2024, 5, 15))]


def test_a_stop_lets_nights_in_progress_finish_and_starts_no_more(tmp_path: Path) -> None:
    stub = StubSteps()
    paths = _paths(tmp_path)
    stop = threading.Event()
    both_started = threading.Barrier(2, timeout=5)

    def fetch(night: Night, data_dir: Path) -> tuple[Path, ...]:
        both_started.wait()
        if night.local_date == date(2024, 5, 1):
            stop.set()
        return stub.fetch(night, data_dir)

    steps = NightSteps(fetch, stub.profile, stub.summarize)
    results: list[NightResult] = []
    backfill_nights(
        _nights(1, 2, 3, 4, 5, 6),
        steps,
        paths,
        keep_scans=False,
        workers=2,
        on_result=results.append,
        stop=stop,
    )

    assert sorted((r.night.local_date, r.status) for r in results) == [
        (date(2024, 5, 1), NightStatus.DONE),
        (date(2024, 5, 2), NightStatus.DONE),
    ]
    assert sorted(stub.fetched) == [("KMPX", date(2024, 5, 1)), ("KMPX", date(2024, 5, 2))]
    assert sorted(m.name for m in (paths.out / "KMPX" / "done").iterdir()) == [
        "2024-05-01.csv",
        "2024-05-02.csv",
    ]


def test_a_keyboard_interrupt_leaves_nights_in_progress_unwaited(tmp_path: Path) -> None:
    stub = StubSteps()
    release = threading.Event()

    def fetch(night: Night, data_dir: Path) -> tuple[Path, ...]:
        if night.local_date == date(2024, 5, 2):
            release.wait(timeout=5)
        return stub.fetch(night, data_dir)

    def interrupt(result: NightResult) -> None:
        raise KeyboardInterrupt

    steps = NightSteps(fetch, stub.profile, stub.summarize)
    try:
        with pytest.raises(KeyboardInterrupt):
            backfill_nights(
                _nights(1, 2, 3),
                steps,
                _paths(tmp_path),
                keep_scans=False,
                workers=2,
                on_result=interrupt,
                stop=threading.Event(),
            )
        assert sorted(stub.fetched) == [("KMPX", date(2024, 5, 1))]
    finally:
        release.set()


def test_ended_nights_keeps_a_night_once_it_ended_a_day_ago() -> None:
    nights = _nights(14)
    lag_over = nights[0].end + ARCHIVE_LAG

    assert ended_nights(nights, lag_over) == nights
    assert ended_nights(nights, lag_over - timedelta(seconds=1)) == ()


def test_scans_are_deleted_once_the_night_is_done(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    _run(_nights(14), StubSteps(), paths)

    assert not list(paths.scans.rglob("scan-*"))


def test_keep_scans_leaves_scans_on_disk(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    _run(_nights(14), StubSteps(), paths, keep_scans=True)

    assert len(list(paths.scans.rglob("scan-*"))) == 2


def test_scans_stay_when_profiling_fails(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    (result,) = _run(_nights(14), StubSteps(fail_profile=[date(2024, 5, 14)]), paths)

    assert result.status is NightStatus.FAILED
    assert result.notes == (
        f"vol2bird: docker could not run on {paths.scans / 'KMPX' / '2024-05-14'} (exit 125): "
        "docker daemon not running",
    )
    assert len(list(paths.scans.rglob("scan-*"))) == 2
    assert not paths.done_marker(result.night).exists()


def test_gappy_night_is_done_and_flagged(tmp_path: Path) -> None:
    (result,) = _run(_nights(14), StubSteps(expected_scans=85.0), _paths(tmp_path))

    assert result.status is NightStatus.DONE
    assert result.is_flagged
    assert result.notes == ("gap: 2 of about 85 expected scans",)


@pytest.mark.parametrize(
    "unprofiled",
    [pytest.param(1, id="1 of 90"), pytest.param(9, id="9 of 90, exactly 10%")],
)
def test_night_with_at_most_a_tenth_of_scans_unprofiled_is_done_with_a_remark(
    tmp_path: Path, unprofiled: int
) -> None:
    (result,) = _run(_nights(14), StubSteps(scans=90, unprofiled=unprofiled), _paths(tmp_path))

    assert result.status is NightStatus.DONE
    assert not result.is_flagged
    assert result.remarks == (f"no profile from {unprofiled} of 90 scans",)


def test_night_with_over_a_tenth_of_scans_unprofiled_is_flagged(tmp_path: Path) -> None:
    (result,) = _run(_nights(14), StubSteps(scans=90, unprofiled=10), _paths(tmp_path))

    assert result.is_flagged
    assert result.notes == ("no profile from 10 of 90 scans",)
    assert result.remarks == ()


def test_night_flagged_for_gaps_keeps_its_unprofiled_remark(tmp_path: Path) -> None:
    stub = StubSteps(expected_scans=85.0, scans=90, unprofiled=1)

    (result,) = _run(_nights(14), stub, _paths(tmp_path))

    assert result.notes == ("gap: 2 of about 85 expected scans",)
    assert result.remarks == ("no profile from 1 of 90 scans",)


def test_night_flagged_for_gaps_and_unprofiled_scans_keeps_both_reasons(tmp_path: Path) -> None:
    stub = StubSteps(expected_scans=85.0, scans=90, unprofiled=10)

    (result,) = _run(_nights(14), stub, _paths(tmp_path))

    assert result.notes == (
        "gap: 2 of about 85 expected scans",
        "no profile from 10 of 90 scans",
    )
    assert result.remarks == ()


def test_tables_hold_every_done_night_per_site_in_date_order(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    nights = (*_nights(16, 14, 15), night_of(KARX, date(2024, 5, 14)))
    _run(nights, StubSteps(), paths, workers=3)

    write_tables(paths, ["KARX", "KMPX"])

    with paths.table("KMPX").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [(row["radar"], row["night"]) for row in rows] == [
        ("KMPX", "2024-05-14"),
        ("KMPX", "2024-05-15"),
        ("KMPX", "2024-05-16"),
    ]
    assert rows[0]["migration_traffic"] == "100.0"
    assert paths.table("KARX").read_text().count("\n") == 2


def test_run_log_counts_nights_and_gives_reasons(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    results = _run(
        _nights(14, 15), StubSteps(fail_fetch=[date(2024, 5, 15)], expected_scans=85.0), paths
    )

    log = write_run_log(paths.out, datetime(2026, 12, 13, 20, 0, tzinfo=UTC), 3, 2, results)

    assert log.name == "backfill-20261213T200000Z.log"
    lines = log.read_text().splitlines()
    assert lines[1] == "1 done (1 flagged), 3 already done, 1 failed"
    assert lines[2] == "KMPX 2024-05-14 flagged: gap: 2 of about 85 expected scans"
    assert lines[3].startswith("KMPX 2024-05-15 failed: radar backfill: 3 scans")


def test_run_log_reports_unflagged_unprofiled_scans_on_a_note_line(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    results = _run(_nights(14), StubSteps(scans=90, unprofiled=2), paths)

    log = write_run_log(paths.out, datetime(2026, 12, 13, 20, 0, tzinfo=UTC), 0, 1, results)

    assert log.read_text().splitlines()[1:] == [
        "1 done (0 flagged), 0 already done, 0 failed",
        "KMPX 2024-05-14 note: no profile from 2 of 90 scans",
    ]


def test_season_nights_cover_each_season_once_per_site_and_year() -> None:
    spring = [season for season in SEASONS if season.name == "spring"]

    nights = season_nights([KMPX, KMPX, KARX], [2024, 2024], spring)

    kmpx = [night.local_date for night in nights if night.site is KMPX]
    assert len(kmpx) == 57
    assert (kmpx[0], kmpx[-1]) == (date(2024, 4, 15), date(2024, 6, 10))
    assert len(nights) == 114


def test_fall_season_runs_august_10_to_october_15() -> None:
    fall = [season for season in SEASONS if season.name == "fall"]

    nights = season_nights([KMPX], [2023], fall)

    assert (nights[0].local_date, nights[-1].local_date) == (date(2023, 8, 10), date(2023, 10, 15))
    assert len(nights) == 67


def test_backfill_command_writes_table_and_log_then_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSteps()
    monkeypatch.setattr("warbler_fallout.radar.cli.NIGHT_STEPS", stub.steps())
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)
    args = [
        "radar",
        "backfill",
        "--sites",
        "kmpx",
        "--years",
        "2024",
        "--season",
        "spring",
        "--data-dir",
        str(tmp_path / "scans"),
        "--out-dir",
        str(tmp_path / "out"),
    ]

    assert main(args) == 0
    assert main(args) == 0

    assert sum(stub.fetched.values()) == 57
    table = (tmp_path / "out" / "KMPX" / "nights.csv").read_text().splitlines()
    assert len(table) == 58
    logs = sorted((tmp_path / "out").glob("backfill-*.log"))
    assert "0 done (0 flagged), 57 already done, 0 failed" in logs[-1].read_text()


def test_backfill_command_exits_nonzero_when_a_night_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSteps(fail_fetch=[date(2024, 4, 20)])
    monkeypatch.setattr("warbler_fallout.radar.cli.NIGHT_STEPS", stub.steps())
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)

    exit_code = main(
        [
            "radar",
            "backfill",
            "--sites",
            "KMPX",
            "--years",
            "2024",
            "--season",
            "spring",
            "--workers",
            "3",
            "--data-dir",
            str(tmp_path / "scans"),
            "--out-dir",
            str(tmp_path / "out"),
        ]
    )

    assert exit_code == 1
    assert len((tmp_path / "out" / "KMPX" / "nights.csv").read_text().splitlines()) == 57


def test_backfill_command_writes_run_log_when_an_unexpected_error_stops_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSteps(fail_fetch=[date(2024, 4, 16)])

    def fetch_until_disk_full(night: Night, data_dir: Path) -> tuple[Path, ...]:
        if night.local_date >= date(2024, 4, 18):
            raise OSError("disk full")
        return stub.fetch(night, data_dir)

    steps = NightSteps(fetch_until_disk_full, stub.profile, stub.summarize)
    monkeypatch.setattr("warbler_fallout.radar.cli.NIGHT_STEPS", steps)
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)
    out = tmp_path / "out"

    with pytest.raises(OSError, match="disk full"):
        main(
            [
                "radar",
                "backfill",
                "--sites",
                "KMPX",
                "--years",
                "2024",
                "--season",
                "spring",
                "--workers",
                "1",
                "--data-dir",
                str(tmp_path / "scans"),
                "--out-dir",
                str(out),
            ]
        )

    (log,) = out.glob("backfill-*.log")
    lines = log.read_text().splitlines()
    assert lines[1:] == [
        "2 done (0 flagged), 0 already done, 1 failed",
        "stopped early: 54 nights not run",
        "KMPX 2024-04-16 failed: radar backfill: 3 scans of KMPX night of 2024-04-16 failed "
        "to download",
    ]


def _backfill_args(tmp_path: Path, workers: int) -> list[str]:
    return [
        "radar",
        "backfill",
        "--sites",
        "KMPX",
        "--years",
        "2024",
        "--season",
        "spring",
        "--workers",
        str(workers),
        "--data-dir",
        str(tmp_path / "scans"),
        "--out-dir",
        str(tmp_path / "out"),
    ]


def test_first_stop_signal_finishes_nights_in_progress_and_a_rerun_runs_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSteps()
    monkeypatch.setattr("warbler_fallout.radar.cli.NIGHT_STEPS", stub.steps())
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)
    reported: list[NightResult] = []

    def report_then_stop(result: NightResult, position: int, total: int) -> None:
        reported.append(result)
        if position == 1:
            signal.raise_signal(signal.SIGINT)

    monkeypatch.setattr("warbler_fallout.radar.cli._report_result", report_then_stop)
    args = _backfill_args(tmp_path, workers=2)

    assert main(args) == 128 + signal.SIGINT

    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    assert [result.status for result in reported] == [NightStatus.DONE, NightStatus.DONE]
    table = (tmp_path / "out" / "KMPX" / "nights.csv").read_text().splitlines()
    assert len(table) == 3
    (log,) = (tmp_path / "out").glob("backfill-*.log")
    assert log.read_text().splitlines()[1:] == [
        "2 done (0 flagged), 0 already done, 0 failed",
        "stopped early: 55 nights not run",
    ]

    monkeypatch.setattr("warbler_fallout.radar.cli._report_result", lambda *_: None)
    assert main(args) == 0
    assert sorted(stub.fetched.values()) == [1] * 57


class _ExitedError(Exception):
    pass


def test_second_stop_signal_removes_containers_and_exits_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSteps()
    release = threading.Event()

    def fetch(night: Night, data_dir: Path) -> tuple[Path, ...]:
        if night.local_date == date(2024, 4, 16):
            release.wait(timeout=5)
        return stub.fetch(night, data_dir)

    def report_then_stop_twice(result: NightResult, position: int, total: int) -> None:
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGTERM)

    def exit_now(status: int) -> None:
        raise _ExitedError(status)

    stops: list[str] = []
    steps = NightSteps(fetch, stub.profile, stub.summarize)
    monkeypatch.setattr("warbler_fallout.radar.cli.NIGHT_STEPS", steps)
    monkeypatch.setattr("warbler_fallout.radar.cli.ensure_image", lambda: None)
    monkeypatch.setattr("warbler_fallout.radar.cli.stop_containers", lambda: stops.append("stop"))
    monkeypatch.setattr("warbler_fallout.radar.cli._report_result", report_then_stop_twice)
    monkeypatch.setattr("warbler_fallout.radar.cli._exit_now", exit_now)
    out = tmp_path / "out"
    try:
        with pytest.raises(_ExitedError) as exited:
            main(_backfill_args(tmp_path, workers=2))

        assert exited.value.args == (128 + signal.SIGTERM,)
        assert stops == ["stop"]
        assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
        assert not (out / "KMPX" / "done" / "2024-04-16.csv").exists()
        assert not (out / "KMPX" / "nights.csv").exists()
        (log,) = out.glob("backfill-*.log")
        assert log.read_text().splitlines()[1:] == [
            "1 done (0 flagged), 0 already done, 0 failed",
            "stopped early: 56 nights not run",
        ]
    finally:
        release.set()


def test_backfill_command_rejects_zero_workers(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["radar", "backfill", "--years", "2024", "--workers", "0"])

    assert exit_info.value.code == 2
