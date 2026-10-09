from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from config import public_endpoint, secret_line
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
            with self.subTest(host=host, port=port), self.assertRaises(StateError):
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
                with self.assertRaises(StateError):
                    secret_line(self.path)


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
