import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest
import time

ROOT = Path(__file__).resolve().parents[1]
PROVISION = ROOT / "guest" / "provision.sh"


@unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "requires bash and jq")
class PackageReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / "bootstrap"
        (self.base / "guest").mkdir(parents=True)
        (self.base / "payload").mkdir()
        (self.base / "versions.json").write_text(json.dumps({
            "selkies": {"sha256": hashlib.sha256(b"selkies").hexdigest()},
            "v4l2loopback": {
                "commit": "pinned-commit",
                "sha256": "pinned-source-sha",
                "package_version": "0.15.4.omarchy1-1",
                "module_version": "0.15.4-omarchy1",
            },
        }))
        (self.base / "payload/selkies.pkg.tar.zst").write_bytes(b"selkies")
        (self.base / "payload/camera.pkg.tar.zst").write_bytes(b"camera")
        self.manifest = self.base / "payload/camera-manifest.json"
        self.write_manifest()
        self.marker = self.root / "marker"
        self.marker.mkdir()
        self.modules = self.root / "modules/6.12.1-omarchy"
        self.modules.mkdir(parents=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls"
        self.write_fake_commands()

    def write_manifest(self):
        self.manifest.write_text(json.dumps({
            "sha256": hashlib.sha256((self.base / "payload/camera.pkg.tar.zst").read_bytes()).hexdigest(),
            "identity": {"name": "v4l2loopback-omarchy-dkms", "version": "0.15.4.omarchy1-1"},
            "module_version": "0.15.4-omarchy1",
            "source": {"commit": "pinned-commit", "sha256": "pinned-source-sha"},
        }))

    def command(self, name, content):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + content)
        path.chmod(0o755)

    def write_fake_commands(self):
        self.command("omarchy", 'echo omarchy >> "$OMARCHY_TEST_LOG"\n[[ ${OMARCHY_TEST_FAIL_UPDATE:-0} != 1 ]]\n')
        self.command("pacman", textwrap.dedent("""\
            echo "pacman $*" >> "$OMARCHY_TEST_LOG"
            if [[ $1 == -Qlq ]]; then
              printf '/usr/lib/modules/6.12.1-omarchy/vmlinuz\\n'
              exit 0
            fi
            if [[ $1 == -S ]]; then touch "$OMARCHY_TEST_INSTALLED"; exit 0; fi
            if [[ $1 == -U ]]; then exit 0; fi
            if [[ $1 == -Q ]]; then
              [[ ${OMARCHY_TEST_FAIL_QUERY:-} != "$2" ]] || exit 1
              [[ ${OMARCHY_TEST_MISSING:-} != "$2" || -e ${OMARCHY_TEST_INSTALLED:-/nonexistent} ]] || exit 1
              case "$2" in
                v4l2loopback-omarchy-dkms) printf '%s\\n' 'v4l2loopback-omarchy-dkms 0.15.4.omarchy1-1' ;;
                *) printf '%s 1.0-1\\n' "$2" ;;
              esac
              exit 0
            fi
            exit 1
        """))
        self.command("chown", ":\n")
        self.command("modinfo", "printf '%s\\n' '0.15.4-omarchy1'\n")
        self.command("python3", 'echo python3 >> "$OMARCHY_TEST_LOG"\n')

    def ensure(self, *, fail_update=False, fail_query=None, missing=None):
        harness = self.root / "ensure.sh"
        harness.write_text(textwrap.dedent(f"""\
            #!/usr/bin/env bash
            set -Eeuo pipefail
            source {PROVISION.as_posix()!r}
            base={self.base.as_posix()!r}
            marker={self.marker.as_posix()!r}
            package_receipt="$marker/packages-receipt.json"
            camera_manifest="$base/payload/camera-manifest.json"
            camera_package="$base/payload/camera.pkg.tar.zst"
            modules_dir={(self.root / "modules").as_posix()!r}
            ensure_package_block
        """))
        harness.chmod(0o755)
        environment = {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
                       "OMARCHY_TEST_LOG": str(self.log),
                       "OMARCHY_TEST_INSTALLED": str(self.root / "installed")}
        if fail_update:
            environment["OMARCHY_TEST_FAIL_UPDATE"] = "1"
        if fail_query:
            environment["OMARCHY_TEST_FAIL_QUERY"] = fail_query
        if missing:
            environment["OMARCHY_TEST_MISSING"] = missing
        return subprocess.run(["bash", str(harness)], text=True, capture_output=True, env=environment)

    def update_calls(self):
        return self.log.read_text().splitlines().count("omarchy") if self.log.exists() else 0

    def test_later_configuration_retry_reuses_complete_package_receipt(self):
        self.assertEqual(self.ensure().returncode, 0)
        self.assertTrue((self.marker / "packages-receipt.json").exists())
        self.assertEqual(self.ensure().returncode, 0)
        self.assertEqual(self.update_calls(), 1)

    def test_package_failure_cannot_leave_a_receipt(self):
        receipt = self.marker / "packages-receipt.json"
        receipt.write_text("stale")
        self.assertNotEqual(self.ensure(fail_update=True).returncode, 0)
        self.assertFalse(receipt.exists())

    def test_failed_required_package_query_cannot_create_receipt(self):
        self.assertNotEqual(self.ensure(fail_query="v4l-utils").returncode, 0)
        self.assertFalse((self.marker / "packages-receipt.json").exists())

    def test_changed_camera_policy_invalidates_receipt(self):
        self.assertEqual(self.ensure().returncode, 0)
        versions = json.loads((self.base / "versions.json").read_text())
        versions["v4l2loopback"]["commit"] = "changed-pin"
        (self.base / "versions.json").write_text(json.dumps(versions))
        manifest = json.loads(self.manifest.read_text())
        manifest["source"]["commit"] = "changed-pin"
        self.manifest.write_text(json.dumps(manifest))
        self.assertEqual(self.ensure().returncode, 0)
        self.assertEqual(self.update_calls(), 2)

    def test_missing_required_package_invalidates_receipt(self):
        self.assertEqual(self.ensure().returncode, 0)
        (self.root / "installed").unlink()
        self.assertEqual(self.ensure(missing="v4l-utils").returncode, 0)
        self.assertEqual(self.update_calls(), 2)


