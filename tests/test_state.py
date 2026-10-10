import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from unittest.mock import patch
import os
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from state import (StateError, initialize, promote_installer, read_state, record_failure,
                   restart_action, status, storage_claim, transition)

ISO = {"version": "4.0.4", "sha256": "a" * 64}


class InstallationStateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = Path(self.directory.name)
        self.runtime = self.storage / "runtime-root"
        self.runtime.mkdir()
        root = patch("state.RUNTIME_ROOT", self.runtime)
        root.start()
        self.addCleanup(root.stop)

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

    def test_public_status_stages_are_whitelisted_for_their_phase(self):
        stages = {
            "download": ("iso-download", "iso-verification"),
            "install": ("os-install",),
            "configure": ("system-packages", "remoting-packages", "session-config", "reboot",
                          "session-readiness"),
            "ready": ("ready",),
        }
        for phase, values in stages.items():
            for stage in values:
                with self.subTest(phase=phase, stage=stage), patch("state.atomic_json") as write:
                    status(phase, "Progress update.", stage)
                    self.assertEqual(write.call_args.args[1]["stage"], stage)

    def test_public_status_rejects_unknown_or_mismatched_stage(self):
        for phase, stage in (("download", "unknown"), ("download", "ready"),
                             ("failed", "session-readiness")):
            with self.subTest(phase=phase, stage=stage):
                with self.assertRaises(StateError):
                    status(phase, "Progress update.", stage)

    def test_state_cannot_skip_installation(self):
        self.initialize()
        with self.assertRaises(StateError):
            transition(self.storage, "ready")
        self.assertEqual(read_state(self.storage)["phase"], "download")

    def test_unmanaged_boot_fallback_is_rejected(self):
        (self.storage / "start.iso").write_bytes(b"unknown recovery medium")
        with self.assertRaises(StateError):
            self.initialize()

    def test_all_runtime_aliases_reject_each_checkpoint_before_writes(self):
        # Independent inventory from pinned disk.sh, not the implementation's list.
        aliases = ["disk", "data.img", "data.raw", "data.qcow2", "disk.img", "disk.raw",
                   "disk.qcow2", "start.iso", "mount.iso", "drivers.iso", "setup.img", "setup.dmg"]
        for number in range(1, 7):
            aliases += [f"disk{number}", f"dev/disk{number}"]
            aliases += [f"disk{number}.{extension}" for extension in ("img", "raw", "qcow2")]
            if number > 1:
                aliases += [f"data{number}.{extension}" for extension in ("img", "raw", "qcow2")]
                aliases += [f"storage{number}"]
        for phase in (None, "download", "ready"):
            if phase == "download":
                self.initialize()
            elif phase == "ready":
                (self.storage / "data.qcow2").write_bytes(b"managed guest")
                for next_phase in ("install", "configure", "ready"):
                    transition(self.storage, next_phase)
            for alias in aliases:
                with self.subTest(phase=phase, alias=alias):
                    path = self.runtime / alias
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"must not be opened for writing")
                    before = {p.relative_to(self.storage): p.read_bytes()
                              for p in self.storage.rglob("*") if p.is_file()}
                    with self.assertRaises(StateError):
                        self.initialize()
                    with self.assertRaises(StateError):
                        with storage_claim(self.storage):
                            self.fail("Unsafe storage was claimed")
                    after = {p.relative_to(self.storage): p.read_bytes()
                             for p in self.storage.rglob("*") if p.is_file()}
                    self.assertEqual(before, after)
                    path.unlink()

    def test_runtime_symlinks_directories_and_fifo_are_rejected(self):
        path = self.runtime / "disk1.qcow2"
        path.symlink_to(self.runtime / "absent")
        with self.assertRaises(StateError):
            self.initialize()
        path.unlink()
        target = self.runtime / "target"
        target.write_bytes(b"untouched")
        path.symlink_to(target)
        with self.assertRaises(StateError):
            self.initialize()
        self.assertEqual(target.read_bytes(), b"untouched")
        path.unlink()
        path.mkdir()
        with self.assertRaises(StateError):
            self.initialize()
        path.rmdir()
        os.mkfifo(path)
        with self.assertRaises(StateError):
            self.initialize()
        path.unlink()
        self.assertFalse((self.storage / "omarchy").exists())

    def test_managed_primary_special_paths_fail_closed(self):
        disk = self.storage / "data.qcow2"
        disk.symlink_to(self.storage / "missing")
        with self.assertRaises(StateError):
            self.initialize()
        disk.unlink()
        disk.mkdir()
        with self.assertRaises(StateError):
            self.initialize()
        disk.rmdir()
        os.mkfifo(disk)
        with self.assertRaises(StateError):
            self.initialize()
        self.assertFalse((self.storage / "omarchy").exists())

    def test_storage_media_dangling_links_are_rejected_at_all_checkpoints(self):
        for phase in (None, "download", "ready"):
            if phase == "download":
                self.initialize()
            elif phase == "ready":
                (self.storage / "data.qcow2").touch()
                for next_phase in ("install", "configure", "ready"):
                    transition(self.storage, next_phase)
            for alias in ("data.img", "data.raw", "start.iso", "drivers.iso", "setup.img",
                          "windows.setup.img", "setup.dmg", "other.qcow2"):
                with self.subTest(phase=phase, alias=alias):
                    path = self.storage / alias
                    path.symlink_to(self.storage / "missing")
                    with self.assertRaises(StateError):
                        self.initialize()
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
