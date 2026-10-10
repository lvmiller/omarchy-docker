import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import setup_session


CERTIFICATE = b"""-----BEGIN CERTIFICATE-----
MIIDKTCCAhGgAwIBAgIUK1PL7HI2SWcyM9yr/hL1KzE0ZXMwDQYJKoZIhvcNAQEL
BQAwJDEiMCAGA1UEAwwZT21hcmNoeSBzZXR1cCBleHBvcnQgdGVzdDAeFw0yNjEw
MTAwNTA3MDlaFw0zNjEwMDcwNTA3MDlaMCQxIjAgBgNVBAMMGU9tYXJjaHkgc2V0
dXAgZXhwb3J0IHRlc3QwggEiMA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIBAQDC
dqJ9RjpGDSWKpDTtGjCMSKRg6mJ6CqARPzogD2lxmDHvwF/6aMdDYfNrflzQoRDp
xg1kCTzE8jBNHubK2PywuwWyYobRvOVW7/SZcnMpnO5OzxP/b90aXGp/NLmWDzKI
XC/5pHUqf5M8soxi2lio+Wqjukcnt2Q53sqjWD3RPYy78a+GbYjjiKuezsozKvf+
WMvPy/xKl3Ka0i3ScpzbekmUGK636KgrSAU4bY6XdfNAdR98mcaYXRTZ/svAFXF4
NO/pU3CMzmHJjd5YCeoOAv4QadqGUG+fRw4+7YkK/7xnP4Rr76TnU4pztusIlDze
hmWQfnVl5nVXpswlmiDDAgMBAAGjUzBRMB0GA1UdDgQWBBSdjlE6uLf48suDcHeU
G+L44mbjPDAfBgNVHSMEGDAWgBSdjlE6uLf48suDcHeUG+L44mbjPDAPBgNVHRMB
Af8EBTADAQH/MA0GCSqGSIb3DQEBCwUAA4IBAQBV3rjUPBVlWuedx6QzzFB8wzuN
TN/iYu3pqHBKYGCnEes3B7EX8Voq1hZKQRW09A8hfUqZOK1eYucrY++CM60gXJZx
mmMvbx+MPJpp9FJ0oKG7CYMFcZW20i0glC+Kz9AE9fU8+/apmGdBBe0xRxrDVKtZ
tgxdOL58hIjJufWdBaOQHbR7UShEhK2PIErj6gHw+SDH5tDuL6429MaBy2hueLNt
oChTMPHJoArl9+vmu2TmQsXnHeVEpy6pl56YzDihdsWvl4jUp9d6Q2n86/mDNaJh
bJ/AS4W6cfBa3n/cQEcHz3ovRyvSsfKLnIoxaI/vV4b2QrlNbcRAhdSerYUM
-----END CERTIFICATE-----
"""


