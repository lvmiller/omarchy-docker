from pathlib import Path
import sys
import tempfile
import unittest

from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import config
from settings import ConfigError, public_endpoint, secret_line, size, validate_settings
from state import StateError
from graphics import require_adapter, validate_graphics


class EndpointTests(unittest.TestCase):
    def test_ipv6_origin_matches_browser_canonicalization(self):
        endpoint = public_endpoint("FD00:0:0:0:0:0:0:1", "08006")
        self.assertEqual(endpoint["PUBLIC_ORIGIN"], "https://[fd00::1]:8006")
        self.assertEqual(endpoint["TLS_HOST"], "fd00::1")

    def test_default_https_port_is_not_part_of_origin(self):
        self.assertEqual(public_endpoint("Omarchy.Example", "00443")["PUBLIC_ORIGIN"],
                         "https://omarchy.example")

    def test_ipv4_origin_keeps_nondefault_public_port(self):
        self.assertEqual(public_endpoint("192.168.2.253", "18008")["PUBLIC_ORIGIN"],
                         "https://192.168.2.253:18008")

    def test_unusable_or_injected_endpoints_are_rejected(self):
        for host, port in (("0.0.0.0", "8006"), ("::", "8006"), ("ff02::1", "8006"),
                           ("fe80::1%eth0", "8006"), ("https://example.org", "8006"),
                           ("example.org\nadmin off", "8006"), ("example.org", "0"),
                           ("example.org", "65536")):
            with self.subTest(host=host, port=port), self.assertRaises(ConfigError):
                public_endpoint(host, port)


class PasswordFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "password"

    def test_exact_utf8_password_survives_terminal_crlf(self):
        password = ' leading:colon Ω $`"\\ trailing '
        self.path.write_bytes((password + "\r\n").encode())
        self.assertEqual(secret_line(self.path), password)

    def test_ambiguous_multiline_empty_and_invalid_utf8_are_rejected(self):
        for value in (b"", b"\n", b"first\nsecond", b"secret\n\n", b"secret\r", b"nul\x00", b"\xff"):
            with self.subTest(value=value):
                self.path.write_bytes(value)
                with self.assertRaises(ConfigError):
                    secret_line(self.path)

    def test_byte_limit_applies_after_removing_one_line_ending(self):
        for password in ("a" * 255, "a" * 256, "é" * 128, "é" * 127 + "a", " "):
            for ending in ("", "\n", "\r\n"):
                with self.subTest(length=len(password.encode()), ending=ending):
                    self.path.write_bytes((password + ending).encode())
                    self.assertEqual(secret_line(self.path), password)
        for password in ("a" * 257, "é" * 128 + "a", "\ufeffsecret", "sec\ufeffret"):
            self.path.write_bytes(password.encode())
            with self.assertRaises(ConfigError):
                secret_line(self.path)

    def test_errors_label_credentials_without_disclosing_them(self):
        self.path.write_bytes(b"private\nprivate")
        for label in ("Guest password", "Web password"):
            with self.assertRaises(ConfigError) as raised:
                secret_line(self.path, label)
            self.assertIn(label, str(raised.exception))
            self.assertNotIn("private", str(raised.exception))


class SharedSettingsTests(unittest.TestCase):
    def test_allowlist_defaults_and_normalization(self):
        value = validate_settings({"TLS_HOST": "Example.ORG", "DISK_SIZE": " 64 GB", "DEVICE": "/dev/sda"})
        self.assertEqual(value["PUBLIC_ORIGIN"], "https://example.org:8006")
        self.assertEqual(value["DISK_SIZE"], "64G")
        self.assertEqual(value["DISK_BYTES"], 64 * 1024**3)
        self.assertEqual(value["USERNAME"], "omarchy")
        self.assertNotIn("DEVICE", value)
        self.assertEqual(size("half", ram=True), ("half", None))

    def test_invalid_identity_resource_and_timezone_boundaries(self):
        for key, value in (("USERNAME", "root"), ("USERNAME", "UPPER"), ("USERNAME", "a" * 33),
                           ("WEB_USERNAME", "user:pass"), ("CPU_CORES", "0"), ("KVM", "yes"),
                           ("GPU", "yes"), ("KEYBOARD", "us\n"), ("DISK_SIZE", "2G"),
                           ("RAM_SIZE", "0"), ("TZ", "../UTC")):
            with self.subTest(key=key), self.assertRaises(ConfigError):
                validate_settings({"TLS_HOST": "localhost", key: value})
        self.assertEqual(validate_settings({"TLS_HOST": "localhost", "TZ": "Host/Unavailable"},
                                           check_timezone=False)["TZ"], "Host/Unavailable")
        self.assertFalse(issubclass(ConfigError, StateError))


