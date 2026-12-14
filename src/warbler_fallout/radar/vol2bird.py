"""Run vol2bird (https://github.com/adokter/vol2bird) in Docker on local volume scans."""

import logging
import os
import shutil
import subprocess
import threading
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

# adokter/vol2bird:latest as of 2026-12-13, vol2bird 0.5.0.9169. No newer image is published.
IMAGE = "adokter/vol2bird@sha256:fdead127f0271358c18ca73d99a41faa5d61ae6dfe988629831b705f49e47e95"
_PULL_TIMEOUT_SECONDS = 1800
_SECONDS_PER_SCAN = 120
# Bounds a docker command that only talks to the daemon, so a hung daemon cannot hang a stop.
_DAEMON_TIMEOUT_SECONDS = 60
# Scan names arrive as arguments, never as shell text. A scan vol2bird fails on leaves no
# profile; only its stderr is passed on, as the reason. The script exits 0, so any other
# exit status comes from docker.
_BATCH_SCRIPT = (
    'for scan do errors=$(vol2bird "/scans/$scan" "/profiles/$scan.h5" 2>&1 >/dev/null)'
    ' || echo "failed on $scan: $errors" >&2; done'
)


class DockerError(Exception):
    """Docker could not run vol2bird."""


class DockerMissingError(DockerError):
    def __init__(self) -> None:
        super().__init__(
            "vol2bird: the docker command was not found; install Docker to build profiles"
        )


class ImagePullError(DockerError):
    def __init__(self, image: str, detail: str) -> None:
        super().__init__(f"vol2bird: could not pull {image}: {detail}")
        self.image = image
        self.detail = detail


class ContainerRunError(DockerError):
    def __init__(self, scan_dir: Path, returncode: int, detail: str) -> None:
        super().__init__(
            f"vol2bird: docker could not run on {scan_dir} (exit {returncode}): {detail}"
        )
        self.scan_dir = scan_dir
        self.returncode = returncode
        self.detail = detail


class ContainersStoppedError(DockerError):
    def __init__(self, scan_dir: Path) -> None:
        super().__init__(f"vol2bird: stopped before {scan_dir} was profiled")
        self.scan_dir = scan_dir


class MountPathError(DockerError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"vol2bird: cannot mount {path}: a comma in the path breaks --mount")
        self.path = path


def ensure_image() -> None:
    """Pull the pinned vol2bird image unless Docker already has it.

    @throws DockerMissingError: no docker command on the PATH.
    @throws ImagePullError: the image is absent and could not be pulled.
    """
    docker = _docker()
    present = subprocess.run(  # noqa: S603
        [docker, "image", "inspect", IMAGE], capture_output=True, check=False
    )
    if present.returncode == 0:
        return
    logger.info("vol2bird: pulling %s", IMAGE)
    try:
        pulled = subprocess.run(  # noqa: S603
            [docker, "pull", IMAGE],
            capture_output=True,
            text=True,
            check=False,
            timeout=_PULL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as err:
        raise ImagePullError(IMAGE, f"timed out after {_PULL_TIMEOUT_SECONDS} s") from err
    if pulled.returncode != 0:
        raise ImagePullError(IMAGE, _last_line(pulled.stderr))


def run_vol2bird(
    scan_dir: Path, scan_names: Sequence[str], profile_dir: Path
) -> Mapping[str, Path]:
    """Profile each scan in ``scan_dir`` in one container run.

    @returns: scan name -> its ODIM HDF5 profile in ``profile_dir``, for scans vol2bird profiled.
    @throws DockerError: docker could not start the container.
    @throws ContainersStoppedError: ``stop_containers`` ran before the container finished.
    """
    docker = _docker()
    container = f"warbler-fallout-vol2bird-{uuid.uuid4().hex}"
    command = [
        docker,
        "create",
        "--rm",
        f"--name={container}",
        "--network=none",
        f"--user={os.getuid()}:{os.getgid()}",
        _bind(scan_dir, "/scans", read_only=True),
        _bind(profile_dir, "/profiles", read_only=False),
        IMAGE,
        "sh",
        "-c",
        _BATCH_SCRIPT,
        "sh",
        *scan_names,
    ]
    try:
        _CONTAINERS.create(command, container, scan_dir)
        result = _run_docker(
            [docker, "start", "--attach", container],
            timeout=_SECONDS_PER_SCAN * len(scan_names),
        )
    except subprocess.TimeoutExpired as err:
        # The timeout stops only the docker client; the container lives on until removed.
        _remove(docker, container)
        raise ContainerRunError(scan_dir, -1, "timed out") from err
    except ContainersStoppedError:
        raise
    except BaseException:
        _remove(docker, container)
        raise
    finally:
        _CONTAINERS.release(container)
    if _CONTAINERS.is_stopped:
        raise ContainersStoppedError(scan_dir)
    if result.returncode != 0:
        raise ContainerRunError(scan_dir, result.returncode, _last_line(result.stderr))
    for line in result.stderr.splitlines():
        logger.warning("vol2bird: %s", line)
    profiles = {name: profile_dir / f"{name}.h5" for name in scan_names}
    return {name: path for name, path in profiles.items() if path.is_file()}


def stop_containers() -> None:
    """Remove every vol2bird container this process runs, and refuse to create more."""
    for container in _CONTAINERS.stop():
        _remove(_docker(), container)


class _Containers:
    """The containers this process runs.

    A container is created under the lock and only then started, so ``stop`` sees every
    container that can ever run, and none is created after it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._names: set[str] = set()
        self._is_stopped = False

    @property
    def is_stopped(self) -> bool:
        return self._is_stopped

    def create(self, command: Sequence[str], name: str, scan_dir: Path) -> None:
        """@throws ContainersStoppedError: ``stop`` already ran.
        @throws ContainerRunError: docker could not create the container.
        """
        with self._lock:
            if self._is_stopped:
                raise ContainersStoppedError(scan_dir)
            created = _run_docker(command, timeout=_DAEMON_TIMEOUT_SECONDS)
            if created.returncode != 0:
                raise ContainerRunError(scan_dir, created.returncode, _last_line(created.stderr))
            self._names.add(name)

    def release(self, name: str) -> None:
        with self._lock:
            self._names.discard(name)

    def stop(self) -> tuple[str, ...]:
        """Refuse new containers and return the names of those created so far."""
        with self._lock:
            self._is_stopped = True
            return tuple(sorted(self._names))


_CONTAINERS = _Containers()


def _run_docker(
    command: Sequence[str], timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    # A session of its own keeps a terminal Ctrl-C from reaching docker; the backfill decides
    # what a stop means.
    return subprocess.run(  # noqa: S603
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        start_new_session=True,
    )


def _remove(docker: str, container: str) -> None:
    # A container already gone fails the command, which is the goal.
    try:
        _run_docker([docker, "rm", "--force", container], timeout=_DAEMON_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        logger.error("vol2bird: docker did not remove container %s; remove it by hand", container)


def _docker() -> str:
    docker = shutil.which("docker")
    if docker is None:
        raise DockerMissingError()
    return docker


def _bind(path: Path, target: str, *, read_only: bool) -> str:
    source = path.resolve()
    if "," in str(source):
        raise MountPathError(source)
    readonly = ",readonly" if read_only else ""
    return f"--mount=type=bind,source={source},target={target}{readonly}"


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no output"
