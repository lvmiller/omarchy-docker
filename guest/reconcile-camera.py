#!/usr/bin/env python3
"""Clear idle camera frames on current and future boots without guest sudo."""
import os
from pathlib import Path
import subprocess
import tempfile

os.umask(0o077)
uid = os.getuid()
os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"
os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{uid}/bus"
path = Path.home() / ".config/systemd/user/omarchy-remoting.service.d/90-webcam-privacy.conf"
content = (
    b"[Service]\n"
    b"Environment=SELKIES_WEBCAM_PIXEL_FORMAT=I420\n"
    b"ExecStartPre=/usr/bin/grep -qx 0.15.4-omarchy1 /sys/module/v4l2loopback/version\n"
    b"ExecStartPre=/usr/bin/v4l2-ctl --device=/dev/video10 --set-ctrl=timeout=1000\n"
)
path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
if not path.exists() or path.read_bytes() != content:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".webcam-privacy.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
else:
    os.chmod(path, 0o600)
# First provisioning can precede module loading. The mandatory reboot loads the
# package-owned privacy module. A ready guest requires an explicit sudo package
# migration and reboot; never obtain its password or unload a live module here.
if Path("/dev/video10").is_char_device():
    loaded = Path("/sys/module/v4l2loopback/version")
    if not loaded.exists() or loaded.read_text(encoding="ascii").strip() != "0.15.4-omarchy1":
        raise SystemExit("Camera privacy module migration required: explicitly install the pinned "
                         "v4l2loopback-omarchy-dkms package with sudo, then reboot the guest.")
    subprocess.run(["v4l2-ctl", "--device=/dev/video10", "--set-ctrl=timeout=1000"], check=True)
