#!/usr/bin/env python3
"""Validate operator input before disk work; construct private runtime/seed files."""
import base64
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sys
import tempfile

from state import StateError, atomic_json, atomic_write, read_state, restart_action
from graphics import validate_graphics, wsl_environment
from settings import ConfigError, secret_line, validate_settings

ROOT = Path("/opt/omarchy")
RUN = Path("/run/omarchy")


def prepare():
    config = validate_settings(os.environ)
    storage = Path("/storage")
    if not storage.is_dir():
        raise StateError("/storage must be a writable persistent directory.")
    state = read_state(storage)
    restart_action(storage, state)
    credentials = {"web": secret_line(os.environ.get("WEB_PASSWORD_FILE", "/run/secrets/web_password"), "Web password")}
    if state is None or state["phase"] != "ready":
        credentials["guest"] = secret_line(os.environ.get("PASSWORD_FILE", "/run/secrets/guest_password"), "Guest password")
    try:
        with tempfile.TemporaryFile(dir=storage) as probe:
            probe.write(b"storage-probe")
            probe.flush()
            os.fsync(probe.fileno())
    except OSError:
        raise StateError("/storage is not writable.") from None
    if config["KVM"] == "Y":
        if platform.machine() != "x86_64":
            raise StateError("The x86-64 guest requires an x86-64 KVM host; use explicit experimental KVM=N on ARM.")
        try:
            fd = os.open("/dev/kvm", os.O_RDWR)
            try:
                if fcntl.ioctl(fd, 0xAE00, 0) != 12:
                    raise OSError
            finally:
                os.close(fd)
        except OSError:
            raise StateError("KVM=Y requires usable /dev/kvm (KVM_GET_API_VERSION=12); no TCG fallback.") from None
    validate_graphics(config)
    # Only allowlisted settings are passed to upstream; no arbitrary QEMU options.
    atomic_json(RUN / "config.json", config)
    atomic_json(RUN / "credentials.json", credentials)
    atomic_write(RUN / "settings.sh", "\n".join(f"{key}={shlex.quote(str(value))}" for key, value in config.items()) + "\n")
    password_hash = subprocess.run(["caddy", "hash-password", "--algorithm", "argon2id"], input=(credentials["web"] + "\n").encode(), stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    template = (ROOT / "templates/Caddyfile").read_text()
    for key, value in {"HOST": config["TLS_AUTHORITY"], "SNI": config["TLS_HOST"], "USER": config["WEB_USERNAME"], "HASH": password_hash, "ORIGIN": config["PUBLIC_ORIGIN"]}.items():
        template = template.replace("@" + key + "@", value)
    atomic_write(RUN / "Caddyfile", template)
    for name in ("index.html", "status.js"):
        atomic_write(RUN / "web" / name, (ROOT / "web" / name).read_bytes())


def assert_disk():
    config = json.loads((RUN / "config.json").read_text())
    state = read_state("/storage")
    if restart_action("/storage", state) == "boot":
        info = json.loads(subprocess.check_output(["qemu-img", "info", "--output=json", "-f", "qcow2", "/storage/data.qcow2"]))
        if info["virtual-size"] > config["DISK_BYTES"]:
            raise StateError("DISK_SIZE shrink is forbidden; restore the existing capacity or increase it.")
        if info.get("backing-filename"):
            raise StateError("Managed primary disk must not depend on an external backing image.")


def make_seed():
    config = json.loads((RUN / "config.json").read_text())
    credentials = json.loads((RUN / "credentials.json").read_text())
    seed = RUN / "seed"
    seed.mkdir(mode=0o700, exist_ok=True)
    layout = json.loads((ROOT / "templates/user_configuration.json").read_text())
    layout["timezone"] = config["TZ"]
    layout["locale_config"]["kb_layout"] = config["KEYBOARD"]
    partitions = layout["disk_config"]["device_modifications"][0]["partitions"]
    mib = 1024**2
    partitions[1]["size"]["value"] = config["DISK_BYTES"] - partitions[1]["start"]["value"] - mib
    atomic_json(seed / "user_configuration.json", layout)
    hashed = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=(credentials["guest"] + "\n").encode(), stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    atomic_json(seed / "user_credentials.json", {"root_enc_password": hashed,
                "users": [{"enc_password": hashed, "groups": [], "sudo": True, "username": config["USERNAME"]}]})
    atomic_write(seed / "authorized_keys", Path("/storage/omarchy/ssh/id_ed25519.pub").read_bytes())
    atomic_write(seed / "user_encrypt_installation.txt", "false\n")
    subprocess.run(["genisoimage", "-quiet", "-V", "cidata", "-J", "-r", "-o", str(RUN / "seed.iso"), str(seed)], check=True)


def environment_file(web_revision):
    if not re.fullmatch(r"[0-9a-f]{64}", web_revision):
        raise StateError("Desktop asset reconciliation did not return a valid revision.")
    config = json.loads((RUN / "config.json").read_text())
    credentials = json.loads((RUN / "credentials.json").read_text())
    settings = {"SELKIES_BASIC_AUTH_USER": config["WEB_USERNAME"], "SELKIES_BASIC_AUTH_PASSWORD": credentials["web"],
                "SELKIES_ALLOWED_ORIGINS": config["PUBLIC_ORIGIN"],
                "SELKIES_WEB_ROOT": f"/home/{config['USERNAME']}/.local/share/omarchy-docker/desktop"}
    # The existing atomic reconciler restarts once when settings OR assets change.
    print(f"# Desktop assets SHA-256: {web_revision}")
    # systemd EnvironmentFile: quoted backslash, double quote, dollar and backtick.
    # This is data sent on SSH stdin, never shell-evaluated.
    for key, value in settings.items():
        escaped = "".join("\\" + c if c in '\\"$`' else c for c in value)
        print(f'{key}="{escaped}"')


def desktop_probe():
    import urllib.request
    config = json.loads((RUN / "config.json").read_text())
    credentials = json.loads((RUN / "credentials.json").read_text())
    token = base64.b64encode((config["WEB_USERNAME"] + ":" + credentials["web"]).encode()).decode()
    request = urllib.request.Request("http://127.0.0.1:8080/desktop/", headers={"Authorization": "Basic " + token, "Origin": config["PUBLIC_ORIGIN"]})
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise StateError("Authenticated desktop response is not ready.")


def run_runtime(fresh):
    assert_disk()
    config = json.loads((RUN / "config.json").read_text())
    credentials = json.loads((RUN / "credentials.json").read_text())
    # network.sh recreates its resolver snapshot under our private umask, then
    # drops dnsmasq privileges. Supply the real Docker resolvers through its
    # supported options instead; do not weaken the credential/disk umask.
    resolver = Path("/etc/resolv.dnsmasq")
    if not resolver.exists():
        resolver = Path("/etc/resolv.conf")
    servers = []
    for line in resolver.read_text().splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "nameserver":
            servers.append(str(ipaddress.ip_address(fields[1])))
    if not servers:
        raise StateError("Docker supplied no usable DNS resolver.")
    environment = {key: str(config[key]) for key in ("CPU_CORES", "RAM_SIZE", "DISK_SIZE", "KVM", "GPU", "GPU_BACKEND", "RENDERNODE", "TZ")}
    environment.update({
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root", "LANG": "C.UTF-8", "APP": "Omarchy", "PLATFORM": "x64",
        "BOOT_MODE": "uefi", "MACHINE": "q35", "DISK_FMT": "qcow2", "DISK_TYPE": "blk",
        "DISPLAY": "web", "AUDIO": "N", "SHUTDOWN": "Y", "TIMEOUT": "110", "LOGO": "N",
        "QMP": "/run/omarchy/qmp.sock", "NETWORK": "user", "USER_PORTS": "22,8080",
        "IP": "10.203.0.2", "MASK": "255.255.255.0", "PROTECT": "Y",
        "USERNAME": config["WEB_USERNAME"], "PASSWORD": credentials["web"],
        "OMARCHY_INSTALL_USERNAME": config["USERNAME"], "OMARCHY_FRESH": fresh,
        "OMARCHY_LOCK_FD": os.environ.get("OMARCHY_LOCK_FD", ""),
        "ALLOCATE": "N", "DEBUG": "N", "TRACE": "N", "BOOT": "",
        "DNSMASQ_OPTS": "--no-resolv " + " ".join("--server=" + server for server in servers),
    })
    if config["GPU"] == "Y" and config["GPU_BACKEND"] == "wsl-d3d12":
        environment.update(wsl_environment(config["GPU_ADAPTER"]))
    # exec replaces this PID; passwords never occur in exec argv or shell traces.
    os.execve("/run/entry.sh", ["/run/entry.sh"], environment)


if __name__ == "__main__":
    try:
        operation = sys.argv[1]
        if operation == "prepare":
            prepare()
        elif operation == "disk":
            assert_disk()
        elif operation == "seed":
            make_seed()
        elif operation == "environment":
            environment_file(sys.argv[2])
        elif operation == "desktop":
            desktop_probe()
        elif operation == "runtime":
            run_runtime(sys.argv[2])
        elif operation in {"web-password", "guest-password"}:
            sys.stdout.write(json.loads((RUN / "credentials.json").read_text())[operation.split("-")[0]])
        else:
            raise StateError("Unknown configuration operation.")
    except (ConfigError, StateError, OSError, ValueError, subprocess.CalledProcessError) as error:
        # Exceptions from HTTP can include URLs, never credentials; no raw commands.
        print(str(error) if isinstance(error, (ConfigError, StateError)) else "Configuration operation failed; inspect the named input or service.", file=sys.stderr)
        sys.exit(1)
