import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STANDARD_IMAGE = "registry.invalid/omarchy:standard-test"
WSL_IMAGE = "registry.invalid/omarchy:wsl-gpu-test"


@unittest.skipUnless(shutil.which("docker"), "Docker Compose is not installed")
class ComposeProfileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        for name in ("compose.yml", "compose.kvm.yml", "compose.gpu.yml",
                     "compose.wsl-gpu.yml", "compose.build.yml"):
            shutil.copy2(ROOT / name, self.project / name)
        # Service env_file must use this guest account rather than the Windows
        # USERNAME inherited by Compose itself.
        (self.project / ".env").write_text("USERNAME=guest-account\n", encoding="utf-8")
        self.empty_env = self.project / "compose.env"
        self.empty_env.touch()

    def resolve(self, *files, build_target="final"):
        environment = os.environ.copy()
        for name in ("COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "COMPOSE_PATH_SEPARATOR"):
            environment.pop(name, None)
        environment.update({
            "TLS_HOST": "compose.invalid",
            "OMARCHY_IMAGE": STANDARD_IMAGE,
            "OMARCHY_WSL_GPU_IMAGE": WSL_IMAGE,
            "OMARCHY_BUILD_TARGET": build_target,
            "USERNAME": "windows-account",
        })
        command = ["docker", "compose", "--env-file", str(self.empty_env)]
        for name in files:
            command.extend(("-f", name))
        command.extend(("config", "--format", "json"))
        result = subprocess.run(command, cwd=self.project, env=environment, text=True,
                                capture_output=True, check=True)
        return json.loads(result.stdout)["services"]["omarchy"]

    def test_image_only_normal_profiles_resolve_explicit_images(self):
        for files in (("compose.yml",), ("compose.yml", "compose.kvm.yml"),
                      ("compose.yml", "compose.kvm.yml", "compose.gpu.yml"),
                      ("compose.yml", "compose.kvm.yml", "compose.wsl-gpu.yml")):
            with self.subTest(files=files):
                service = self.resolve(*files)
                self.assertNotIn("build", service)
                self.assertEqual(service["image"], WSL_IMAGE if "compose.wsl-gpu.yml" in files else STANDARD_IMAGE)
                self.assertEqual(service["environment"]["USERNAME"], "guest-account")
        wsl = self.resolve("compose.yml", "compose.kvm.yml", "compose.wsl-gpu.yml")
        self.assertEqual(wsl["environment"]["KVM"], "Y")
        self.assertEqual(wsl["environment"]["GPU_BACKEND"], "wsl-d3d12")
        self.assertTrue(any(device["source"] == "/dev/kvm" and device["target"] == "/dev/kvm"
                            for device in wsl["devices"]))
        self.assertTrue(any(device["source"] == "/dev/dxg" and device["target"] == "/dev/dxg"
                            for device in wsl["devices"]))

    def test_developer_build_overlay_resolves_standard_and_wsl_targets(self):
        standard = self.resolve("compose.yml", "compose.build.yml")
        self.assertEqual(standard["image"], STANDARD_IMAGE)
        self.assertEqual(standard["build"]["target"], "final")
        self.assertEqual(Path(standard["build"]["context"]).resolve(), self.project)

        wsl = self.resolve("compose.yml", "compose.kvm.yml", "compose.wsl-gpu.yml",
                           "compose.build.yml", build_target="wsl-gpu")
        self.assertEqual(wsl["image"], WSL_IMAGE)
        self.assertEqual(wsl["build"]["target"], "wsl-gpu")
        self.assertEqual(Path(wsl["build"]["context"]).resolve(), self.project)


if __name__ == "__main__":
    unittest.main()
