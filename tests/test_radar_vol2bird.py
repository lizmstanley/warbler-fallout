import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from warbler_fallout.radar import vol2bird
from warbler_fallout.radar.vol2bird import (
    ContainerRunError,
    ContainersStoppedError,
    DockerMissingError,
    ImagePullError,
    MountPathError,
    ensure_image,
    run_vol2bird,
    stop_containers,
)


@pytest.fixture(autouse=True)
def fresh_containers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vol2bird, "_CONTAINERS", vol2bird._Containers())


def _fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(f"#!/bin/sh\n{script}\n")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_ensure_image_says_docker_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(DockerMissingError, match="install Docker"):
        ensure_image()


def test_ensure_image_reports_why_the_pull_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_docker(
        tmp_path,
        monkeypatch,
        '[ "$1" = pull ] && echo "Error response from daemon: manifest unknown" >&2; exit 1',
    )

    with pytest.raises(ImagePullError, match="manifest unknown") as raised:
        ensure_image()

    assert raised.value.image.startswith("adokter/vol2bird@sha256:")


def test_ensure_image_skips_the_pull_when_the_image_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calls"
    _fake_docker(tmp_path, monkeypatch, f'echo "$1" >> {log}; [ "$1" = image ]')

    ensure_image()

    assert log.read_text().split() == ["image"]


def test_run_vol2bird_raises_when_docker_cannot_start_the_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_docker(tmp_path, monkeypatch, 'echo "docker: permission denied" >&2; exit 125')

    with pytest.raises(ContainerRunError, match=r"exit 125\): docker: permission denied"):
        run_vol2bird(tmp_path, ["KMPX20240516_040448_V06"], tmp_path)


def test_run_vol2bird_raises_when_docker_cannot_start_a_created_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_docker(
        tmp_path,
        monkeypatch,
        '[ "$1" = start ] && echo "Error response from daemon: no space left" >&2 && exit 1; '
        "exit 0",
    )

    with pytest.raises(ContainerRunError, match=r"exit 1\): Error response from daemon"):
        run_vol2bird(tmp_path, ["scan"], tmp_path)


def test_run_vol2bird_runs_docker_in_a_session_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = tmp_path / "sessions"
    _fake_docker(tmp_path, monkeypatch, f"ps -o sid= -p $$ >> {sessions}")

    run_vol2bird(tmp_path, ["scan"], tmp_path)

    create_session, start_session = (int(line) for line in sessions.read_text().split())
    assert os.getsid(0) not in {create_session, start_session}


def test_run_vol2bird_returns_only_the_profiles_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_dir = tmp_path / "profiles"
    profile_dir.mkdir()
    created = tmp_path / "created"
    # Stands in for the container: on start, profiles the first scan named after the "sh"
    # argument that create was given.
    _fake_docker(
        tmp_path,
        monkeypatch,
        f'case "$1" in create) shift; printf "%s\\n" "$@" > {created};; '
        f"start) set -- $(sed -n '/^-c$/,$p' {created} | tail -n +4); "
        f'touch "{profile_dir}/$1.h5"; echo "vol2bird failed on $2" >&2;; esac',
    )

    profiles = run_vol2bird(tmp_path, ["first", "second"], profile_dir)

    assert profiles == {"first": profile_dir / "first.h5"}


def test_run_vol2bird_removes_the_container_when_the_run_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calls"
    _fake_docker(
        tmp_path,
        monkeypatch,
        f'echo "$1 $2 $3" >> {log}; [ "$1" = start ] && exec sleep 5; exit 0',
    )
    monkeypatch.setattr("warbler_fallout.radar.vol2bird._SECONDS_PER_SCAN", 0.2)

    with pytest.raises(ContainerRunError, match="timed out"):
        run_vol2bird(tmp_path, ["scan"], tmp_path)

    create_line, start_line, remove_line = log.read_text().splitlines()
    container = create_line.split()[2].removeprefix("--name=")
    assert container.startswith("warbler-fallout-vol2bird-")
    assert start_line.split() == ["start", "--attach", container]
    assert remove_line.split() == ["rm", "--force", container]


def test_stop_containers_removes_a_running_container_and_refuses_new_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calls"
    removed = tmp_path / "removed"
    _fake_docker(
        tmp_path,
        monkeypatch,
        f'echo "$1 $2 $3" >> {log}; '
        f'case "$1" in start) while [ ! -f {removed} ]; do sleep 0.05; done;; '
        f"rm) touch {removed};; esac",
    )
    raised: list[BaseException] = []

    def run() -> None:
        try:
            run_vol2bird(tmp_path, ["scan"], tmp_path)
        except ContainersStoppedError as err:
            raised.append(err)

    worker = threading.Thread(target=run)
    worker.start()
    for _ in range(100):
        if log.exists() and "start" in log.read_text():
            break
        time.sleep(0.05)

    stop_containers()
    worker.join(timeout=5)

    assert [type(err) for err in raised] == [ContainersStoppedError]
    with pytest.raises(ContainersStoppedError):
        run_vol2bird(tmp_path, ["scan"], tmp_path)
    create_line, start_line, remove_line = log.read_text().splitlines()
    container = create_line.split()[2].removeprefix("--name=")
    assert start_line.split() == ["start", "--attach", container]
    assert remove_line.split() == ["rm", "--force", container]


@pytest.mark.parametrize("step", ["create", "start"])
def test_run_vol2bird_removes_the_container_when_interrupted(
    step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calls"
    _fake_docker(
        tmp_path,
        monkeypatch,
        f'echo "$1 $2 $3" >> {log}; '
        f'[ "$1" = {step} ] && kill -INT {os.getpid()} && exec sleep 5; exit 0',
    )

    with pytest.raises(KeyboardInterrupt):
        run_vol2bird(tmp_path, ["scan"], tmp_path)

    lines = log.read_text().splitlines()
    container = lines[0].split()[2].removeprefix("--name=")
    assert lines[-1].split() == ["rm", "--force", container]


def test_run_vol2bird_refuses_a_folder_with_a_comma(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_docker(tmp_path, monkeypatch, "exit 0")
    scan_dir = tmp_path / "a,b"
    scan_dir.mkdir()

    with pytest.raises(MountPathError, match="comma"):
        run_vol2bird(scan_dir, ["scan"], tmp_path)


@pytest.mark.docker
def test_vol2bird_profiles_a_real_scan(tmp_path: Path) -> None:
    scan = os.environ.get("WARBLER_FALLOUT_TEST_SCAN")
    if shutil.which("docker") is None or not scan:
        pytest.skip("needs Docker and WARBLER_FALLOUT_TEST_SCAN, a local NEXRAD Level II scan")
    scan_path = Path(scan)
    ensure_image()

    profiles = run_vol2bird(scan_path.parent, [scan_path.name], tmp_path)

    assert profiles == {scan_path.name: tmp_path / f"{scan_path.name}.h5"}
    assert profiles[scan_path.name].stat().st_size > 0