class PrepareCredentialTests(unittest.TestCase):
    def test_invalid_password_precedes_any_persistent_write(self):
        for phase, label in ((None, "Web password"), ("download", "Guest password"), ("ready", "Web password")):
            with self.subTest(phase=phase), patch.dict(config.os.environ, {"TLS_HOST": "localhost"}, clear=True), \
                    patch.object(config.Path, "is_dir", return_value=True), \
                    patch.object(config, "read_state", return_value=None if phase is None else {"phase": phase}), \
                    patch.object(config, "restart_action"), \
                    patch.object(config, "secret_line", side_effect=ConfigError(label) if label == "Web password" else ["web", ConfigError(label)]), \
                    patch.object(config.tempfile, "TemporaryFile") as temporary, \
                    patch.object(config, "atomic_json") as atomic:
                with self.assertRaisesRegex(ConfigError, label):
                    config.prepare()
                temporary.assert_not_called()
                atomic.assert_not_called()

    def test_ready_preflight_never_reads_guest_password(self):
        with patch.dict(config.os.environ, {"TLS_HOST": "localhost"}, clear=True), \
                patch.object(config.Path, "is_dir", return_value=True), \
                patch.object(config, "read_state", return_value={"phase": "ready"}), \
                patch.object(config, "restart_action"), \
                patch.object(config, "secret_line", return_value="web") as secret, \
                patch.object(config.tempfile, "TemporaryFile", side_effect=OSError):
            with self.assertRaises(StateError):
                config.prepare()
            secret.assert_called_once_with("/run/secrets/web_password", "Web password")

    def test_runtime_alias_rejection_precedes_storage_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            alias = Path(directory) / "disk1.qcow2"
            alias.symlink_to(Path(directory) / "missing")
            with patch.dict(config.os.environ, {"TLS_HOST": "localhost"}, clear=True), \
                    patch.object(config.Path, "is_dir", return_value=True), \
                    patch.object(config, "read_state", return_value=None), \
                    patch("state.RUNTIME_ROOT", Path(directory)), \
                    patch.object(config.tempfile, "TemporaryFile") as temporary, \
                    patch.object(config, "atomic_json") as atomic:
                with self.assertRaises(StateError):
                    config.prepare()
                temporary.assert_not_called()
                atomic.assert_not_called()

    def test_disk_command_rejects_alias_before_qemu_at_each_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "disk2.qcow2").touch()
            for phase in (None, "download", "ready"):
                with self.subTest(phase=phase), patch("state.RUNTIME_ROOT", Path(directory)), \
                        patch.object(config.Path, "read_text", return_value='{"DISK_BYTES": 68719476736}'), \
                        patch.object(config, "read_state", return_value=None if phase is None else {"phase": phase}), \
                        patch.object(config.subprocess, "check_output") as qemu:
                    with self.assertRaises(StateError):
                        config.assert_disk()
                    qemu.assert_not_called()


class ManagedCapacityTests(unittest.TestCase):
    def test_growth_is_allowed_but_shrink_and_backing_are_rejected(self):
        for capacity, backing, rejected in ((63, False, False), (64, False, False),
                                            (65, False, True), (64, True, True)):
            info = {"virtual-size": capacity * 1024**3}
            if backing:
                info["backing-filename"] = "external.qcow2"
            with self.subTest(capacity=capacity, backing=backing), \
                    patch.object(config.Path, "read_text", return_value='{"DISK_BYTES": 68719476736}'), \
                    patch.object(config, "read_state"), patch.object(config, "restart_action", return_value="boot"), \
                    patch.object(config.subprocess, "check_output", return_value=config.json.dumps(info)):
                if rejected:
                    with self.assertRaises(StateError):
                        config.assert_disk()
                else:
                    config.assert_disk()


class GraphicsValidationTests(unittest.TestCase):
    def test_unintended_adapter_is_rejected_after_successful_rendering(self):
        # Mesa's substring selector can fall back to another physical adapter.
        with self.assertRaises(StateError):
            require_adapter({"success": True, "gl_renderer": "D3D12 (Intel Graphics)"}, "Radeon")

    def test_adapter_match_is_case_insensitive(self):
        renderer = "D3D12 (AMD Radeon(TM) Graphics)"
        self.assertEqual(require_adapter({"success": True, "gl_renderer": renderer}, "radeon"), renderer)

    def test_failed_or_malformed_probe_cannot_enable_hardware(self):
        for result in ([], {}, {"success": False, "gl_renderer": "D3D12 (AMD Radeon)"},
                       {"success": "false", "gl_renderer": "D3D12 (AMD Radeon)"}):
            with self.subTest(result=result), self.assertRaises(StateError):
                require_adapter(result, "Radeon")

    def test_windows_backend_cannot_silently_run_as_software(self):
        with self.assertRaises(StateError):
            validate_graphics({"GPU_BACKEND": "wsl-d3d12", "GPU": "N"})


if __name__ == "__main__":
    unittest.main()
