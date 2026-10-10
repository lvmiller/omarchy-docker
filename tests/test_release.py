import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "source"
        self.output = Path(directory.name) / "release"
        self.root.mkdir()
        for name in release.REQUIRED_FILES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture\n", encoding="utf-8")
        self.versions = {"iso": {"version": "4.0.4", "sha256": "c" * 64}}
        (self.root / "versions.json").write_text(json.dumps(self.versions), encoding="utf-8")
        self.base = {
            "name": "source-checkout",
            "services": {"omarchy": {
                "image": "omarchy-docker:local", "build": {"context": "."},
                "env_file": [{"path": ".env", "required": False, "format": "raw"}],
                "environment": {"TLS_HOST": "${TLS_HOST:?Set TLS_HOST}", "KVM": "N"},
                "volumes": [{"type": "volume", "source": "omarchy-storage", "target": "/storage"}],
            }},
            "volumes": {"omarchy-storage": {}},
            "secrets": {"web_password": {"file": "./secrets/web_password"}},
        }
        self.wsl = {"name": "source-checkout", "services": {"omarchy": {
            "image": "omarchy-docker:wsl-gpu", "build": {"context": ".", "target": "wsl-gpu"},
            "environment": {"GPU": "Y", "GPU_BACKEND": "wsl-d3d12", "GPU_ADAPTER": "${GPU_ADAPTER:-Radeon}"},
            "devices": [{"source": "/dev/dxg", "target": "/dev/dxg", "permissions": "rwm"}],
        }}}
        self.args = {
            "root": self.root, "output": self.output, "repository": "Example/Omarchy-Docker",
            "version": "v0.1.0-setup.1", "revision": "d" * 40,
            "standard_digest": "sha256:" + "a" * 64, "wsl_digest": "sha256:" + "b" * 64,
            "base_config": self.base, "wsl_config": self.wsl,
        }

    def assemble(self, **changes):
        return release.assemble(**dict(self.args, **changes))

    def test_real_input_digests_and_source_metadata_are_preserved(self):
        lock = self.assemble()
        self.assertEqual(lock["schema_version"], 1)
        self.assertEqual(lock["source"], {"repository": "https://github.com/Example/Omarchy-Docker", "revision": "d" * 40})
        self.assertEqual(lock["dependencies"], self.versions)
        self.assertEqual(lock["images"]["standard"]["reference"], "ghcr.io/example/omarchy-docker@sha256:" + "a" * 64)
        self.assertEqual(lock["images"]["wsl_gpu"]["reference"], "ghcr.io/example/omarchy-docker-wsl-gpu@sha256:" + "b" * 64)
        self.assertEqual(lock["images"]["standard"]["platforms"], ["linux/amd64", "linux/arm64"])
        self.assertEqual(lock["images"]["standard"]["target"], "final")
        self.assertEqual(lock["images"]["wsl_gpu"]["platforms"], ["linux/amd64"])
        self.assertEqual(lock["images"]["wsl_gpu"]["target"], "wsl-gpu")

    def test_image_only_compose_preserves_settings_and_overlay_semantics(self):
        before = copy.deepcopy((self.base, self.wsl))
        lock = self.assemble()
        for filename, variant, variable, original in (
                ("compose.yml", "standard", "OMARCHY_IMAGE", self.base),
                ("compose.wsl-gpu.yml", "wsl_gpu", "OMARCHY_WSL_GPU_IMAGE", self.wsl)):
            result = json.loads((self.output / filename).read_text(encoding="utf-8"))
            self.assertNotIn("name", result)
            service = result["services"]["omarchy"]
            self.assertNotIn("build", service)
            self.assertEqual(service["image"], "${" + variable + ":-" + lock["images"][variant]["reference"] + "}")
            self.assertEqual(service["pull_policy"], "always")
            self.assertEqual(service["environment"], original["services"]["omarchy"]["environment"])
        wsl = json.loads((self.output / "compose.wsl-gpu.yml").read_text(encoding="utf-8"))
        self.assertNotIn("secrets", wsl)
        self.assertNotIn("env_file", wsl["services"]["omarchy"])
        self.assertEqual((self.base, self.wsl), before)

    def test_bundle_is_self_contained_and_checksums_match(self):
        (self.root / "compose.iso-cache.yml").write_text("services: {}\n", encoding="utf-8")
        # Untracked settings and credential material must never be swept in.
        (self.root / ".env").write_text("PRIVATE=do-not-copy", encoding="utf-8")
        (self.root / "unrelated.txt").write_text("do-not-copy", encoding="utf-8")
        lock = self.assemble()
        with zipfile.ZipFile(self.output / "omarchy-docker-v0.1.0-setup.1.zip") as archive:
            names = set(archive.namelist())
            self.assertTrue(set(release.REQUIRED_FILES).issubset(names))
            self.assertTrue({"release.json", "compose.yml", "compose.wsl-gpu.yml", "compose.iso-cache.yml", "SHA256SUMS"}.issubset(names))
            self.assertNotIn(".env", names)
            self.assertNotIn("unrelated.txt", names)
            for line in archive.read("SHA256SUMS").decode().splitlines():
                digest, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
            for name, digest in lock["artifacts"].items():
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)

    def test_missing_helpers_abort_before_output(self):
        (self.root / "src/setup_session.py").unlink()
        with self.assertRaisesRegex(ValueError, "setup_session.py"):
            self.assemble()
        self.assertFalse(self.output.exists())

    def test_invalid_identity_or_missing_digest_cannot_publish(self):
        for change in ({"version": "latest"}, {"version": "v1.2.3;echo bad"},
                       {"revision": "main"}, {"repository": "../other/repo"},
                       {"standard_digest": ""}, {"wsl_digest": "sha256:not-a-digest"},
                       {"standard_digest": "a" * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.assemble(**change)
        self.assertFalse(self.output.exists())

    def test_merged_wsl_input_is_not_mistaken_for_an_overlay(self):
        with self.assertRaisesRegex(ValueError, "standalone overlay"):
            self.assemble(wsl_config=self.base)
        self.assertFalse(self.output.exists())

    def test_unexpected_service_or_overlay_build_is_rejected(self):
        extra = copy.deepcopy(self.base)
        extra["services"]["sidecar"] = {"build": "."}
        with self.assertRaisesRegex(ValueError, "exactly"):
            self.assemble(base_config=extra)
        (self.root / "compose.gpu.yml").write_text("services:\n  omarchy:\n    build: .\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "build fallback"):
            self.assemble()
        self.assertFalse(self.output.exists())

    def test_nonempty_output_is_never_overwritten(self):
        self.output.mkdir()
        protected = self.output / "user-data"
        protected.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "empty"):
            self.assemble()
        self.assertEqual(protected.read_bytes(), b"keep")


class ExtractedReleaseComposeTests(unittest.TestCase):
    """Exercise the real bundled CLI and Compose parser without starting guests."""

    def setUp(self):
        if not shutil.which("docker"):
            self.skipTest("Docker Compose is not installed")
        try:
            available = subprocess.run(
                ["docker", "compose", "version"], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest("Docker Compose is unavailable")
        if available.returncode:
            self.skipTest("Docker Compose is unavailable")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.root = Path(__file__).resolve().parents[1]
        # Host image/profile variables must not override the disposable .env.
        template = (self.root / ".env.example").read_text(encoding="utf-8")
        template_keys = {line.split("=", 1)[0] for line in template.splitlines()
                         if "=" in line and not line.startswith("#")}
        self.environment = {
            key: value for key, value in os.environ.items()
            if key not in template_keys and not key.startswith(("COMPOSE_", "OMARCHY_"))
        }
        empty_env = self.directory / "empty.env"
        empty_env.touch()
        configs = []
        for filename in ("compose.yml", "compose.wsl-gpu.yml"):
            rendered = self.command([
                "docker", "compose", "--project-directory", str(self.root),
                "--env-file", str(empty_env), "-f", str(self.root / filename),
                "config", "--no-interpolate", "--no-env-resolution",
                "--no-path-resolution", "--no-normalize", "--no-consistency",
                "--format", "json",
            ], self.directory)
            configs.append(json.loads(rendered))
        self.output = self.directory / "assets"
        self.lock = release.assemble(
            self.root, self.output, "Example/Omarchy-Docker", "v0.1.0-setup.1",
            "d" * 40, "sha256:" + "a" * 64, "sha256:" + "b" * 64,
            configs[0], configs[1])

    def command(self, arguments, cwd):
        completed = subprocess.run(
            arguments, cwd=cwd, env=self.environment,
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout

    def test_extracted_setup_image_selection_controls_resolved_compose(self):
        custom_standard = "ghcr.io/example/custom-standard@sha256:" + "e" * 64
        custom_wsl = "ghcr.io/example/custom-wsl@sha256:" + "f" * 64
        cases = (
            ("standard-default", "tcg", [], self.lock["images"]["standard"]["reference"]),
            ("standard-custom", "tcg", ["--image", custom_standard], custom_standard),
            ("wsl-default", "wsl-gpu", [], self.lock["images"]["wsl_gpu"]["reference"]),
            ("wsl-custom", "wsl-gpu",
             ["--image", custom_wsl, "--base-image", custom_standard], custom_wsl),
        )
        for name, profile, image_arguments, expected in cases:
            with self.subTest(case=name):
                project = self.directory / name
                with zipfile.ZipFile(self.output / "omarchy-docker-v0.1.0-setup.1.zip") as archive:
                    archive.extractall(project)
                self.command([
                    sys.executable, str(project / "setup.py"), "init",
                    "--profile", profile, "--tls-host", "release-test.invalid",
                    "--project-name", name, *image_arguments,
                ], project)
                # No -f overrides: consume COMPOSE_FILE and the selected image
                # persisted by the actual extracted setup command.
                rendered = self.command([
                    "docker", "compose", "--env-file", str(project / ".env"),
                    "config", "--format", "json",
                ], project)
                service = json.loads(rendered)["services"]["omarchy"]
                self.assertEqual(service["image"], expected)
                self.assertNotIn("build", service)
                self.assertEqual(service["pull_policy"], "always")
                if name == "wsl-custom":
                    # The required base-image selection also remains effective
                    # when resolving the base separately from the WSL overlay.
                    base = self.command([
                        "docker", "compose", "--env-file", str(project / ".env"),
                        "-f", str(project / "compose.yml"),
                        "config", "--format", "json",
                    ], project)
                    self.assertEqual(
                        json.loads(base)["services"]["omarchy"]["image"],
                        custom_standard)


class PrivatePublicationTests(unittest.TestCase):
    def repo(self, owner="Organization"):
        return {"private": True, "owner": {"type": owner}}

    @patch.object(release, "github_get")
    def test_new_packages_are_allowed_only_before_publication(self, get):
        get.side_effect = [self.repo(), None, None, None, None]
        release.check_private("Org/Project", "token", version="v0.1.0-setup.1")
        self.assertEqual(get.call_args_list[1].args[0], "orgs/org/packages/container/project")
        get.side_effect = [self.repo(), None]
        with self.assertRaisesRegex(ValueError, "not accessible"):
            release.check_private("Org/Project", "token", require_packages=True)

    @patch.object(release, "github_get")
    def test_private_user_packages_are_accepted(self, get):
        get.side_effect = [self.repo("User"), {"visibility": "private"}, {"visibility": "private"}]
        release.check_private("Owner/Project", "token", require_packages=True)
        self.assertEqual(get.call_args_list[1].args[0], "users/owner/packages/container/project")
        self.assertEqual(get.call_args_list[2].args[0], "users/owner/packages/container/project-wsl-gpu")

    @patch.object(release, "github_get")
    def test_public_source_and_nonprivate_packages_abort(self, get):
        for responses in ([{"private": False}], [None],
                          [self.repo(), {"visibility": "public"}],
                          [self.repo(), {"visibility": "internal"}],
                          [self.repo(), {"visibility": "private"}, {"visibility": "public"}]):
            with self.subTest(responses=responses):
                get.side_effect = responses
                with self.assertRaises(ValueError):
                    release.check_private("Org/Project", "token")

    @patch.object(release, "github_get")
    def test_existing_tag_or_release_cannot_be_overwritten(self, get):
        for suffix in ([{"ref": "existing"}], [None, {"tag_name": "existing"}]):
            get.side_effect = [self.repo(), None, None] + suffix
            with self.assertRaisesRegex(ValueError, "already exists"):
                release.check_private("Org/Project", "token", version="v0.1.0-setup.1")

    @patch.object(release.urllib.request, "urlopen")
    def test_api_permission_errors_do_not_masquerade_as_missing_packages(self, urlopen):
        for status in (401, 403, 500):
            with self.subTest(status=status):
                urlopen.side_effect = urllib.error.HTTPError("https://api.github.com/test", status, "error", {}, None)
                with self.assertRaisesRegex(ValueError, f"HTTP {status}"):
                    release.github_get("test", "sensitive-token")
        urlopen.side_effect = urllib.error.HTTPError("https://api.github.com/test", 404, "missing", {}, None)
        self.assertIsNone(release.github_get("test", "sensitive-token"))

    @patch.object(release, "github_get")
    def test_token_is_required_before_any_network_access(self, get):
        with self.assertRaisesRegex(ValueError, "GH_TOKEN"):
            release.check_private("Org/Project", "")
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
