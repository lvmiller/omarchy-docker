#!/usr/bin/env python3
"""Destructive-boundary decisions and crash-safe installation checkpoints."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from settings import STATUS_STAGES


PHASES = ("download", "install", "configure", "ready")
FIELDS = {"schema_version", "phase", "iso_version", "iso_sha256", "username", "error"}
ERRORS = {
    "download": "Pinned ISO download or checksum verification failed; restart explicitly to retry.",
    "install": "Installation did not reach management SSH; disk preserved. Use the recovery console.",
    "configure": "Guest provisioning or post-reboot checks failed; disk preserved. Inspect guest logs and restart to resume.",
    "runtime": "The VM runtime exited unexpectedly; disk preserved. Restart after inspecting container logs.",
    "gateway": "The HTTPS gateway exited; stop the container and inspect its logs.",
    "health": "Guest SSH, stock graphical session, or authenticated remoting is unavailable. Recovery console remains available.",
    "media": "Installation media could not be detached and verified; provisioning stopped before reboot.",
}

# qemus 7.50 disk.sh: implicit device/image sources and addMedia fallbacks.
# Keep this independent of file type: a dangling link can become live later.
RUNTIME_ROOT = Path("/")
RUNTIME_ALIASES = (
    "disk", "data.img", "data.raw", "data.qcow2",
    "disk.img", "disk.raw", "disk.qcow2",
    "start.iso", "mount.iso", "drivers.iso", "setup.img", "setup.dmg",
    *(f"data{number}{suffix}" for number in range(2, 7) for suffix in (".img", ".raw", ".qcow2")),
    *(f"disk{number}{suffix}" for number in range(1, 7) for suffix in (".img", ".raw", ".qcow2")),
    *(f"disk{number}" for number in range(1, 7)),
    *(f"dev/disk{number}" for number in range(1, 7)),
    *(f"storage{number}" for number in range(2, 7)),
)


def reject_runtime_aliases():
    for name in RUNTIME_ALIASES:
        try:
            (RUNTIME_ROOT / name).lstat()
        except FileNotFoundError:
            continue
        raise StateError("Unmanaged runtime disk/media mount is not supported.")


class StateError(RuntimeError):
    pass


def atomic_write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode("utf-8") if isinstance(data, str) else data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


@contextlib.contextmanager
def storage_claim(storage):
    restart_action(storage, read_state(storage))
    directory = Path(storage) / "omarchy"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory / "instance.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StateError("Storage is already claimed by another container.") from None
        yield fd
    finally:
        os.close(fd)


def read_state(storage):
    path = Path(storage) / "omarchy/state.json"
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text())
        if (set(state) != FIELDS or state["schema_version"] != 1
                or state["phase"] not in PHASES
                or not all(isinstance(state[k], str) for k in FIELDS - {"schema_version"})
                or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", state["username"])
                or not re.fullmatch(r"[0-9a-f]{64}", state["iso_sha256"])):
            raise ValueError
        return state
    except (ValueError, TypeError, KeyError):
        raise StateError("Invalid installation metadata; refusing disk creation or adoption.") from None


def disk_present(storage):
    path = Path(storage) / "data.qcow2"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise StateError("Primary disk must be a regular managed file, not a symlink or device.")
    return path.exists()


def restart_action(storage, state):
    """Only a disk-free initial/download checkpoint can authorize creation."""
    storage = Path(storage)
    reject_runtime_aliases()
    exists = disk_present(storage)
    # Upstream also recognizes alternate images/media. Never let it adopt these.
    for path in storage.iterdir():
        if path.name != "data.qcow2" and (path.suffix in {".qcow2", ".img", ".raw", ".iso", ".dmg"}):
            raise StateError("Unmanaged disk or boot media found in storage; refusing automatic adoption.")
    if state is None:
        if exists or (storage / "omarchy/identity.json").exists():
            raise StateError("Preexisting disk or installation identity has no checkpoint; refusing to format.")
        return "create"
    if state["phase"] == "download":
        if exists:
            raise StateError("Download checkpoint has an unexpected disk; refusing to format.")
        return "create"
    if not exists:
        raise StateError("Initialized installation is missing its primary disk; refusing replacement.")
    return "boot"


def initialize(storage, iso, username, timezone, keyboard):
    state = read_state(storage)
    action = restart_action(storage, state)
    identity = {"username": username, "timezone": timezone, "keyboard": keyboard}
    identity_path = Path(storage) / "omarchy/identity.json"
    if state is not None:
        if state["username"] != username:
            raise StateError("USERNAME differs from the installed identity; refusing user reset.")
        if not identity_path.exists() or json.loads(identity_path.read_text()) != identity:
            raise StateError("First-install identity settings differ or are missing; restore USERNAME, TZ and KEYBOARD.")
    else:
        state = {"schema_version": 1, "phase": "download", "iso_version": iso["version"],
                 "iso_sha256": iso["sha256"], "username": username, "error": ""}
        # A crash between these files fails closed; neither authorizes a disk overwrite.
        atomic_json(identity_path, identity)
        atomic_json(Path(storage) / "omarchy/state.json", state)
    return action


def transition(storage, phase):
    state = read_state(storage)
    if state is None or phase not in PHASES:
        raise StateError("Missing checkpoint or invalid transition.")
    before, after = PHASES.index(state["phase"]), PHASES.index(phase)
    if after not in {before, before + 1}:
        raise StateError("Installation checkpoints cannot be skipped or moved backwards.")
    state.update(phase=phase, error="")
    atomic_json(Path(storage) / "omarchy/state.json", state)


def record_failure(storage, code):
    message = ERRORS[code]
    state = read_state(storage)
    if state is not None:
        state["error"] = message
        atomic_json(Path(storage) / "omarchy/state.json", state)
    return message


def verify_installer(path, digest):
    with open(path, "rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise StateError("Pinned ISO SHA-256 mismatch; installer rejected.")


def promote_installer(partial, final, digest):
    verify_installer(partial, digest)
    os.replace(partial, final)


def status(phase, message, stage=None):
    if phase not in (*PHASES, "failed"):
        raise StateError("Invalid runtime phase.")
    if not isinstance(message, str) or not message or "\n" in message or "\r" in message:
        raise StateError("Invalid public status message.")
    if stage is not None and (not isinstance(stage, str) or stage not in STATUS_STAGES[phase]):
        raise StateError("Invalid runtime stage.")
    value = {"phase": phase, "message": message}
    if stage is not None:
        value["stage"] = stage
    atomic_json("/run/omarchy/web/status.json", value)


def main():
    action, *args = sys.argv[1:]
    storage = Path("/storage")
    if action == "claim":
        with storage_claim(storage) as fd:
            os.set_inheritable(fd, True)
            os.environ["OMARCHY_LOCK_FD"] = str(fd)
            os.execv("/bin/bash", ["bash", "/opt/omarchy/src/entry.sh", "--locked"])
    elif action == "initialize":
        config = json.loads(Path("/run/omarchy/config.json").read_text())
        pins = json.loads(Path("/opt/omarchy/versions.json").read_text())
        print(initialize(storage, pins["iso"], config["USERNAME"], config["TZ"], config["KEYBOARD"]))
    elif action == "phase":
        print(read_state(storage)["phase"])
    elif action == "transition":
        transition(storage, args[0])
    elif action in {"fail", "supervisor-failure"}:
        existing = read_state(storage)
        message = (existing["error"] if action == "supervisor-failure" and existing and existing["error"]
                   else record_failure(storage, args[0]))
        status("failed", message)
        print(message, file=sys.stderr)
    elif action == "status":
        status(*args)
    elif action == "verify":
        verify_installer(*args)
    elif action == "promote":
        promote_installer(*args)
    else:
        raise StateError("Unknown state operation.")


if __name__ == "__main__":
    try:
        main()
    except (StateError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