SSH_LIBRARY = ROOT / "src" / "ssh.sh"


@unittest.skipUnless(
    shutil.which("bash") and shutil.which("timeout") and shutil.which("python3") and Path("/proc").is_dir(),
    "requires bash, timeout, python3, and /proc",
)
class SessionReadinessDeadlineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def command(self, name, content):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + content)
        path.chmod(0o755)

    def run_harness(self, command, *, timeout, environment=None):
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"}
        if environment:
            env.update(environment)
        return subprocess.run(
            ["bash", "-ceu", f"source {SSH_LIBRARY.as_posix()!r}\nUSERNAME=tester\n{command}"],
            text=True,
            capture_output=True,
            env=env,
            timeout=timeout,
        )

    def assert_process_reaped(self, pid):
        deadline = time.monotonic() + 3
        state = None
        while time.monotonic() < deadline:
            try:
                state = Path(f"/proc/{pid}/stat").read_text().split()[2]
            except FileNotFoundError:
                return
            time.sleep(0.05)
        self.fail(f"remote child {pid} was not reaped (state {state!r})")

    def test_term_resistant_remote_session_command_is_killed_before_deadline(self):
        child_pid = self.root / "remote-child.pid"
        self.command("ssh", textwrap.dedent("""\
            while [[ $1 != *@127.0.0.1 ]]; do shift; done
            shift
            [[ $1 == timeout ]]
            shift
            remote_timeout=("$@")
            last=$((${#remote_timeout[@]} - 1))
            unset "remote_timeout[$last]"
            exec timeout "${remote_timeout[@]}" python3 -c '
import os
import signal
import time

signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open(os.environ["OMARCHY_TEST_CHILD_PID"], "w") as output:
    output.write(str(os.getpid()))
time.sleep(30)
'
        """))
        for budget, watchdog, upper_bound in ((12, 5, 4), (28, 22, 22)):
            with self.subTest(budget=budget):
                started = time.monotonic()
                result = self.run_harness(
                    f"check_session {budget}",
                    timeout=watchdog,
                    environment={"OMARCHY_TEST_CHILD_PID": str(child_pid)},
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertLess(time.monotonic() - started, upper_bound)
                self.assert_process_reaped(int(child_pid.read_text()))

    def test_final_budget_does_not_start_an_unreapable_remote_probe(self):
        launched = self.root / "ssh-launched"
        self.command("ssh", 'printf launched > "$OMARCHY_TEST_SSH_LAUNCHED"\n')
        result = self.run_harness(
            "check_session 11",
            timeout=2,
            environment={"OMARCHY_TEST_SSH_LAUNCHED": str(launched)},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(launched.exists())

    def test_failed_session_probe_retries_then_runs_ready_check(self):
        attempts = self.root / "attempts"
        ready = self.root / "ready"
        self.command("ssh", textwrap.dedent("""\
            attempts=0
            [[ ! -f $OMARCHY_TEST_ATTEMPTS ]] || attempts=$(cat "$OMARCHY_TEST_ATTEMPTS")
            printf '%s\\n' "$((attempts + 1))" > "$OMARCHY_TEST_ATTEMPTS"
            (( attempts > 0 ))
        """))
        self.command("desktop-ready", 'printf ready > "$OMARCHY_TEST_READY"\n')
        result = self.run_harness(
            "wait_for_session_readiness 18 desktop-ready",
            timeout=20,
            environment={
                "OMARCHY_TEST_ATTEMPTS": str(attempts),
                "OMARCHY_TEST_READY": str(ready),
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(attempts.read_text(), "2\n")
        self.assertEqual(ready.read_text(), "ready")


if __name__ == "__main__":
    unittest.main()
