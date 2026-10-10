#!/usr/bin/env python3
"""Pinned installer acquisition. Runtime acquisition inherits the instance claim."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

from state import (StateError, atomic_json, disk_present, promote_installer,
                   read_state, restart_action, status, storage_claim, verify_installer)

REPAIR = ("Stop the service, then run: docker compose run --rm --no-deps "
          "--entrypoint python3 omarchy /opt/omarchy/src/installer.py repair")
ARTIFACTS = ("omarchy.iso", "omarchy.iso.part", "omarchy.iso.part.json")
TRANSIENT_CURL = {5, 6, 7, 18, 28, 52, 55, 56, 92}
TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}


def regular(path):
    """Missing is allowed; symlinks (including dangling ones) and devices are not."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise StateError("Installer artifacts must be regular files, not symlinks or devices.")
    return True


def directory(path):
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise StateError("Installer directories must not be symlinks or special files.")


def checkpoint(storage, iso=None):
    directory(storage / "omarchy")
    state = read_state(storage)
    if state is None or state["phase"] != "download" or disk_present(storage):
        raise StateError("Installer acquisition/repair requires a disk-free download checkpoint.")
    restart_action(storage, state)
    if iso is not None:
        if (state["iso_version"] != iso["version"]
                or state["iso_sha256"] != iso["sha256"]):
            raise StateError("Installer pin differs from the download checkpoint; restore the matching image. "
                             "Repair does not change installation identity or pins.")
    return state


def manifest_iso(manifest):
    try:
        iso = manifest["iso"]
        url = urlsplit(iso["url"])
        if (not isinstance(iso["version"], str) or not iso["version"]
                or not re.fullmatch(r"[0-9a-f]{64}", iso["sha256"])
                or url.scheme != "https" or not url.hostname
                or url.username is not None or url.password is not None or url.fragment):
            raise ValueError
        return {key: iso[key] for key in ("version", "url", "sha256")}
    except (KeyError, TypeError, ValueError):
        raise StateError("Installer manifest requires an HTTPS URL and pinned SHA-256/version.") from None


def promote(partial, final, metadata, digest):
    promote_installer(partial, final, digest)
    metadata.unlink()


def download(partial, url, *, ca_file=None, attempts=5, stall_seconds=60,
             overall_seconds=14400, retry_delay=2):
    """curl validates resumed response ranges; SHA-256 remains the promotion authority.

    Parameters allow small, explicitly trusted HTTPS fixtures, not environment-based
    production URL, TLS, or deadline overrides. No retry-all-errors or TLS bypass.
    """
    if attempts < 1 or stall_seconds < 1 or overall_seconds <= 0 or retry_delay < 0:
        raise ValueError("Invalid acquisition limits.")
    deadline = time.monotonic() + overall_seconds
    reset_range = False
    for attempt in range(attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StateError("Installer download exceeded its overall deadline; partial preserved.")
        offset = partial.stat().st_size if regular(partial) else 0
        command = ["curl", "--disable", "--silent", "--show-error", "--fail", "--location",
                   "--proto", "=https", "--proto-redir", "=https", "--tlsv1.2",
                   "--connect-timeout", str(min(30, remaining)),
                   "--max-time", str(remaining), "--speed-limit", "1",
                   "--speed-time", str(stall_seconds), "--max-redirs", "5",
                   "--output", str(partial), "--write-out", "%{http_code}"]
        if offset:
            command.extend(["--continue-at", str(offset)])
        if ca_file is not None:
            command.extend(["--cacert", str(ca_file)])
        command.append(url)
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=remaining)
        except subprocess.TimeoutExpired:
            raise StateError("Installer download exceeded its overall deadline; partial preserved.") from None
        except OSError:
            raise StateError("Cannot run curl for installer acquisition; partial preserved.") from None
        http = result.stdout.strip()
        if result.returncode == 0 and http in {"200", "206"}:
            return
        # A range refusal/ignored Range cannot authorize append. curl rejects it;
        # truncate explicitly and retry once from zero, still under the same budget.
        if offset and not reset_range and (result.returncode == 33 or http == "416"):
            partial.write_bytes(b"")
            reset_range = True
        elif not (result.returncode in TRANSIENT_CURL
                  or (result.returncode == 22 and http.isdigit()
                      and int(http) in TRANSIENT_HTTP)):
            raise StateError(f"Installer HTTPS transfer failed (curl {result.returncode}, HTTP {http or 'none'}); "
                             "partial preserved. Check network, server, and certificate trust.")
        if attempt + 1 < attempts:
            delay = min(retry_delay * (2 ** attempt), max(0, deadline - time.monotonic()))
            time.sleep(delay)
    raise StateError("Installer transfer exhausted bounded retries; partial preserved. Restart to resume.")


