#!/usr/bin/env python3
"""Scan a local image with a checksum-verified pinned Trivy binary.

The generated reports deliberately retain vulnerability metadata while removing
fields that could carry credentials from image metadata or scanner diagnostics.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

TRIVY_VERSION = "0.69.3"
TRIVY_ARCHIVE = f"trivy_{TRIVY_VERSION}_Linux-64bit.tar.gz"
TRIVY_URL = (
    "https://github.com/aquasecurity/trivy/releases/download/"
    f"v{TRIVY_VERSION}/{TRIVY_ARCHIVE}"
)
# From Aquasecurity's v0.69.3 release checksum manifest.
TRIVY_SHA256 = "1816b632dfe529869c740c0913e36bd1629cb7688bd5634f4a858c1d57c88b75"

SENSITIVE_KEY = re.compile(
    r"(?:secret|password|passwd|token|credential|authorization|private[_. -]?key|"
    r"api[_. -]?key|access[_. -]?key|session|artifact[_. -]?name|"
    r"repo[_. -]?(?:tags?|digests?)|image[_. -]?config|environment|env|"
    r"labels?|history)",
    re.IGNORECASE,
)
SENSITIVE_VALUE = re.compile(
    r"(?:AKIA[0-9A-Z]{16}|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@|"
    r"(?:password|passwd|token|secret|authorization)\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


class ScanError(RuntimeError):
    """A failure to acquire or run the vulnerability scanner."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Local Docker image reference to scan")
    parser.add_argument("--report-dir", required=True, type=Path, help="Directory for safe reports")
    return parser.parse_args()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_extract(archive: Path, destination: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        destination_root = destination.resolve()
        for member in tar.getmembers():
            member_path = (destination / member.name).resolve()
            if os.path.commonpath((destination_root, member_path)) != str(destination_root):
                raise ScanError("Trivy archive contains an unsafe path")
        tar.extractall(destination, filter="data")


def download_trivy(destination: Path) -> Path:
    archive = destination / TRIVY_ARCHIVE
    try:
        with urllib.request.urlopen(TRIVY_URL, timeout=120) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
    except OSError as error:
        raise ScanError("Unable to download the pinned Trivy release") from error

    if sha256(archive) != TRIVY_SHA256:
        raise ScanError("Downloaded Trivy archive does not match the pinned SHA-256")

    extracted = destination / "trivy"
    extracted.mkdir()
    try:
        safe_extract(archive, extracted)
    except (OSError, tarfile.TarError) as error:
        raise ScanError("Unable to extract the verified Trivy archive") from error

    binary = extracted / "trivy"
    if not binary.is_file():
        raise ScanError("Verified Trivy archive does not contain the expected binary")
    binary.chmod(binary.stat().st_mode | 0o111)
    return binary


def redact(value: object, key: str | None = None) -> object:
    if key and SENSITIVE_KEY.search(key):
        return "<redacted>"
    if isinstance(value, dict):
        return {str(item_key): redact(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str) and SENSITIVE_VALUE.search(value):
        return "<redacted>"
    return value


def findings(report: dict[str, object]) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    if report.get("SchemaVersion") != 2 or report.get("ArtifactType") != "container_image":
        raise ScanError("Trivy produced an unexpected image-report schema")
    results = report.get("Results", [])
    if not isinstance(results, list):
        raise ScanError("Trivy produced a report with an unexpected Results field")
    for result in results:
        if not isinstance(result, dict):
            raise ScanError("Trivy produced an invalid image result")
        vulnerabilities = result.get("Vulnerabilities", [])
        if vulnerabilities is None:
            continue
        if not isinstance(vulnerabilities, list):
            raise ScanError("Trivy produced a report with an unexpected Vulnerabilities field")
        for vulnerability in vulnerabilities:
            if not isinstance(vulnerability, dict):
                raise ScanError("Trivy produced an invalid vulnerability entry")
            found.append(vulnerability)
    return found


def write_reports(report_dir: Path, report: dict[str, object]) -> int:
    report_dir.mkdir(parents=True, exist_ok=True)
    safe_report = redact(report)
    report_path = report_dir / "trivy-report.json"
    report_path.write_text(json.dumps(safe_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    all_findings = findings(report)
    by_severity: dict[str, int] = {}
    actionable_critical = 0
    for vulnerability in all_findings:
        severity = str(vulnerability.get("Severity", "UNKNOWN")).upper()
        by_severity[severity] = by_severity.get(severity, 0) + 1
        if severity == "CRITICAL" and vulnerability.get("FixedVersion"):
            actionable_critical += 1

    severity_summary = ", ".join(
        f"{severity}={by_severity.get(severity, 0)}"
        for severity in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
    )
    summary = (
        f"Trivy {TRIVY_VERSION} completed vulnerability scanning.\n"
        f"Findings: {severity_summary}.\n"
        f"Fixable CRITICAL findings: {actionable_critical}.\n"
        "All severities and unfixed findings are recorded in trivy-report.json.\n"
    )
    (report_dir / "trivy-summary.txt").write_text(summary, encoding="utf-8")
    return actionable_critical


def main() -> int:
    args = parse_args()
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "trivy-report.json").unlink(missing_ok=True)
    (args.report_dir / "trivy-summary.txt").write_text(
        "Image vulnerability scan has not completed successfully.\n", encoding="utf-8")
    if sys.platform != "linux":
        raise ScanError("The pinned Trivy archive supports Linux CI runners only")
    try:
        image = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", args.image],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ScanError("Unable to inspect the locally built image") from error
    image_id = image.stdout.strip()
    if image.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ScanError("The requested image is not present in the local Docker daemon")

    with tempfile.TemporaryDirectory(prefix="omarchy-trivy-") as temporary:
        binary = download_trivy(Path(temporary))
        try:
            completed = subprocess.run(
                [
                    str(binary),
                    "image",
                    "--quiet",
                    "--image-src",
                    "docker",
                    "--timeout",
                    "10m",
                    "--scanners",
                    "vuln",
                    "--format",
                    "json",
                    image_id,
                ],
                capture_output=True,
                check=False,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=660,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ScanError("Unable to execute the verified Trivy binary") from error

    if completed.returncode != 0:
        raise ScanError(f"Trivy image scan failed with exit code {completed.returncode}")

    try:
        raw_report = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ScanError("Trivy returned invalid JSON") from error
    if not isinstance(raw_report, dict):
        raise ScanError("Trivy returned an unexpected JSON report")

    actionable_critical = write_reports(args.report_dir, raw_report)
    if actionable_critical:
        print(
            f"Trivy found {actionable_critical} fixable CRITICAL vulnerability finding(s); "
            "see the safe report artifact.",
            file=sys.stderr,
        )
        return 1

    print("Trivy completed; see the safe report artifact for all findings.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ScanError as error:
        print(f"Image vulnerability scan failed: {error}", file=sys.stderr)
        raise SystemExit(2)
