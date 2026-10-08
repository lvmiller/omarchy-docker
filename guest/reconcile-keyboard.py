#!/usr/bin/env python3
"""Serve a private copy of Selkies' frontend with the browser Super-key control."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

APP_ROOT = Path.home() / ".local/share/omarchy-docker"
WEB_ROOT = APP_ROOT / "desktop"
MANIFEST = APP_ROOT / "keyboard-native-manifest.json"
ASSETS = ("keyboard-wire.js", "keyboard.js", "keyboard.css")
INJECTION = (
    b'\n<link rel="stylesheet" href="keyboard.css">\n'
    b'<script src="keyboard-wire.js"></script>\n'
    b'<script src="keyboard.js"></script>\n'
)
DISCOVER = """
import importlib.metadata, importlib.resources, json, os
print(json.dumps({
    'root': os.fspath(importlib.resources.files('selkies.selkies_web')),
    'version': importlib.metadata.version('selkies'),
}))
"""


def atomic_write(path, content):
    # Neither an existing user symlink nor a tampered manifest may redirect writes.
    relative = path.relative_to(APP_ROOT)
    parent = APP_ROOT
    for part in relative.parts[:-1]:
        parent /= part
        if parent.is_symlink():
            raise ValueError(f"Managed frontend directory is a symlink: {parent}")
        parent.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Managed frontend asset is not a regular file: {path}")
    if path.exists() and path.read_bytes() == content:
        os.chmod(path, 0o600)
        return
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".keyboard-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def reconcile(asset_dir):
    os.umask(0o077)
    native = json.loads(subprocess.check_output(["/opt/selkies/bin/python", "-c", DISCOVER], text=True))
    source_root = Path(native["root"])
    if not (source_root / "index.html").is_file():
        raise ValueError("Installed Selkies frontend is missing index.html")
    sources = {}
    for source in sorted(source_root.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"Native frontend contains a symlink: {source}")
        if source.is_file():
            sources[source.relative_to(source_root).as_posix()] = source
    for name in ASSETS:
        source = asset_dir / name
        if name in sources or source.is_symlink() or not source.is_file():
            raise ValueError(f"Missing or conflicting keyboard asset: {name}")
        sources[name] = source

    if APP_ROOT.is_symlink() or WEB_ROOT.is_symlink() or MANIFEST.is_symlink():
        raise ValueError("Managed frontend paths must not be symlinks")
    APP_ROOT.mkdir(parents=True, mode=0o700, exist_ok=True)
    WEB_ROOT.mkdir(mode=0o700, exist_ok=True)
    previous = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {"files": {}}
    hashes = {}
    # Hash each source once. Unchanged targets are not rewritten; the index is
    # published last so it never points to a not-yet-staged custom asset.
    for relative in sorted(sources, key=lambda name: (name == "index.html", name)):
        content = sources[relative].read_bytes()
        if relative == "index.html":
            head = re.search(rb"<head(?:\s[^>]*)?>", content, re.IGNORECASE)
            if head is None:
                raise ValueError("Installed Selkies index has no opening head tag")
            content = content[:head.end()] + INJECTION + content[head.end():]
        hashes[relative] = hashlib.sha256(content).hexdigest()
        atomic_write(WEB_ROOT / relative, content)

    for relative in previous["files"].keys() - hashes.keys():
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Invalid managed frontend manifest path")
        target = WEB_ROOT / path
        if target.is_symlink() or not target.parent.resolve().is_relative_to(WEB_ROOT.resolve()):
            raise ValueError("Obsolete frontend asset is outside the managed directory")
        target.unlink(missing_ok=True)

    material = {"package_version": native["version"], "files": hashes}
    serialized = json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    revision = hashlib.sha256(serialized).hexdigest()
    atomic_write(MANIFEST, serialized + b"\n")
    return revision


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: reconcile-keyboard.py KEYBOARD_ASSET_DIRECTORY")
        print(reconcile(Path(sys.argv[1])))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f"Keyboard web-root reconciliation failed: {error}", file=sys.stderr)
        sys.exit(1)
