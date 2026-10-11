#!/usr/bin/env python3
"""Exercise a disposable KVM installation and persistence lifecycle in CI.

This command deliberately has no emulation fallback: it is useful only when the
Linux Docker host can expose the real KVM API to the disposable test container.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
from pathlib import Path
import secrets
import shutil
import shlex
import ssl
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request

try:
    from ci_support import CiCommandError, isolated_project
except ModuleNotFoundError:  # Supports importing this script as tools.ci_vm_smoke.
    from tools.ci_support import CiCommandError, isolated_project


KVM_API_VERSION = 12
INSTALL_TIMEOUT = 45 * 60
RESTART_TIMEOUT = 20 * 60
COMMAND_TIMEOUT = 3 * 60
CI_SETTINGS = {"CPU_CORES": "2", "RAM_SIZE": "4G", "DISK_SIZE": "32G", "WEB_USERNAME": "omarchy"}


class SmokeError(RuntimeError):
    """The disposable VM did not prove a required lifecycle property."""


def _write_report(directory: Path, name: str, value: dict[str, Any]) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / name
    temporary = path.with_name("." + path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_failure(error: BaseException) -> str:
    """Keep reports useful without copying command output or fixture secrets."""
    text = str(error).replace("\r", " ").replace("\n", " ").strip()
    return (text or error.__class__.__name__)[:500]


def _failure_diagnostics(project: Any) -> dict[str, Any]:
    """Retain bounded resource/state evidence, never complete logs or secrets."""
    result: dict[str, Any] = {
        "controller_free_bytes": shutil.disk_usage(project.directory).free,
    }
    try:
        snapshot = project.compose(
            "exec", "-T", "omarchy", "python3", "-c",
            "import json, pathlib, shutil, socket; "
            "root=pathlib.Path('/storage'); disk=root/'data.qcow2'; "
            "state=json.loads((root/'omarchy/state.json').read_text()); "
            "probe=socket.socket(); probe.settimeout(2); "
            "print(json.dumps({'storage_free_bytes':shutil.disk_usage(root).free, "
            "'disk_bytes':disk.stat().st_size if disk.exists() else 0, "
            "'checkpoint':state.get('phase'), 'checkpoint_error':state.get('error'), "
            "'ssh_port_connectable':probe.connect_ex(('127.0.0.1',22))==0})); probe.close()",
            check=False, timeout=30,
        )
        if snapshot.returncode == 0:
            result["runtime"] = json.loads(snapshot.stdout)
        else:
            result["runtime_snapshot_unavailable"] = True
        logs = project.compose("logs", "--no-color", "--tail", "300", "omarchy",
                               check=False, timeout=30)
        # Only fixed classifications leave the process, not arbitrary log lines.
        text = (logs.stdout + logs.stderr).lower()
        result["log_signals"] = {
            "out_of_space": "no space left" in text or "not enough free" in text,
            "out_of_memory": "out of memory" in text or "cannot allocate memory" in text,
            "ssh_deadline": "did not reach management ssh" in text,
            "network_unreachable": "network is unreachable" in text,
            "dns_failure": "could not resolve" in text or "temporary failure in name resolution" in text,
            "kvm_error": "failed to initialize kvm" in text or "kvm acceleration not available" in text,
        }
    except (CiCommandError, OSError, ValueError):
        result["runtime_snapshot_unavailable"] = True
    return result


def _run(command: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=False, text=True, capture_output=True, timeout=timeout)
    except FileNotFoundError as error:
        raise SmokeError(f"Required executable is unavailable: {command[0]}.") from error
    except subprocess.TimeoutExpired as error:
        raise SmokeError(f"Timed out while running required Docker/KVM preflight: {command[0]}.") from error


def _require_kvm(image: str) -> int:
    # The Docker daemon, not this CLI's operating system, owns the VM devices.
    # This also permits the same smoke on a Windows Docker Desktop client.
    daemon = _run(["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"], timeout=30)
    if daemon.returncode or daemon.stdout.strip().lower() not in {"linux/x86_64", "linux/amd64"}:
        raise SmokeError("VM integration requires a Linux x86-64 Docker Engine that can expose /dev/kvm.")
    container = _run([
        "docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
        "--tmpfs", "/storage:rw,mode=700", "--tmpfs", "/tmp:rw,mode=700",
        "--device", "/dev/kvm:/dev/kvm", "--entrypoint", "python3", image, "-c",
        "import fcntl, os, sys; fd = os.open('/dev/kvm', os.O_RDWR); "
        "version = fcntl.ioctl(fd, 0xAE00, 0); os.close(fd); "
        "print(version); sys.exit(0 if version == 12 else 1)",
    ], timeout=60)
    if container.returncode or container.stdout.strip() != str(KVM_API_VERSION):
        raise SmokeError("Docker cannot expose KVM_GET_API_VERSION=12 to the disposable image; no TCG fallback is permitted.")
    return KVM_API_VERSION


def _value(environment: dict[str, str], key: str) -> str:
    value = environment.get(key)
    if not isinstance(value, str) or not value:
        raise SmokeError(f"Disposable fixture did not provide required {key} setting.")
    return value


def _guest(project: Any, command: str, *, timeout: int = COMMAND_TIMEOUT) -> str:
    try:
        result = project.compose(
            "exec", "-T", "omarchy", "bash", "-lc",
            "source /run/omarchy/settings.sh; source /opt/omarchy/src/ssh.sh; ssh_guest \"$1\"",
            "ci-vm-smoke", command, timeout=timeout, check=False,
        )
    except CiCommandError as error:
        raise SmokeError("Management SSH command did not complete inside the owned disposable container.") from error
    if result.returncode:
        raise SmokeError("Management SSH command failed inside the owned disposable container.")
    return result.stdout


def _guest_admin(project: Any, command: str) -> str:
    # This is the disposable fixture's generated secret, not a user's deployment.
    # Keep it on stdin; ready-boot runtime code itself never needs this password.
    remote = "sudo -k -S -p '' -- bash -c " + shlex.quote("set -euo pipefail; " + command)
    try:
        result = project.compose(
            "exec", "-T", "omarchy", "bash", "-c",
            "set -euo pipefail; source /run/omarchy/settings.sh; "
            "source /opt/omarchy/src/ssh.sh; "
            '{ cat "${PASSWORD_FILE:?}"; printf "\\n"; } | ssh_guest "$1"',
            "ci-vm-admin", remote, timeout=COMMAND_TIMEOUT, check=False,
        )
    except CiCommandError as error:
        raise SmokeError("Privileged guest inspection did not complete.") from error
    if result.returncode:
        raise SmokeError("Privileged inspection failed inside the disposable guest.")
    return result.stdout


def _guest_facts(project: Any) -> dict[str, str]:
    output = _guest(project, "set -euo pipefail; "
                    "printf 'machine_id='; cat /etc/machine-id; "
                    "printf 'boot_id='; cat /proc/sys/kernel/random/boot_id; "
                    "printf 'packages_sha256='; pacman -Q linux-omarchy linux-omarchy-headers v4l-utils selkies v4l2loopback-omarchy-dkms | sha256sum | cut -d' ' -f1")
    facts: dict[str, str] = {}
    for line in output.splitlines():
        key, separator, value = line.partition("=")
        if separator and key in {"machine_id", "boot_id", "receipt_sha256", "packages_sha256"} and value:
            facts[key] = value
    facts["receipt_sha256"] = _guest_admin(
        project, "sha256sum /var/lib/omarchy-docker/packages-receipt.json | cut -d' ' -f1").strip()
    required = {"machine_id", "boot_id", "receipt_sha256", "packages_sha256"}
    if set(facts) != required:
        raise SmokeError("Management SSH did not return complete guest identity and package receipt facts.")
    if (len(facts["machine_id"]) != 32
            or any(character not in "0123456789abcdef" for character in facts["machine_id"])
            or len(facts["boot_id"]) != 36
            or facts["boot_id"].count("-") != 4
            or any(len(facts[key]) != 64
                   or any(character not in "0123456789abcdef" for character in facts[key])
                   for key in ("receipt_sha256", "packages_sha256"))):
        raise SmokeError("Guest identity or package facts did not use their required digest formats.")
    return facts


def _write_marker(project: Any, marker: str) -> str:
    output = _guest(project, "set -eu; "
                    "test \"$(findmnt -n -o FSTYPE -T \"$HOME\")\" = btrfs; "
                    "path=\"$HOME/.omarchy-ci-persistence-marker\"; "
                    f"printf '%s\\n' '{marker}' > \"$path\"; "
                    "sync -f \"$path\"; sha256sum \"$path\" | cut -d' ' -f1")
    digest = output.strip()
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise SmokeError("Guest marker write did not produce a SHA-256 digest on the Btrfs home filesystem.")
    return digest


def _assert_marker(project: Any, marker: str, expected_digest: str) -> None:
    output = _guest(project, "set -eu; "
                    "test \"$(findmnt -n -o FSTYPE -T \"$HOME\")\" = btrfs; "
                    "path=\"$HOME/.omarchy-ci-persistence-marker\"; "
                    f"test \"$(cat \"$path\")\" = '{marker}'; "
                    "sha256sum \"$path\" | cut -d' ' -f1")
    if output.strip() != expected_digest:
        raise SmokeError("Guest Btrfs home marker changed after lifecycle restart.")


def _request(url: str, context: ssl.SSLContext, authorization: str | None) -> int:
    headers = {} if authorization is None else {"Authorization": authorization}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, context=context, timeout=30) as response:
            if not response.read(1):
                raise SmokeError("Authenticated HTTPS endpoint returned an empty response.")
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (OSError, ssl.SSLError, http.client.HTTPException) as error:
        raise SmokeError("TLS client could not validate or reach the disposable HTTPS endpoint.") from error


def _verify_https(project: Any) -> dict[str, int]:
    certificate = project.directory / "omarchy-root.crt"
    project.setup("ca-export", "--output", str(certificate), timeout=COMMAND_TIMEOUT)
    if not certificate.is_file():
        raise SmokeError("Fixture did not export the public CA certificate.")
    host = _value(project.env, "TLS_HOST")
    port = _value(project.env, "HTTPS_PORT")
    user = _value(project.env, "WEB_USERNAME")
    try:
        port_number = int(port)
    except ValueError as error:
        raise SmokeError("Fixture supplied an invalid HTTPS port.") from error
    if not 1 <= port_number <= 65535:
        raise SmokeError("Fixture supplied an invalid HTTPS port.")
    password_path = project.directory / "secrets" / "web_password"
    try:
        password = password_path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SmokeError("Fixture web credential is unavailable.") from error
    if not password:
        raise SmokeError("Fixture web credential is empty.")
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    context = ssl.create_default_context(cafile=str(certificate))
    base = f"https://{host}:{port_number}"
    unauthenticated = _request(base + "/", context, None)
    if unauthenticated != 401:
        raise SmokeError(f"Unauthenticated HTTPS endpoint returned {unauthenticated}, expected 401.")
    authenticated = _request(base + "/", context, "Basic " + token)
    if authenticated != 200:
        raise SmokeError(f"Authenticated HTTPS endpoint returned {authenticated}, expected 200.")
    desktop = _request(base + "/desktop/", context, "Basic " + token)
    if desktop != 200:
        raise SmokeError(f"Authenticated desktop endpoint returned {desktop}, expected 200.")
    return {"unauthenticated_status": unauthenticated, "authenticated_status": authenticated, "desktop_status": desktop}


def _wait_for_new_boot(project: Any, previous: str) -> None:
    deadline = time.monotonic() + RESTART_TIMEOUT
    while time.monotonic() < deadline:
        remaining = max(1, int(deadline - time.monotonic()))
        try:
            boot = _guest(project, "cat /proc/sys/kernel/random/boot_id",
                          timeout=min(30, remaining)).strip()
            if boot and boot != previous:
                project.setup("wait", "--timeout", str(remaining),
                              timeout=remaining + COMMAND_TIMEOUT)
                return
        except (SmokeError, CiCommandError):
            pass
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise SmokeError("The disposable guest did not reach a new boot within its restart deadline.")


def _assert_persistence(before: dict[str, str], after: dict[str, str], label: str) -> None:
    if after["machine_id"] != before["machine_id"]:
        raise SmokeError(f"Guest machine identity changed after {label}; a reinstall may have occurred.")
    if after["boot_id"] == before["boot_id"]:
        raise SmokeError(f"Guest boot ID did not change after {label}.")
    for key in ("receipt_sha256", "packages_sha256"):
        if after[key] != before[key]:
            raise SmokeError(f"Guest {key} changed after {label}; package persistence was not proven.")


def smoke(image: str, report_dir: Path) -> None:
    phase = "kvm-preflight"
    report: dict[str, Any] = {"schema": 1, "result": "failed", "phase": phase}
    failure_recorded = False
    try:
        report["kvm_api_version"] = _require_kvm(image)

        phase = "fresh-install"
        with isolated_project(image, profile="kvm", settings=CI_SETTINGS) as project:
            try:
                project.setup("doctor", timeout=COMMAND_TIMEOUT)
                project.setup("up", "--timeout", str(INSTALL_TIMEOUT), timeout=INSTALL_TIMEOUT + COMMAND_TIMEOUT)
                first = _guest_facts(project)
                marker = secrets.token_hex(32)
                marker_digest = _write_marker(project, marker)
                https = _verify_https(project)

                phase = "graceful-container-restart"
                project.compose("restart", "--timeout", "120", timeout=COMMAND_TIMEOUT)
                _wait_for_new_boot(project, first["boot_id"])
                second = _guest_facts(project)
                _assert_persistence(first, second, "the graceful container restart")
                _assert_marker(project, marker, marker_digest)
                https_after_restart = _verify_https(project)

                phase = "container-recreation"
                first_container = project.container_id()
                project.compose("up", "--detach", "--no-build", "--force-recreate", timeout=COMMAND_TIMEOUT)
                _wait_for_new_boot(project, second["boot_id"])
                second_container = project.container_id()
                if second_container == first_container:
                    raise SmokeError("Docker Compose did not recreate the owned container.")
                third = _guest_facts(project)
                _assert_persistence(second, third, "the container recreation")
                _assert_marker(project, marker, marker_digest)
                https_after_recreate = _verify_https(project)

                report = {
                    "schema": 1,
                    "result": "passed",
                    "kvm_api_version": KVM_API_VERSION,
                    "https": {"fresh": https, "after_container_restart": https_after_restart,
                              "after_container_recreation": https_after_recreate},
                    "guest": {
                        "machine_id_sha256": _digest(first["machine_id"]),
                        "boot_id_sha256": [_digest(first["boot_id"]), _digest(second["boot_id"]), _digest(third["boot_id"])],
                        "marker_sha256": marker_digest,
                        "receipt_sha256": first["receipt_sha256"],
                        "packages_sha256": first["packages_sha256"],
                        "container_recreated": True,
                    },
                }
            except Exception as error:
                report.update(result="failed", phase=phase, error=_safe_failure(error))
                report["diagnostics"] = _failure_diagnostics(project)
                _write_report(report_dir, "vm-integration.json", report)
                failure_recorded = True
                raise
    except Exception as error:
        if not failure_recorded:
            report.update(result="failed", phase=phase, error=_safe_failure(error))
            _write_report(report_dir, "vm-integration.json", report)
        if isinstance(error, SmokeError):
            raise
        raise SmokeError(f"Disposable VM fixture failed during {phase}; consult the safe CI report.") from error
    _write_report(report_dir, "vm-integration.json", report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Locally built linux/amd64 image to exercise.")
    parser.add_argument("--report-dir", type=Path, required=True, help="Directory for safe JSON reports.")
    arguments = parser.parse_args(argv)
    try:
        smoke(arguments.image, arguments.report_dir)
    except SmokeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
