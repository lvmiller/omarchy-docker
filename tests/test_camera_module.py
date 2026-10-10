import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_module():
    spec = importlib.util.spec_from_file_location(
        "camera_module", ROOT / "guest/reconcile-camera-module.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CameraModuleTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.package = Path(temporary.name) / "camera.pkg.tar.zst"
        self.package.write_bytes(b"verified camera package")
        self.digest = hashlib.sha256(self.package.read_bytes()).hexdigest()

    def result(self, output, returncode=0):
        return Mock(returncode=returncode, stdout=output, stderr="")

    def test_wrong_hash_cannot_query_or_install(self):
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "selected_kernel", return_value="6.12-omarchy"), \
             patch.object(self.module, "query") as query, \
             patch.object(self.module.subprocess, "run") as install:
            with self.assertRaises(ValueError):
                self.module.install(self.package, "0" * 64, "6.12-omarchy")
        query.assert_not_called()
        install.assert_not_called()

    def test_wrong_package_identity_cannot_install(self):
        queries = [self.result("other-package 1.0-1\n")]
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "selected_kernel", return_value="6.12-omarchy"), \
             patch.object(self.module, "query", side_effect=queries), \
             patch.object(self.module.subprocess, "run") as install:
            with self.assertRaises(ValueError):
                self.module.install(self.package, self.digest, "6.12-omarchy")
        install.assert_not_called()

    def test_manifest_identity_mismatch_cannot_query_or_install(self):
        manifest = self.package.with_name("camera-manifest.json")
        manifest.write_text(json.dumps({
            "package": self.package.name,
            "sha256": self.digest,
            "identity": {"name": "untrusted", "version": "1.0-1"},
            "module_version": "0.15.4-omarchy1",
        }))
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "query") as query, \
             patch.object(self.module.subprocess, "run") as install:
            with self.assertRaises(ValueError):
                self.module.install(self.package, self.digest, manifest=manifest)
        query.assert_not_called()
        install.assert_not_called()

    def test_default_kernel_selection_requires_one_existing_module_directory(self):
        listing = self.result(
            "/usr/lib/modules/6.12-a/vmlinuz\n/usr/lib/modules/6.12-b/vmlinuz\n"
        )
        with patch.object(self.module, "query", return_value=listing), \
             patch.object(Path, "is_dir", return_value=True):
            with self.assertRaises(ValueError):
                self.module.installed_kernel()

    def test_matching_installation_does_not_reinstall_or_reboot(self):
        identity = "v4l2loopback-omarchy-dkms 0.15.4.omarchy1-1\n"
        queries = [
            self.result(identity),
            self.result(identity),
            self.result("0.15.4-omarchy1\n"),
        ]
        loaded = Mock(exists=Mock(return_value=True), read_text=Mock(return_value="0.15.4-omarchy1\n"))
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.platform, "release", return_value="6.12-omarchy"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "selected_kernel", return_value="6.12-omarchy"), \
             patch.object(self.module, "query", side_effect=queries), \
             patch.object(self.module, "Path", return_value=loaded), \
             patch.object(self.module.subprocess, "run") as install:
            result = self.module.install(self.package, self.digest, "6.12-omarchy")
        install.assert_not_called()
        self.assertFalse(result["reboot_required"])

    def test_pending_installed_kernel_requires_reboot_even_when_loaded_module_matches(self):
        identity = "v4l2loopback-omarchy-dkms 0.15.4.omarchy1-1\n"
        queries = [
            self.result(identity),
            self.result(identity),
            self.result("0.15.4-omarchy1\n"),
        ]
        loaded = Mock(exists=Mock(return_value=True), read_text=Mock(return_value="0.15.4-omarchy1\n"))
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.platform, "release", return_value="6.11-omarchy"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "selected_kernel", return_value="6.12-omarchy"), \
             patch.object(self.module, "query", side_effect=queries), \
             patch.object(self.module, "Path", return_value=loaded), \
             patch.object(self.module.subprocess, "run") as install:
            result = self.module.install(self.package, self.digest, "6.12-omarchy")
        install.assert_not_called()
        self.assertTrue(result["pending_installed_kernel"])
        self.assertTrue(result["reboot_required"])

    def test_stock_loaded_module_requires_reboot_after_matching_install(self):
        identity = "v4l2loopback-omarchy-dkms 0.15.4.omarchy1-1\n"
        queries = [
            self.result(identity),
            self.result(identity),
            self.result("0.15.4-omarchy1\n"),
        ]
        loaded = Mock(exists=Mock(return_value=True), read_text=Mock(return_value="0.15.4\n"))
        with patch.object(self.module.platform, "system", return_value="Linux"), \
             patch.object(self.module.platform, "release", return_value="6.12-omarchy"), \
             patch.object(self.module.os, "geteuid", return_value=0, create=True), \
             patch.object(self.module, "selected_kernel", return_value="6.12-omarchy"), \
             patch.object(self.module, "query", side_effect=queries), \
             patch.object(self.module, "Path", return_value=loaded), \
             patch.object(self.module.subprocess, "run") as install:
            result = self.module.install(self.package, self.digest, "6.12-omarchy")
        install.assert_not_called()
        self.assertTrue(result["reboot_required"])

    def test_loaded_check_rejects_stale_kernel_or_either_module_mismatch(self):
        loaded_file = self.package.with_name("loaded-module-version")
        expected = "0.15.4-omarchy1"
        cases = (
            ("6.11-omarchy", expected, expected),
            ("6.12-omarchy", "0.15.4", expected),
            ("6.12-omarchy", expected, "0.15.4"),
        )
        for running, loaded, installed in cases:
            with self.subTest(running=running, loaded=loaded, installed=installed):
                loaded_file.write_text(loaded + "\n", encoding="ascii")
                with patch.object(self.module, "installed_kernel", return_value="6.12-omarchy"), \
                     patch.object(self.module.platform, "release", return_value=running), \
                     patch.object(self.module, "Path", return_value=loaded_file), \
                     patch.object(self.module, "query", return_value=self.result(installed + "\n")):
                    with self.assertRaises(ValueError):
                        self.module.check_loaded()


if __name__ == "__main__":
    unittest.main()
