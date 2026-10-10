import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import setup_host


def _docker_compose_available():
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "compose", "version"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(_docker_compose_available(), "Docker Compose CLI is unavailable")
class SetupHostTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        root = Path(__file__).resolve().parents[1]
        for name in (".env.example", "compose.yml", "compose.kvm.yml", "compose.gpu.yml",
                     "compose.wsl-gpu.yml", "compose.build.yml"):
            shutil.copy2(root / name, self.project / name)
        clean = {key: value for key, value in os.environ.items()
                 if key not in setup_host.DEFAULTS and key not in setup_host.COMPOSE_KEYS
                 and not key.startswith("OMARCHY_")}
        environment = mock.patch.dict(os.environ, clean, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def initialize(self, profile="tcg", **options):
        return setup_host.initialize(self.project, profile, tls_host="desktop.example",
                                     image="fixture:latest", **options)

    def test_init_is_idempotent_and_preserves_unknown_configuration_and_secrets(self):
        self.initialize("kvm")
        environment = self.project / ".env"
        environment.write_bytes(environment.read_bytes() + b"PRIVATE_OVERRIDE=keep-this\n")
        paths = [environment, self.project / "secrets/guest_password", self.project / "secrets/web_password"]
        before = [path.read_bytes() for path in paths]
        self.initialize("kvm")
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertNotEqual(before[1], before[2])

    def test_init_retains_private_same_basename_override_when_changing_profile(self):
        private = self.project / "private"
        private.mkdir()
        (private / "compose.yml").write_text("services:\n  omarchy:\n    environment:\n      KEEP_PRIVATE: yes\n")
        self.initialize("kvm", compose_files=["private/compose.yml"])
        self.initialize("gpu")
        resolved = setup_host.model(self.project)
        self.assertEqual(resolved["services"]["omarchy"]["environment"]["KEEP_PRIVATE"], "yes")
        self.assertEqual(resolved["services"]["omarchy"]["environment"]["GPU"], "Y")
        self.assertIn("private/compose.yml", self._env()["COMPOSE_FILE"])

    def test_init_preserves_legacy_top_level_project_name_and_volume(self):
        private = self.project / "identity.yml"
        private.write_text("name: existing-installation\n")
        self.initialize(compose_files=["identity.yml"])
        environment = self.project / ".env"
        environment.write_text("".join(line for line in environment.read_text().splitlines(keepends=True)
                                       if not line.startswith("COMPOSE_PROJECT_NAME=")))
        previous = setup_host.model(self.project)
        self.initialize()
        resolved = setup_host.model(self.project)
        self.assertEqual(resolved["name"], "existing-installation")
        self.assertEqual(resolved["volumes"], previous["volumes"])
        before = environment.read_bytes()
        with self.assertRaises(setup_host.SetupError):
            self.initialize(project_name="another-installation")
        self.assertEqual(environment.read_bytes(), before)

    def test_init_creates_prospective_private_inputs_not_unused_defaults(self):
        private = self.project / "private"
        private.mkdir()
        (private / "compose.yml").write_text(
            "services:\n  omarchy:\n    volumes:\n"
            "      - type: bind\n        source: ./data/shared\n        target: /shared\n"
            "        bind:\n          create_host_path: false\n"
            "secrets:\n  guest_password:\n    file: ./credentials/guest\n"
            "  web_password:\n    file: ./web-auth/password\n")
        unused = self.project / "secrets/guest_password"
        unused.parent.mkdir()
        unused.write_bytes(b"\x00")
        self.initialize(compose_files=["private/compose.yml"])
        self.assertTrue((self.project / "data/shared").is_dir())
        self.assertFalse((self.project / "shared").exists())
        guest = setup_host.secret_line(self.project / "credentials/guest", "Guest")
        web = setup_host.secret_line(self.project / "web-auth/password", "Web")
        self.assertNotEqual(guest, web)
        self.assertEqual(unused.read_bytes(), b"\x00")
        environment = (self.project / ".env").read_bytes()
        self.initialize()
        self.assertEqual((self.project / ".env").read_bytes(), environment)
        self.assertEqual(setup_host.secret_line(self.project / "credentials/guest", "Guest"), guest)
        self.assertEqual(setup_host.secret_line(self.project / "web-auth/password", "Web"), web)

    def test_unresolvable_selection_does_not_fall_back_or_mutate_inputs(self):
        with self.assertRaises(setup_host.SetupError):
            self.initialize(compose_files=["missing-private.yml"])
        for name in (".env", "shared", "secrets"):
            self.assertFalse((self.project / name).exists())

    def test_ready_init_ignores_guest_secret_bytes_and_uses_runtime_identity_defaults(self):
        self.initialize()
        environment = self.project / ".env"
        environment.write_text("".join(line for line in environment.read_text().splitlines(keepends=True)
                                       if not line.startswith("USERNAME=")))
        guest = self.project / "secrets/guest_password"
        guest.write_bytes(b"\xff\x00\n")
        identity = {"username": "omarchy", "timezone": "UTC", "keyboard": "us"}
        with mock.patch.object(setup_host, "_stored_checkpoint", return_value=(True, {"phase": "ready"})), \
             mock.patch.object(setup_host, "_storage_json", return_value=identity):
            self.initialize()
            self.assertEqual(guest.read_bytes(), b"\xff\x00\n")
            diagnostics = []
            self.assertTrue(setup_host._safe_secret(guest, "Guest password", diagnostics, allow_empty=True))
            self.assertFalse(setup_host._safe_secret(guest, "Guest password", [], allow_empty=False))

    def test_installed_identity_conflict_preserves_existing_inputs(self):
        self.initialize()
        paths = [self.project / name for name in (".env", "secrets/guest_password", "secrets/web_password")]
        before = [path.read_bytes() for path in paths]
        with mock.patch.object(setup_host, "_stored_checkpoint", return_value=(True, {"phase": "ready"})), \
             mock.patch.object(setup_host, "_storage_json", return_value={
                 "username": "another-user", "timezone": "UTC", "keyboard": "us"}):
            with self.assertRaises(setup_host.SetupError):
                self.initialize("kvm")
        self.assertEqual([path.read_bytes() for path in paths], before)

    @unittest.skipIf(os.name == "nt", "POSIX mode bits")
    def test_init_preserves_existing_shared_permissions(self):
        self.project.joinpath("shared").mkdir()
        self.project.joinpath("shared").chmod(0o755)
        self.initialize()
        self.assertEqual((self.project / "shared").stat().st_mode & 0o777, 0o755)

    def test_init_requires_tls_host_when_template_placeholder_is_unset(self):
        with self.assertRaises(setup_host.SetupError):
            setup_host.initialize(self.project, "tcg", image="fixture:latest")
        self.assertFalse((self.project / ".env").exists())

    def test_init_requires_an_explicit_image_when_no_release_lock_exists(self):
        with self.assertRaises(setup_host.SetupError):
            setup_host.initialize(self.project, "tcg", tls_host="desktop.example")
        self.assertFalse((self.project / ".env").exists())

    @staticmethod
    def command(arguments, timeout=30):
        if arguments[:3] == ["docker", "compose", "version"]:
            output = "2.30.0"
        elif arguments[:2] == ["docker", "version"]:
            output = json.dumps({"Os": "linux", "Arch": "amd64"})
        elif arguments[:2] == ["docker", "info"]:
            output = json.dumps({"NCPU": 4, "MemTotal": 8 * 1024**3})
        elif arguments[:3] == ["docker", "volume", "inspect"]:
            return subprocess.CompletedProcess(arguments, 1, "", "")
        else:
            output = ""
        return subprocess.CompletedProcess(arguments, 0, output, "")

    def test_doctor_reports_missing_actual_inputs_without_creating_them(self):
        self.initialize()
        config = setup_host.model(self.project)
        with mock.patch.object(setup_host, "model", return_value=config), \
             mock.patch.object(setup_host, "_command", side_effect=self.command), \
             mock.patch.object(setup_host, "_port_free_or_owned"):
            self.assertTrue(setup_host.doctor(self.project)["ok"])
            missing = self.project / "secrets/web_password"
            missing.unlink()
            self.assertFalse(setup_host.doctor(self.project)["ok"])
            self.assertFalse(missing.exists())
            missing.write_text("a-valid-web-secret")
            self.assertTrue(setup_host.doctor(self.project)["ok"])
            (self.project / "shared").rmdir()
            self.assertFalse(setup_host.doctor(self.project)["ok"])
            self.assertFalse((self.project / "shared").exists())

    def test_doctor_does_not_invent_a_required_device_mapping(self):
        self.initialize("kvm")
        config = setup_host.model(self.project)
        with mock.patch.object(setup_host, "model", return_value=config), \
             mock.patch.object(setup_host, "_command", side_effect=self.command), \
             mock.patch.object(setup_host, "_port_free_or_owned"):
            self.assertTrue(setup_host.doctor(self.project)["ok"])
            config["services"]["omarchy"]["devices"] = [
                {"source": "/dev/kvm", "target": "/dev/not-kvm", "permissions": "rwm"}]
            self.assertFalse(setup_host.doctor(self.project)["ok"])

    def test_wsl_release_init_resolves_the_dedicated_image_with_a_standard_base(self):
        standard = "registry.example/omarchy@sha256:" + "1" * 64
        wsl = "registry.example/omarchy-wsl@sha256:" + "2" * 64
        (self.project / "release.json").write_text(json.dumps({"images": {
            "standard": {"reference": standard}, "wsl_gpu": {"reference": wsl},
        }}), encoding="utf-8")
        setup_host.initialize(self.project, "wsl-gpu", tls_host="desktop.example")
        self.assertEqual(setup_host.model(self.project)["services"]["omarchy"]["image"], wsl)

    def test_wsl_image_override_requires_a_real_base_image(self):
        with self.assertRaises(setup_host.SetupError):
            setup_host.initialize(self.project, "wsl-gpu", tls_host="desktop.example", image="fixture:wsl")
        self.assertFalse((self.project / ".env").exists())

    def _env(self):
        return {line.split("=", 1)[0]: line.split("=", 1)[1]
                for line in (self.project / ".env").read_text(encoding="utf-8").splitlines()
                if "=" in line and not line.startswith("#")}


class PublishedPortTests(unittest.TestCase):
    def test_an_existing_container_does_not_hide_an_unrelated_port_collision(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = str(occupied.getsockname()[1])
            service = {"ports": [{"target": 8443, "published": port, "host_ip": "127.0.0.1"}]}
            actual = {"8443/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(int(port) - 1)}]}
            inspect = lambda *args, **kwargs: subprocess.CompletedProcess([], 0, json.dumps(actual), "")
            with mock.patch.object(setup_host, "compose", return_value=subprocess.CompletedProcess([], 0, "owned-id", "")), \
                 mock.patch.object(setup_host, "_command", side_effect=inspect):
                diagnostics = []
                setup_host._port_free_or_owned(Path("."), service, port, diagnostics)
                self.assertEqual([item["level"] for item in diagnostics], ["fail"])
                actual["8443/tcp"][0]["HostPort"] = port
                diagnostics = []
                setup_host._port_free_or_owned(Path("."), service, port, diagnostics)
                self.assertEqual(diagnostics, [])
