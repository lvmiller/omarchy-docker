"""Run focused correctness checks without rewriting source or creating a cache."""
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    missing = [name for name in ("ruff", "shellcheck") if shutil.which(name) is None]
    if missing:
        print("Missing static-check prerequisites: " + ", ".join(missing), file=sys.stderr)
        return 1
    shells = [ROOT / "setup.sh"]
    for directory in ("src", "guest", "graphics"):
        shells.extend(sorted((ROOT / directory).glob("*.sh")))
    commands = (
        ["ruff", "check", "--no-cache", "--config", "ruff.toml",
         "setup.py", "src", "guest", "tools", "tests", ".omarchy-media"],
        ["shellcheck", "--severity=warning", *[str(path.relative_to(ROOT)) for path in shells]],
    )
    failed = False
    for command in commands:
        print("Running " + " ".join(command), flush=True)
        result = subprocess.run(command, cwd=ROOT, check=False)
        failed = failed or result.returncode != 0
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
