#!/usr/bin/env python3
"""Install the pinned camera DKMS package; never unload a live camera module."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

PACKAGE_NAME = "v4l2loopback-omarchy-dkms"
PACKAGE_VERSION = "0.15.4.omarchy1-1"
MODULE_VERSION = "0.15.4-omarchy1"


def query(command):
    return subprocess.run(command, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=False)



def installed_kernel():
    """Return the sole installed linux-omarchy kernel with a module directory."""
    listing = query(["pacman", "-Qlq", "linux-omarchy"])
    if listing.returncode != 0:
        raise ValueError("Unable to list files installed by linux-omarchy.")
    modules = Path("/usr/lib/modules")
    candidates = {
        entry.parts[4]
        for line in listing.stdout.splitlines()
        if (entry := Path(line)).parts[:4] == ("/", "usr", "lib", "modules")
        and len(entry.parts) >= 5
        and (modules / entry.parts[4]).is_dir()
    }
    if len(candidates) != 1:
        raise ValueError("Unable to identify exactly one installed linux-omarchy kernel.")
    return candidates.pop()


def selected_kernel(kernel):
    if kernel is None:
        return installed_kernel()
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", kernel) or not (Path("/usr/lib/modules") / kernel).is_dir():
        raise ValueError("Selected kernel is not an installed module directory.")
    return kernel


def verify_manifest(manifest, package, expected):
    if manifest is None:
        return
    try:
        policy = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Camera package manifest is unreadable: {error}") from None
    if (policy.get("sha256") != expected
            or policy.get("identity") != {"name": PACKAGE_NAME, "version": PACKAGE_VERSION}
            or policy.get("module_version") != MODULE_VERSION
            or policy.get("package") != package.name):
        raise ValueError("Camera package manifest does not match the supported name and version.")

def install(package, expected, kernel=None, manifest=None):
    if platform.system() != "Linux" or os.geteuid() != 0:
        raise ValueError("Camera module migration requires guest root privileges; run with sudo.")
    if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("Camera package installation requires a pinned SHA-256 digest.")
    verify_manifest(manifest, package, expected)
    kernel = selected_kernel(kernel)
    digest = hashlib.sha256()
    with package.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError("Camera package checksum failed; nothing was installed.")
    identity = f"{PACKAGE_NAME} {PACKAGE_VERSION}"
    archive = query(["pacman", "-Qp", "--", str(package)])
    if archive.returncode != 0 or archive.stdout.strip() != identity:
        raise ValueError("Camera package metadata does not match the supported name and version.")
    installed = query(["pacman", "-Q", PACKAGE_NAME])
    if installed.returncode != 0 or installed.stdout.strip() != identity:
        # ALPM_QUESTION_CONFLICT_PKG (4): permit replacing the stock DKMS
        # package with this checksum-verified, conflicting custom package.
        subprocess.run(["pacman", "-U", "--noconfirm", "--ask=4", "--", str(package)],
                       stdout=sys.stderr, stderr=sys.stderr, check=True)
    module = query(["modinfo", "-k", kernel, "-F", "version", "v4l2loopback"])
    installed_module_version = module.stdout.strip() if module.returncode == 0 else None
    if installed_module_version != MODULE_VERSION:
        raise ValueError("Patched camera module is not installed for the selected kernel; check DKMS and its headers.")
    loaded = Path("/sys/module/v4l2loopback/version")
    loaded_module_version = loaded.read_text(encoding="ascii").strip() if loaded.exists() else None
    running_kernel = platform.release()
    pending_installed_kernel = kernel != running_kernel
    reboot_required = pending_installed_kernel or loaded_module_version != MODULE_VERSION
    return {"package": PACKAGE_NAME, "package_version": PACKAGE_VERSION,
            "module_version": MODULE_VERSION, "kernel": kernel,
            "installed_module_version": installed_module_version,
            "running_kernel": running_kernel, "loaded_module_version": loaded_module_version,
            "pending_installed_kernel": pending_installed_kernel,
            "reboot_required": reboot_required,
            "message": "Reboot the guest before using remoting." if reboot_required else "Patched camera module is loaded."}


def check_loaded():
    """Unprivileged post-reboot check against the installed kernel, not a stale module."""
    kernel = installed_kernel()
    if platform.release() != kernel:
        raise ValueError("The installed linux-omarchy kernel is not running yet.")
    loaded = Path("/sys/module/v4l2loopback/version").read_text(encoding="ascii").strip()
    installed = query(["modinfo", "-k", kernel, "-F", "version", "v4l2loopback"])
    if loaded != MODULE_VERSION or installed.returncode or installed.stdout.strip() != MODULE_VERSION:
        raise ValueError("The pinned camera module is not both installed and loaded.")
    return {"kernel": kernel, "module_version": loaded}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--sha256", help="Trusted pinned package SHA-256 digest")
    parser.add_argument("--kernel", help="Installed kernel whose DKMS module must be present")
    parser.add_argument("--manifest", type=Path, help="Pinned manifest to verify with the package")
    parser.add_argument("--check-loaded", action="store_true", help="Verify active installed-kernel/module state without sudo")
    args = parser.parse_args()
    if args.check_loaded:
        if any((args.package, args.sha256, args.kernel, args.manifest)):
            parser.error("--check-loaded cannot be combined with installation options")
    elif args.package is None or args.sha256 is None:
        parser.error("--package and --sha256 are required for installation")
    try:
        result = check_loaded() if args.check_loaded else install(
            args.package.resolve(), args.sha256, args.kernel,
            args.manifest.resolve() if args.manifest else None)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Camera module migration failed: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
