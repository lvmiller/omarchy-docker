"""Select expensive CI jobs without filtering away the required workflow."""
import json
import os
from pathlib import Path
import subprocess


IMAGE_FILES = {
    ".dockerignore", ".env.example", "Dockerfile", "setup.py", "setup.ps1", "setup.sh",
    "versions.json", "compose.yml", "compose.build.yml", "compose.kvm.yml", "compose.gpu.yml",
    "compose.wsl-gpu.yml", "compose.iso-cache.yml", "tools/build_camera_package.py",
    "tools/ci_support.py", "tools/ci_setup_smoke.py", "tools/ci_image_scan.py",
    ".github/workflows/image-checks.yml", ".github/workflows/build-matrix.yml",
}
HEAVY_FILES = {
    "Dockerfile", "versions.json", ".dockerignore", "tools/build_camera_package.py",
    ".github/workflows/image-checks.yml", ".github/workflows/build-matrix.yml",
}
WINDOWS_FILES = {
    ".env.example", "setup.py", "setup.ps1", "setup.sh", "src/settings.py", "tools/release.py",
    "tests/test_release.py", ".github/workflows/windows-setup.yml",
}
ALL_FILES = {".github/workflows/checks.yml", "tools/ci_changes.py"}


def select(paths):
    if paths is None or any(path in ALL_FILES for path in paths):
        return {"image": True, "heavy": True, "windows": True}
    return {
        "image": any(path in IMAGE_FILES or path.startswith(
            ("src/", "guest/", "templates/", "web/", "patches/", "graphics/", "tools/ci_security"))
            for path in paths),
        "heavy": any(path in HEAVY_FILES or path.startswith(("graphics/", "patches/"))
                     for path in paths),
        "windows": any(path in WINDOWS_FILES or path.startswith(("src/setup_", "tests/test_setup_"))
                       or (path.startswith("compose") and path.endswith(".yml")) for path in paths),
    }


def changed_paths(event_name, event):
    if event_name == "pull_request":
        before = event["pull_request"]["base"]["sha"]
        after = event["pull_request"]["head"]["sha"]
        revisions = f"{before}...{after}"
    elif event_name == "push":
        before, after = event["before"], event["after"]
        if set(before) == {"0"} or set(after) == {"0"}:
            return None
        revisions = f"{before}..{after}"
    else:
        return None
    result = subprocess.run(["git", "diff", "--name-only", "-z", revisions, "--"],
                            capture_output=True, check=False)
    if result.returncode:
        # Missing history must increase coverage, not silently suppress a build.
        return None
    return result.stdout.decode("utf-8", errors="surrogateescape").rstrip("\0").split("\0")


def main():
    event_name = os.environ["GITHUB_EVENT_NAME"]
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    if event_name == "workflow_dispatch":
        requested = event.get("inputs", {}).get("heavy", False)
        jobs = {"image": True, "windows": True, "heavy": str(requested).lower() == "true"}
    else:
        jobs = select(changed_paths(event_name, event))
    print(json.dumps(jobs, sort_keys=True))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for name, enabled in jobs.items():
            output.write(f"{name}={str(enabled).lower()}\n")


if __name__ == "__main__":
    main()
