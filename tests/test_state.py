import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from state import (StateError, initialize, promote_installer, read_state, record_failure,
                   restart_action, storage_claim, transition)

ISO = {"version": "4.0.4", "sha256": "a" * 64}


class InstallationStateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = Path(self.directory.name)

    def initialize(self):
        return initialize(self.storage, ISO, "omarchy", "UTC", "us")

    def test_unknown_disk_is_never_adopted_even_when_empty(self):
        (self.storage / "data.qcow2").touch()
        with self.assertRaises(StateError):
            self.initialize()
        self.assertFalse((self.storage / "omarchy/state.json").exists())

    def test_initialized_missing_disk_cannot_be_recreated(self):
        self.initialize()
        transition(self.storage, "install")
        with self.assertRaises(StateError):
            restart_action(self.storage, read_state(self.storage))

    def test_download_retries_only_without_disk(self):
        self.assertEqual(self.initialize(), "create")
        self.assertEqual(self.initialize(), "create")
        (self.storage / "data.qcow2").touch()
        with self.assertRaises(StateError):
            self.initialize()

    def test_second_process_cannot_claim_storage(self):
        source = str(Path(__file__).resolve().parents[1] / "src")
        script = "import sys; sys.path.insert(0, sys.argv[1]); from state import storage_claim;\nwith storage_claim(sys.argv[2]): print('claimed')"
        with storage_claim(self.storage):
            other = subprocess.run([sys.executable, "-c", script, source, str(self.storage)], capture_output=True, text=True)
            self.assertNotEqual(other.returncode, 0)
            self.assertIn("already claimed", other.stderr)
        other = subprocess.run([sys.executable, "-c", script, source, str(self.storage)], capture_output=True, text=True)
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertEqual(other.stdout.strip(), "claimed")

    def test_checksum_failure_cannot_promote_installer(self):
        partial = self.storage / "installer.part"
        final = self.storage / "installer.iso"
        partial.write_bytes(b"corrupt")
        digest = hashlib.sha256(b"verified installer").hexdigest()
        with self.assertRaises(StateError):
            promote_installer(partial, final, digest)
        self.assertFalse(final.exists())
        partial.write_bytes(b"verified installer")
        promote_installer(partial, final, digest)
        self.assertEqual(final.read_bytes(), b"verified installer")
        self.assertFalse(partial.exists())

    def test_interrupted_configure_can_only_boot_existing_disk(self):
        self.initialize()
        (self.storage / "data.qcow2").write_bytes(b"guest data")
        transition(self.storage, "install")
        transition(self.storage, "configure")
        record_failure(self.storage, "configure")
        self.assertEqual(self.initialize(), "boot")
        self.assertEqual((self.storage / "data.qcow2").read_bytes(), b"guest data")
        with self.assertRaises(StateError):
            transition(self.storage, "download")

    def test_failure_preserves_each_resume_checkpoint(self):
        self.initialize()
        for phase in ("download", "install", "configure", "ready"):
            with self.subTest(phase=phase):
                if phase != "download":
                    transition(self.storage, phase)
                record_failure(self.storage, "configure")
                state = read_state(self.storage)
                self.assertEqual(state["phase"], phase)
                self.assertIn("disk preserved", state["error"])
                transition(self.storage, phase)
                self.assertEqual(read_state(self.storage)["error"], "")

    def test_identity_changes_are_rejected(self):
        self.initialize()
        for username, timezone, keyboard in (("other", "UTC", "us"), ("omarchy", "Europe/London", "us"), ("omarchy", "UTC", "gb")):
            with self.subTest(username=username, timezone=timezone, keyboard=keyboard):
                with self.assertRaises(StateError):
                    initialize(self.storage, ISO, username, timezone, keyboard)

    def test_state_cannot_skip_installation(self):
        self.initialize()
        with self.assertRaises(StateError):
            transition(self.storage, "ready")
        self.assertEqual(read_state(self.storage)["phase"], "download")

    def test_unmanaged_boot_fallback_is_rejected(self):
        (self.storage / "start.iso").write_bytes(b"unknown recovery medium")
        with self.assertRaises(StateError):
            self.initialize()


if __name__ == "__main__":
    unittest.main()
