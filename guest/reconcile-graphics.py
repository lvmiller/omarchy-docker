#!/usr/bin/env python3
"""Only the wrapper may cycle the VM after this user-owned extension changes."""
import os
from pathlib import Path
import sys
import tempfile

os.umask(0o077)
mode = sys.stdin.read().strip()
if mode not in {"Y", "N"}:
    sys.exit("Graphics mode must be Y or N")
content = "# Managed Omarchy Docker graphics extension.\n"
if mode == "N":
    content += "export LIBGL_ALWAYS_SOFTWARE=1\nexport GALLIUM_DRIVER=llvmpipe\n"
path = Path.home() / ".config/uwsm/env.d/90-omarchy-docker"
path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
if path.exists() and path.read_text() == content:
    print("unchanged")
else:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".graphics.")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print("changed")
