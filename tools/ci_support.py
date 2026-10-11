#!/usr/bin/env python3
"""Disposable Compose projects for image-backed CI checks."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from typing import Iterator


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from settings import DEFAULTS, secret_line
COMPOSE_FILES = (
    "compose.yml",
    "compose.build.yml",
    "compose.kvm.yml",
    "compose.gpu.yml",
    "compose.wsl-gpu.yml",
    "compose.iso-cache.yml",
)
DEFAULT_SETTINGS = {
    "CPU_CORES": "2",
    "RAM_SIZE": "4G",
    "DISK_SIZE": "32G",
}



class CiCommandError(RuntimeError):
    """A failed fixture command with output scrubbed of generated secrets."""


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _docker(arguments: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["docker", *arguments], env=environment, text=True,
                              encoding="utf-8", errors="replace", capture_output=True,
                              timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CiCommandError("Docker could not inspect or clean the isolated CI project.") from error


def _storage_volume(name: str) -> str:
    return f"{name}_omarchy-storage"


@dataclass
class Project:
    directory: Path
    name: str
    env: dict[str, str]
    _secrets: set[str] = field(default_factory=set)

    def _run(self, arguments: list[str], *, timeout: int, check: bool) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(arguments, cwd=self.directory, env=self.env, text=True,
                                    encoding="utf-8", errors="replace",
                                    capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CiCommandError("CI fixture command could not be executed.") from error
        for value in self._secrets:
            result.stdout = result.stdout.replace(value, "[redacted]")
            result.stderr = result.stderr.replace(value, "[redacted]")
        if check and result.returncode:
            output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
            raise CiCommandError(output or "CI fixture command failed.")
        return result

    def setup(self, *args: str, timeout: int = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
        """Run the real host setup command against this fixture."""
        return self._run([sys.executable, "setup.py", "--project-dir", str(self.directory), *args],
                         timeout=timeout, check=check)

    def compose(self, *args: str, timeout: int = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
        """Run Docker Compose using the persisted fixture selection."""
        return self._run(["docker", "compose", *args], timeout=timeout, check=check)

    def container_id(self) -> str:
        """Return the only service container ID, including a stopped failed service."""
        identifiers = self.compose("ps", "--all", "-q", "omarchy").stdout.split()
        if len(identifiers) > 1:
            raise CiCommandError("The isolated CI project has more than one service container.")
        return identifiers[0] if identifiers else ""

    def storage_exists(self) -> bool:
        """Whether this fixture's exact volume name or project label exists."""
        filters = (
            f"label=com.docker.compose.project={self.name}",
            f"name=^{_storage_volume(self.name)}$",
        )
        found = False
        for selector in filters:
            result = _docker(["volume", "ls", "-q", "--filter", selector], self.env)
            if result.returncode:
                raise CiCommandError("Docker could not inspect the isolated CI project's storage.")
            found = found or bool(result.stdout.strip())
        return found


def _copy_deployment(destination: Path) -> None:
    for name in ("setup.py", ".env.example", *COMPOSE_FILES):
        shutil.copy2(ROOT / name, destination / name)
    (destination / "src").mkdir()
    for name in ("settings.py", "setup_host.py", "setup_session.py"):
        shutil.copy2(ROOT / "src" / name, destination / "src" / name)


def _write_fixture_files(directory: Path, image: str, settings: dict[str, str]) -> dict[str, str]:
    values = {**DEFAULT_SETTINGS, **settings}
    values["OMARCHY_IMAGE"] = image
    values["TLS_HOST"] = "127.0.0.1"
    values["HTTPS_PORT"] = str(_free_loopback_port())
    if any(not isinstance(value, str) or any(character in value for character in "\r\n\0")
           for value in values.values()):
        raise CiCommandError("CI fixture settings must be single-line strings.")
    (directory / ".env").write_text(
        "".join(f"{key}={value}\n" for key, value in sorted(values.items())), encoding="utf-8"
    )
    (directory / "ci-loopback.yml").write_text(
        'services:\n  omarchy:\n    ports: !override\n      - "127.0.0.1:${HTTPS_PORT}:8443"\n',
        encoding="utf-8",
    )
    (directory / "shared").mkdir()
    return values


def _assert_no_resources(project: Project) -> None:
    containers = _docker(
        ["ps", "-aq", "--filter", f"label=com.docker.compose.project={project.name}"], project.env)
    if containers.returncode:
        raise CiCommandError("Docker could not verify exclusive CI project ownership.")
    if containers.stdout.strip():
        raise CiCommandError("Refusing to use a CI project name with existing containers.")
    if project.storage_exists():
        raise CiCommandError("Refusing to use a CI project name with existing guest storage.")


def _cleanup(project: Project) -> None:
    # Use only the fixture's persisted Compose selection and sanitized environment.
    project.compose("down", "--volumes", "--remove-orphans", "--timeout", "120", timeout=180)
    containers = _docker(
        ["ps", "-aq", "--filter", f"label=com.docker.compose.project={project.name}"], project.env)
    if containers.returncode or containers.stdout.strip():
        raise CiCommandError("CI fixture cleanup could not confirm removal of its containers.")
    if project.storage_exists():
        raise CiCommandError("CI fixture cleanup left its guest-storage volume behind.")


@contextmanager
def isolated_project(image: str, *, profile: str = "tcg", settings: dict[str, str] | None = None) -> Iterator[Project]:
    """Create and initialize an isolated project without inheriting host deployment inputs."""
    directory = Path(tempfile.mkdtemp(prefix="omarchy-ci-"))
    name = "omarchy-ci-" + secrets.token_hex(8)
    environment = {
        key: value for key, value in os.environ.items()
        if key not in DEFAULTS and key not in {"PASSWORD_FILE", "WEB_PASSWORD_FILE", "INSTALLER_CACHE_DIR"}
        and not key.startswith(("COMPOSE_", "OMARCHY_"))
    }
    project = Project(directory=directory, name=name, env=environment)
    claimed = False
    initialized = False
    cleanup_ok = True
    try:
        _copy_deployment(directory)
        environment.update(_write_fixture_files(
            directory, image, {**dict(settings or {}), "COMPOSE_PROJECT_NAME": name}))
        _assert_no_resources(project)
        claimed = True
        project.setup("init", "--profile", profile, "--tls-host", "127.0.0.1", "--project-name", name,
                      "--compose-file", "ci-loopback.yml")
        initialized = True
        for secret in (directory / "secrets").iterdir():
            value = secret_line(secret, "Disposable CI password")
            if value:
                project._secrets.add(value)
        yield project
    finally:
        try:
            # Initialization never launches a VM; do not touch resources if the
            # ownership check failed or no valid Compose selection was produced.
            if claimed and initialized:
                _cleanup(project)
        except CiCommandError:
            cleanup_ok = False
            print(f"Cleanup failed for owned project {name}; fixture retained at {directory}.", file=sys.stderr)
            raise
        finally:
            if cleanup_ok:
                shutil.rmtree(directory)