def acquire(storage, manifest, *, cache=Path("/installer-cache"), ca_file=None,
            attempts=5, stall_seconds=60, overall_seconds=14400, retry_delay=2,
            report=None):
    """Acquire under the caller's storage claim; never authorize a disk or advance phase."""
    storage = Path(storage)
    iso = manifest_iso(manifest)
    checkpoint(storage, iso)
    install = storage / "omarchy/install"
    directory(install)
    install.mkdir(mode=0o700, exist_ok=True)
    final, partial, metadata = (install / name for name in ARTIFACTS)
    for path in (final, partial, metadata):
        regular(path)
    if final.exists():
        if report is not None:
            report("download", "Verifying pinned installer media.", "iso-verification")
        try:
            verify_installer(final, iso["sha256"])
        except StateError:
            raise StateError("Existing final installer has the wrong SHA-256; it was not changed. " + REPAIR) from None
        return final
    binding = {"schema_version": 1, "url": iso["url"], "sha256": iso["sha256"],
               "iso_version": iso["version"]}
    if metadata.exists():
        try:
            bound = json.loads(metadata.read_text())
        except (ValueError, UnicodeError):
            raise StateError("Partial installer metadata is invalid. " + REPAIR) from None
        if bound != binding:
            raise StateError("Partial installer belongs to another manifest URL or pin. " + REPAIR)
    elif partial.exists():
        raise StateError("Partial installer has no manifest binding. " + REPAIR)
    else:
        atomic_json(metadata, binding)
    if partial.exists():
        if report is not None:
            report("download", "Verifying pinned installer media.", "iso-verification")
        try:
            promote(partial, final, metadata, iso["sha256"])
            return final
        except StateError:
            pass  # Incomplete bytes may be resumed; only a full digest can promote.
    cache = Path(cache)
    directory(cache)
    cached = cache / (iso["sha256"] + ".iso")
    if regular(cached):
        if report is not None:
            report("download", "Copying cached installer media.", "iso-download")
        # Never link/move the shared cache into writable instance storage. NOFOLLOW
        # and fstat also reject a changed cache entry at the open boundary.
        fd = os.open(cached, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise StateError("Cached installer must be a regular nonsymlink file.")
            with partial.open("wb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
        if report is not None:
            report("download", "Verifying pinned installer media.", "iso-verification")
        try:
            promote(partial, final, metadata, iso["sha256"])
        except StateError:
            raise StateError("Cached installer has the wrong SHA-256; cache was not changed. "
                             "Remove or replace that cache entry before retrying. " + REPAIR) from None
        return final
    if report is not None:
        report("download", "Downloading pinned installer media.", "iso-download")
    download(partial, iso["url"], ca_file=ca_file, attempts=attempts,
             stall_seconds=stall_seconds, overall_seconds=overall_seconds, retry_delay=retry_delay)
    if report is not None:
        report("download", "Verifying pinned installer media.", "iso-verification")
    try:
        promote(partial, final, metadata, iso["sha256"])
    except StateError:
        raise StateError("Downloaded installer has the wrong SHA-256; no installer was promoted. " + REPAIR) from None
    return final


def repair(storage):
    """Explicitly remove only known installer artifacts, under an exclusive claim."""
    storage = Path(storage)
    directory(storage / "omarchy")
    with storage_claim(storage):
        checkpoint(storage)
        install = storage / "omarchy/install"
        directory(install)
        paths = [install / name for name in ARTIFACTS]
        for path in paths:
            regular(path)
        for path in paths:
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("acquire", "repair"))
    args = parser.parse_args()
    storage = Path("/storage")
    if args.action == "repair":
        repair(storage)
        print("Installer artifacts removed; checkpoint, identity, disks and instance lock preserved.")
        return
    # Acquisition is a runtime child, never an unlocked alternate VM entrypoint.
    try:
        fd = int(os.environ["OMARCHY_LOCK_FD"])
        held = os.fstat(fd)
        expected = (storage / "omarchy/instance.lock").lstat()
        if (not stat.S_ISREG(held.st_mode)
                or (held.st_dev, held.st_ino) != (expected.st_dev, expected.st_ino)):
            raise ValueError
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (KeyError, ValueError, OSError):
        raise StateError("Acquisition requires the runtime's inherited storage claim.") from None
    manifest = json.loads(Path("/opt/omarchy/versions.json").read_text())
    acquire(storage, manifest, report=status)


if __name__ == "__main__":
    try:
        main()
    except (StateError, OSError, ValueError) as error:
        print(f"omarchy: {error}", file=sys.stderr)
        sys.exit(1)
