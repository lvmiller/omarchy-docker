#!/usr/bin/env python3
"""Receive an EnvironmentFile over SSH stdin; never evaluate it as shell code."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

os.umask(0o077)
path = Path.home() / ".config/omarchy-docker/remoting.env"
path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
content = sys.stdin.buffer.read()
changed = not path.exists() or path.read_bytes() != content
if changed:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".remoting.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", "graphical-session.target"]).returncode == 0:
        subprocess.run(["systemctl", "--user", "restart", "omarchy-remoting.service"], check=True)
else:
    os.chmod(path, 0o600)
