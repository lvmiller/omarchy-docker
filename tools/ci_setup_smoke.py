#!/usr/bin/env python3
"""Exercise real fixture initialization and read-only host diagnostics."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from ci_support import CiCommandError, isolated_project


def _secret_bytes(project: Path) -> dict[str, bytes]:
    secrets = project / "secrets"
    return {path.name: path.read_bytes() for path in sorted(secrets.iterdir()) if path.is_file()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Locally built runtime image tag to diagnose.")
    arguments = parser.parse_args(argv)

    try:
        with isolated_project(arguments.image) as project:
            initial_environment = (project.directory / ".env").read_bytes()
            initial_secrets = _secret_bytes(project.directory)
            if set(initial_secrets) != {"guest_password", "web_password"}:
                raise RuntimeError("Fixture initialization did not create both password files.")
            if project.container_id() or project.storage_exists():
                raise RuntimeError("Fixture initialization started a service or created guest storage.")

            project.setup("init", "--profile", "tcg")
            if (project.directory / ".env").read_bytes() != initial_environment:
                raise RuntimeError("Repeated initialization changed the fixture environment.")
            if _secret_bytes(project.directory) != initial_secrets:
                raise RuntimeError("Repeated initialization changed fixture secrets.")

            project.setup("doctor")
            if project.container_id():
                raise RuntimeError("Read-only diagnostics started the VM service.")
            if project.storage_exists():
                raise RuntimeError("Read-only diagnostics created persistent guest storage.")
    except (CiCommandError, OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
