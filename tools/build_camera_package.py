#!/usr/bin/env python3
"""Build the pinned, patched v4l2loopback DKMS pacman source package."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

PACKAGE_NAME = "v4l2loopback-omarchy-dkms"
PACKAGE_VERSION = "0.15.4.omarchy1-1"
DKMS_VERSION = "0.15.4.omarchy1"
MODULE_VERSION = "0.15.4-omarchy1"
SOURCE_DIRECTORY = f"v4l2loopback-{DKMS_VERSION}"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url, destination):
    request = urllib.request.Request(url, headers={"User-Agent": "omarchy-docker-package-builder"})
    with urllib.request.urlopen(request, timeout=900) as response, destination.open("wb") as stream:
        shutil.copyfileobj(response, stream)


def extract(archive, destination):
    with tarfile.open(archive, "r:*") as bundle:
        members = bundle.getmembers()
        for member in members:
            candidate = (destination / member.name).resolve()
            if not candidate.is_relative_to(destination.resolve()):
                raise ValueError(f"source archive contains unsafe member {member.name!r}")
        bundle.extractall(destination, members, filter="data")
    roots = [entry for entry in destination.iterdir() if entry.is_dir()]
    if len(roots) != 1:
        raise ValueError("source archive must contain exactly one top-level directory")
    return roots[0]


def write_dkms_config(source):
    (source / "dkms.conf").write_text(
        'PACKAGE_NAME="v4l2loopback"\n'
        f'PACKAGE_VERSION="{DKMS_VERSION}"\n'
        'BUILT_MODULE_NAME[0]="v4l2loopback"\n'
        'DEST_MODULE_LOCATION[0]="/kernel/drivers/media/video"\n'
        'MAKE[0]="make KERNELRELEASE=${kernelver}"\n'
        'CLEAN="make clean"\n'
        'AUTOINSTALL="yes"\n', encoding="utf-8")


def package_info(installed_size, epoch):
    return (
        f"pkgname = {PACKAGE_NAME}\n"
        f"pkgbase = {PACKAGE_NAME}\n"
        f"pkgver = {PACKAGE_VERSION}\n"
        "pkgdesc = Patched virtual V4L2 loopback camera kernel module\n"
        "url = https://github.com/umlaeute/v4l2loopback\n"
        f"builddate = {epoch}\n"
        "packager = Omarchy Docker\n"
        f"size = {installed_size}\n"
        "arch = any\n"
        "license = GPL\n"
        "provides = v4l2loopback-dkms\n"
        "conflict = v4l2loopback-dkms\n"
        "depend = dkms\n"
        "xdata = pkgtype=pkg\n"
    ).encode("utf-8")


def source_entries(source):
    for entry in sorted(source.rglob("*"), key=lambda item: item.relative_to(source).as_posix()):
        if entry.name == ".gitversion":
            continue
        if entry.is_symlink():
            raise ValueError(f"source package must not contain symlink {entry}")
        if not entry.is_file() and not entry.is_dir():
            raise ValueError(f"source package contains unsupported entry {entry}")
        yield entry


def tar_add(tar, name, mode, epoch, data=None):
    info = tarfile.TarInfo(name)
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = epoch
    info.mode = mode
    if data is None:
        info.type = tarfile.DIRTYPE
        info.size = 0
        tar.addfile(info)
    else:
        info.size = len(data)
        import io
        tar.addfile(info, io.BytesIO(data))


def create_package(source, output, epoch):
    package_root = Path("usr/src") / SOURCE_DIRECTORY
    entries = list(source_entries(source))
    installed_size = sum(entry.stat().st_size for entry in entries if entry.is_file())
    temporary_tar = output.with_suffix(".tar")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(temporary_tar, "w", format=tarfile.GNU_FORMAT) as archive:
        tar_add(archive, ".PKGINFO", 0o644, epoch, package_info(installed_size, epoch))
        for directory in (Path("usr"), Path("usr/src"), package_root):
            tar_add(archive, directory.as_posix(), 0o755, epoch)
        for entry in entries:
            relative = entry.relative_to(source)
            archive_name = (package_root / relative).as_posix()
            if entry.is_dir():
                tar_add(archive, archive_name, 0o755, epoch)
            else:
                tar_add(archive, archive_name, entry.stat().st_mode & 0o777, epoch, entry.read_bytes())
    subprocess.run(["zstd", "--quiet", "--threads=1", "--no-check", "-19", "--force",
                    str(temporary_tar), "-o", str(output)], check=True)
    temporary_tar.unlink()


def build(args):
    versions = json.loads(args.versions.read_text(encoding="utf-8"))
    pin = versions["v4l2loopback"]
    if pin["commit"] != "0f9ee86760b7f2bea174b7e3e7a1d38845da0ab4":
        raise ValueError("v4l2loopback source commit must be the audited 0.15.4 commit")
    if (pin["package_version"] != PACKAGE_VERSION or pin["dkms_version"] != DKMS_VERSION or
            pin["module_version"] != MODULE_VERSION):
        raise ValueError("v4l2loopback package, DKMS, or module version does not match the camera contract")
    epoch = int(pin["source_date_epoch"])
    with tempfile.TemporaryDirectory(prefix="omarchy-camera-") as temporary:
        work = Path(temporary)
        source_tar = work / "source.tar.gz"
        download(pin["url"], source_tar)
        if sha256(source_tar) != pin["sha256"]:
            raise ValueError("v4l2loopback source checksum failed")
        source = extract(source_tar, work / "extract")
        for marker in source.rglob(".gitversion"):
            marker.unlink()
        subprocess.run(["patch", "--batch", "--fuzz=0", "--forward", "-p1", "-i", str(args.patch.resolve())],
                       cwd=source, check=True)
        if list(source.rglob(".gitversion")):
            raise ValueError("v4l2loopback source retained .gitversion")
        source.rename(source.with_name(SOURCE_DIRECTORY))
        source = source.with_name(SOURCE_DIRECTORY)
        write_dkms_config(source)
        create_package(source, args.output, epoch)
    package_digest = sha256(args.output)
    manifest = {
        "package": args.output.name,
        "sha256": package_digest,
        "identity": {"name": PACKAGE_NAME, "version": PACKAGE_VERSION},
        "dkms_version": DKMS_VERSION,
        "module_version": MODULE_VERSION,
        "source": {"url": pin["url"], "commit": pin["commit"], "sha256": pin["sha256"]},
    }
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--versions", type=Path, required=True)
    parser.add_argument("--patch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
