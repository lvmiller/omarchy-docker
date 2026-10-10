"""Assemble private, digest-pinned release assets; never build or invent digests."""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import urllib.error
import urllib.request
import zipfile


VERSION = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?\Z")
REVISION = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
REQUIRED_FILES = (
    "setup.py", "setup.ps1", "setup.sh", "src/settings.py",
    "src/setup_host.py", "src/setup_session.py", ".env.example", "versions.json",
    "compose.kvm.yml", "compose.gpu.yml", "README.md", "REQUIREMENTS.md",
)
VARIANTS = {
    "standard": {"target": "final", "platforms": ["linux/amd64", "linux/arm64"]},
    "wsl_gpu": {"target": "wsl-gpu", "platforms": ["linux/amd64"]},
}


def validate_identity(repository, version, revision):
    for label, value, pattern in (("repository", repository, REPOSITORY),
                                  ("version", version, VERSION),
                                  ("revision", revision, REVISION)):
        if not pattern.fullmatch(value):
            raise ValueError(f"Invalid release {label}")


def image_names(repository):
    if not REPOSITORY.fullmatch(repository):
        raise ValueError("Invalid release repository")
    image = "ghcr.io/" + repository.lower()
    return {"standard": image, "wsl_gpu": image + "-wsl-gpu"}


def github_get(path, token):
    request = urllib.request.Request(
        "https://api.github.com/" + path,
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise ValueError(f"GitHub access check failed (HTTP {error.code})") from None
    except urllib.error.URLError:
        raise ValueError("GitHub access check failed") from None


def check_private(repository, token, require_packages=False, version=None):
    """Refuse public source/packages; new GHCR packages default to private."""
    if not REPOSITORY.fullmatch(repository):
        raise ValueError("Invalid release repository")
    if not token:
        raise ValueError("GH_TOKEN is required for private publication")
    repo = github_get("repos/" + repository, token)
    if not repo or repo.get("private") is not True:
        raise ValueError("Publication requires an accessible private source repository")
    owner, name = repository.lower().split("/")
    owner_kind = repo.get("owner", {}).get("type")
    if owner_kind not in ("Organization", "User"):
        raise ValueError("Unsupported GitHub package owner")
    namespace = "orgs" if owner_kind == "Organization" else "users"
    for package in (name, name + "-wsl-gpu"):
        data = github_get(f"{namespace}/{owner}/packages/container/{package}", token)
        if data is None:
            if require_packages:
                raise ValueError(f"Published package is not accessible: {package}")
        elif data.get("visibility") != "private":
            raise ValueError(f"Refusing non-private package: {package}")
    if version is not None:
        if not VERSION.fullmatch(version):
            raise ValueError("Invalid release version")
        for suffix in ("git/ref/tags/", "releases/tags/"):
            if github_get(f"repos/{repository}/{suffix}{version}", token) is not None:
                raise ValueError("Release version already exists; choose a new version")


def image_only(config, image, variable):
    result = copy.deepcopy(config)
    services = result.get("services")
    if not isinstance(services, dict) or set(services) != {"omarchy"}:
        raise ValueError("Expected exactly the omarchy service in Compose input")
    service = services["omarchy"]
    if not isinstance(service, dict):
        raise ValueError("Invalid omarchy service in Compose input")
    service.pop("build", None)
    service["image"] = f"${{{variable}:-{image}}}"
    service["pull_policy"] = "always"
    # Do not inherit the checkout-directory project name from `compose config`.
    result.pop("name", None)
    return result


def json_text(value):
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def assemble(root, output, repository, version, revision, standard_digest,
             wsl_digest, base_config, wsl_config):
    validate_identity(repository, version, revision)
    for digest in (standard_digest, wsl_digest):
        if not DIGEST.fullmatch(digest):
            raise ValueError("Expected a real sha256 build digest for each image")
    root, output = Path(root), Path(output)
    files = list(REQUIRED_FILES)
    if (root / "compose.iso-cache.yml").is_file():
        files.append("compose.iso-cache.yml")
    missing = [name for name in files if not (root / name).is_file()]
    if missing:
        raise ValueError("Release helpers/assets missing: " + ", ".join(missing))
    if output.exists() and any(output.iterdir()):
        raise ValueError("Release output directory must be empty")
    dependencies = json.loads((root / "versions.json").read_text(encoding="utf-8"))
    images = {}
    for variant, digest in (("standard", standard_digest), ("wsl_gpu", wsl_digest)):
        images[variant] = dict(VARIANTS[variant], digest=digest,
                               reference=image_names(repository)[variant] + "@" + digest)
    base = image_only(base_config, images["standard"]["reference"], "OMARCHY_IMAGE")
    wsl = image_only(wsl_config, images["wsl_gpu"]["reference"], "OMARCHY_WSL_GPU_IMAGE")
    # Overlays must stay overlays: rendering base+WSL together would duplicate or
    # override settings when setup combines them with a user's private override.
    if any(key in wsl_config for key in ("secrets", "volumes")) or "env_file" in wsl["services"]["omarchy"]:
        raise ValueError("WSL input must be the standalone overlay, not a merged base")
    for name in files:
        if name.startswith("compose."):
            text = (root / name).read_text(encoding="utf-8")
            if re.search(r"^\s*build\s*:", text, re.MULTILINE):
                raise ValueError(f"Unexpected build fallback in {name}")
    output.mkdir(parents=True, exist_ok=True)
    for name in files:
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, destination)
    (output / "compose.yml").write_text(json_text(base), encoding="utf-8")
    (output / "compose.wsl-gpu.yml").write_text(json_text(wsl), encoding="utf-8")
    archive_name = f"omarchy-docker-{version}.zip"
    payload = sorted(path for path in output.rglob("*") if path.is_file())
    lock = {
        "schema_version": 1,
        "version": version,
        "source": {"repository": "https://github.com/" + repository, "revision": revision},
        "images": images,
        "dependencies": dependencies,
        "artifacts": {path.relative_to(output).as_posix(): sha256(path) for path in payload},
    }
    lock_path = output / "release.json"
    lock_path.write_text(json_text(lock), encoding="utf-8")
    payload.append(lock_path)
    sums = "".join(f"{sha256(path)}  {path.relative_to(output).as_posix()}\n"
                   for path in sorted(payload))
    sums_path = output / "SHA256SUMS"
    sums_path.write_text(sums, encoding="utf-8")
    with zipfile.ZipFile(output / archive_name, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(payload + [sums_path]):
            archive.write(path, path.relative_to(output).as_posix())
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    private = commands.add_parser("check-private")
    private.add_argument("--repository", required=True)
    private.add_argument("--require-packages", action="store_true")
    private.add_argument("--new-version")
    build = commands.add_parser("assemble")
    for name in ("repository", "version", "revision", "standard-digest", "wsl-digest",
                 "base-config", "wsl-config", "output"):
        build.add_argument("--" + name, required=True)
    build.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        if args.command == "check-private":
            check_private(args.repository, os.environ.get("GH_TOKEN", ""),
                          args.require_packages, args.new_version)
        else:
            assemble(args.root, args.output, args.repository, args.version, args.revision,
                     args.standard_digest, args.wsl_digest,
                     json.loads(Path(args.base_config).read_text(encoding="utf-8")),
                     json.loads(Path(args.wsl_config).read_text(encoding="utf-8")))
    except (ValueError, OSError) as error:
        parser.exit(1, f"release: {error}\n")


if __name__ == "__main__":
    main()