class SessionWaitTests(unittest.TestCase):
    def test_wait_requires_ready_checkpoint_and_container_health(self):
        checkpoints = [("download", "iso-download"), ("configure", "session-config"), ("ready", "ready")]
        notices = []
        with patch.object(setup_session, "_containers", return_value=[{"State": "running", "Health": "healthy"}]), \
             patch.object(setup_session, "_public_status", side_effect=checkpoints), \
             patch.object(setup_session, "_persistent_checkpoint", return_value=("ready", "")), \
             patch.object(setup_session, "_runtime_health") as health:
            setup_session.wait(Path("project"), poll_seconds=0, sleep=lambda _: None, emit=notices.append)
        self.assertEqual(notices, ["Omarchy: download/iso-download", "Omarchy: configure/session-config", "Omarchy: ready/ready"])
        health.assert_not_called()

    def test_public_status_accepts_every_shared_stage(self):
        for phase, stages in setup_session.STATUS_STAGES.items():
            for stage in stages:
                result = SimpleNamespace(returncode=0, stdout=f'{{"phase": "{phase}", "stage": "{stage}"}}')
                with patch.object(setup_session, "_compose", return_value=result):
                    self.assertEqual(setup_session._public_status(Path("project")), (phase, stage))

    def test_public_status_rejects_mismatched_or_unknown_stage(self):
        for stage in ("os-install", "untrusted-log-text"):
            result = SimpleNamespace(returncode=0, stdout=f'{{"phase": "download", "stage": "{stage}"}}')
            with patch.object(setup_session, "_compose", return_value=result):
                with self.assertRaisesRegex(setup_session.SessionError, "invalid installation stage"):
                    setup_session._public_status(Path("project"))

    def test_wait_fails_for_persisted_failure_without_reset_advice(self):
        with patch.object(setup_session, "_containers", return_value=[{"State": "running", "Health": "healthy"}]), \
             patch.object(setup_session, "_public_status", return_value=("failed", None)), \
             patch.object(setup_session, "_persistent_checkpoint", return_value=("configure", "installer failed")):
            with self.assertRaisesRegex(setup_session.SessionError, "persistent failure"):
                setup_session.wait(Path("project"), poll_seconds=0, sleep=lambda _: None)

    def test_wait_treats_failed_health_during_durable_reboot_as_transient(self):
        with patch.object(setup_session, "_containers", return_value=[{"State": "running", "Health": "healthy"}]), \
             patch.object(setup_session, "_public_status", side_effect=[("failed", None), ("ready", "ready")]), \
             patch.object(setup_session, "_persistent_checkpoint", return_value=("ready", "")):
            setup_session.wait(Path("project"), poll_seconds=0, sleep=lambda _: None)

    def test_wait_fails_for_dead_container(self):
        with patch.object(setup_session, "_containers", return_value=[{"State": "dead"}]):
            with self.assertRaisesRegex(setup_session.SessionError, "container is dead"):
                setup_session.wait(Path("project"), poll_seconds=0, sleep=lambda _: None)

    def test_recreated_service_prefers_running_container_over_exited_record(self):
        state, health = setup_session._container_state([
            {"State": "exited", "Health": "unhealthy"},
            {"State": "running", "Health": "healthy"},
        ])
        self.assertEqual((state, health), ("running", "healthy"))

    def test_wait_budget_is_not_reset_after_transient_recreation(self):
        ticks = iter((0, 0, 1, 1, 2, 2))
        with patch.object(setup_session, "_containers", return_value=[]):
            with self.assertRaisesRegex(setup_session.SessionError, "before the deadline"):
                setup_session.wait(Path("project"), timeout=2, poll_seconds=1, clock=lambda: next(ticks), sleep=lambda _: None)


class CertificateExportTests(unittest.TestCase):
    def test_certificate_der_validates_and_fingerprints_public_certificate(self):
        der = setup_session.certificate_der(CERTIFICATE)
        self.assertEqual(hashlib.sha256(der).hexdigest(), "4e541ec4d7005ddd1e833821764934530eda218fe63a18d74792bd1e4752ad99")

    def test_certificate_der_rejects_private_material(self):
        with self.assertRaisesRegex(setup_session.SessionError, "PEM X.509"):
            setup_session.certificate_der(b"-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n")

    def test_certificate_der_rejects_multiple_certificates(self):
        with self.assertRaises(setup_session.SessionError):
            setup_session.certificate_der(CERTIFICATE + CERTIFICATE)

    def test_export_writes_only_public_certificate_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "root.crt"
            args = SimpleNamespace(project_dir=Path("project"), output=output, force=False)
            with patch.object(setup_session, "_certificate_from_container", return_value=CERTIFICATE), \
                 patch.object(setup_session, "_certificate_from_volume") as volume:
                self.assertEqual(setup_session.ca_export(args), 0)
                self.assertEqual(setup_session.ca_export(args), 0)
            volume.assert_not_called()
            self.assertEqual(output.read_bytes(), CERTIFICATE)
            self.assertNotIn(b"PRIVATE KEY", output.read_bytes())

    def test_export_refuses_a_different_existing_certificate_without_force(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "root.crt"
            output.write_bytes(b"different")
            args = SimpleNamespace(project_dir=Path("project"), output=output, force=False)
            with patch.object(setup_session, "_certificate_from_container", return_value=CERTIFICATE):
                with self.assertRaises(setup_session.SessionError):
                    setup_session.ca_export(args)
            self.assertEqual(output.read_bytes(), b"different")
