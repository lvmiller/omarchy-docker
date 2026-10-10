#!/usr/bin/env python3
"""Cross-platform Omarchy Docker setup command."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from setup_host import SetupError
import setup_host


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--project-dir", type=Path, default=ROOT,
                         help="Compose project directory (default: this setup script's directory).")
    subparsers = command.add_subparsers(dest="command", required=True)
    setup_host.register(subparsers)
    try:
        import setup_session
    except ImportError as error:
        raise RuntimeError("The setup session command module is missing.") from error
    setup_session.register(subparsers)
    return command


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        return int(arguments.func(arguments) or 0)
    except SetupError as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
