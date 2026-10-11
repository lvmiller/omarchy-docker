"""Behavior checks for the CI image vulnerability policy and safe artifacts."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools import ci_image_scan


class ImageScanPolicyTests(unittest.TestCase):
    @staticmethod
    def report(vulnerabilities):
        return {
            "SchemaVersion": 2,
            "ArtifactType": "container_image",
            "Metadata": {
                "RepoTags": ["registry.example.invalid/private/image:tag"],
                "ImageConfig": {"Env": ["EXAMPLE_CREDENTIAL=private-value"]},
            },
            "Results": [{"Target": "fixture", "Vulnerabilities": vulnerabilities}],
        }

    def test_only_fixable_critical_findings_block_and_all_findings_are_reported(self):
        vulnerabilities = [
            {"VulnerabilityID": "CVE-2000-0001", "Severity": "CRITICAL", "FixedVersion": "2.0"},
            {"VulnerabilityID": "CVE-2000-0002", "Severity": "CRITICAL", "FixedVersion": ""},
            {"VulnerabilityID": "CVE-2000-0003", "Severity": "HIGH", "FixedVersion": "3.0"},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            report_dir = Path(temporary)
            self.assertEqual(ci_image_scan.write_reports(report_dir, self.report(vulnerabilities)), 1)
            safe_report = json.loads((report_dir / "trivy-report.json").read_text(encoding="utf-8"))
            ids = {
                item["VulnerabilityID"]
                for result in safe_report["Results"]
                for item in result["Vulnerabilities"]
            }
            self.assertEqual(ids, {"CVE-2000-0001", "CVE-2000-0002", "CVE-2000-0003"})
            summary = (report_dir / "trivy-summary.txt").read_text(encoding="utf-8")
            self.assertIn("CRITICAL=2", summary)
            self.assertIn("HIGH=1", summary)
            self.assertIn("Fixable CRITICAL findings: 1", summary)

    def test_report_redacts_image_metadata_without_losing_vulnerability_versions(self):
        vulnerability = {
            "VulnerabilityID": "CVE-2000-0004",
            "Severity": "MEDIUM",
            "InstalledVersion": "1.0",
            "FixedVersion": "1.1",
            "PrimaryURL": "https://security.example.invalid/CVE-2000-0004",
        }
        with tempfile.TemporaryDirectory() as temporary:
            report_dir = Path(temporary)
            ci_image_scan.write_reports(report_dir, self.report([vulnerability]))
            safe_report = json.loads((report_dir / "trivy-report.json").read_text(encoding="utf-8"))
            self.assertEqual(safe_report["Metadata"]["RepoTags"], "<redacted>")
            self.assertEqual(safe_report["Metadata"]["ImageConfig"], "<redacted>")
            safe_vulnerability = safe_report["Results"][0]["Vulnerabilities"][0]
            self.assertEqual(safe_vulnerability["InstalledVersion"], "1.0")
            self.assertEqual(safe_vulnerability["FixedVersion"], "1.1")
            self.assertEqual(safe_vulnerability["PrimaryURL"], vulnerability["PrimaryURL"])

    def test_malformed_scanner_records_are_not_treated_as_clean(self):
        malformed_reports = (
            {"SchemaVersion": 1, "ArtifactType": "container_image", "Results": []},
            {"SchemaVersion": 2, "ArtifactType": "container_image", "Results": {}},
            {"SchemaVersion": 2, "ArtifactType": "container_image", "Results": [None]},
            {"SchemaVersion": 2, "ArtifactType": "container_image", "Results": [{"Vulnerabilities": [None]}]},
        )
        for report in malformed_reports:
            with self.subTest(report=report):
                with tempfile.TemporaryDirectory() as temporary:
                    with self.assertRaises(ci_image_scan.ScanError):
                        ci_image_scan.write_reports(Path(temporary), report)


if __name__ == "__main__":
    unittest.main()
