"""Native Windows regression tests for the PowerShell setup entrypoint."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "setup.ps1"
PUBLIC_FILES = (
    ".env.example",
    "compose.yml",
    "compose.kvm.yml",
    "compose.gpu.yml",
    "compose.wsl-gpu.yml",
    "compose.build.yml",
)
_REQUESTED_SHELL = os.environ.get("OMARCHY_TEST_POWERSHELL")
POWERSHELL = (shutil.which(_REQUESTED_SHELL) if _REQUESTED_SHELL
              else shutil.which("powershell") or shutil.which("pwsh"))
if os.name == "nt" and _REQUESTED_SHELL and not POWERSHELL:
    raise RuntimeError(f"Required test shell is unavailable: {_REQUESTED_SHELL}")


@unittest.skipUnless(os.name == "nt" and POWERSHELL, "requires native Windows PowerShell")
class WindowsSetupEntrypointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="omarchy setup ")
        self.addCleanup(temporary.cleanup)
        self.temporary = Path(temporary.name)
        self.project = self.temporary / "Project With Spaces"
        self.project.mkdir()
        for name in PUBLIC_FILES:
            shutil.copy2(ROOT / name, self.project / name)
        self.shims = self.temporary / "interpreter shims"
        self.shims.mkdir()
        self.log = self.temporary / "interpreter-runs.log"

    def environment(self):
        environment = os.environ.copy()
        environment["PATH"] = str(self.shims) + os.pathsep + environment["PATH"]
        environment["SETUP_RUN_LOG"] = str(self.log)
        environment["SETUP_TEST_PYTHON"] = sys.executable
        for key in tuple(environment):
            if key.startswith(("COMPOSE_", "OMARCHY_")) or key in {
                "CPU_CORES", "RAM_SIZE", "DISK_SIZE", "KVM", "GPU", "GPU_BACKEND",
                "GPU_ADAPTER", "RENDERNODE", "USERNAME", "WEB_USERNAME",
                "TLS_HOST", "HTTPS_PORT", "TZ", "KEYBOARD",
            }:
                environment.pop(key, None)
        return environment

    def shim(self, name, body):
        path = self.shims / f"{name}.cmd"
        path.write_text("@echo off\r\n" + body + "\r\n", encoding="ascii")
        return path

    def usable_py_shim(self):
        (self.shims / "py.ps1").write_text(
            "$PSNativeCommandUseErrorActionPreference = $false\n"
            "Add-Content -LiteralPath $env:SETUP_RUN_LOG -Encoding UTF8 -Value ($args -join ' ')\n"
            "$forwarded = @($args | Select-Object -Skip 1)\n"
            "& $env:SETUP_TEST_PYTHON @forwarded\n"
            "exit $LASTEXITCODE\n",
            encoding="utf-8",
        )

    def broken_python3_alias(self):
        self.shim("python3", "echo %*>>\"%SETUP_RUN_LOG%\"\r\n"
                  "echo Python was not found 1>&2\r\nexit /b 49")

    def run_setup(self, *arguments, environment=None):
        return subprocess.run(
            [
                POWERSHELL,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(SETUP),
                "--project-dir",
                str(self.project),
                *arguments,
            ],
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=environment or self.environment(),
        )

    def setup_invocations(self):
        if not self.log.exists():
            return []
        return [line for line in self.log.read_text(encoding="utf-8-sig").splitlines() if "setup.py" in line]

    def assert_private_acl(self, path):
        identity = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        sid = next(csv.reader(identity.stdout.splitlines()))[-1]
        script = (
            "$ErrorActionPreference = 'Stop'; "
            "$acl = Get-Acl -LiteralPath $env:SETUP_ACL_PATH; "
            "$rules = @($acl.GetAccessRules($true, $true, "
            "[System.Security.Principal.SecurityIdentifier]) | ForEach-Object { "
            "@{sid=$_.IdentityReference.Value; rights=[int]$_.FileSystemRights; "
            "allow=($_.AccessControlType -eq 'Allow'); inherited=$_.IsInherited} }); "
            "@{protected=$acl.AreAccessRulesProtected; rules=$rules} | ConvertTo-Json -Depth 4"
        )
        # A PowerShell Core parent can export incompatible module search paths
        # into Windows PowerShell. Let the selected engine initialize its own.
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() != "PSMODULEPATH"}
        environment["SETUP_ACL_PATH"] = str(path)
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            check=False, capture_output=True, text=True, encoding="utf-8",
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        acl = json.loads(result.stdout)
        self.assertTrue(acl["protected"], acl)
        self.assertTrue(any(rule["sid"] == sid and rule["allow"] and
                            rule["rights"] & 2032127 == 2032127 for rule in acl["rules"]), acl)
        self.assertTrue(all(not rule["inherited"] for rule in acl["rules"]), acl)

    def test_broken_python3_alias_falls_back_to_py_for_init_in_path_with_spaces(self):
        self.broken_python3_alias()
        self.usable_py_shim()
        first = self.run_setup("init", "--profile", "tcg", "--tls-host", "desktop.example",
                               "--image", "fixture:latest")
        self.assertEqual(first.returncode, 0, first.stderr)
        environment = self.project / ".env"
        environment.write_bytes(environment.read_bytes() + b"PRIVATE_OVERRIDE=keep-this\n")
        paths = [environment, self.project / "secrets/guest_password", self.project / "secrets/web_password"]
        before = [path.read_bytes() for path in paths]
        second = self.run_setup("init", "--profile", "tcg", "--tls-host", "desktop.example",
                                "--image", "fixture:latest")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual(len(self.setup_invocations()), 2)
        self.assert_private_acl(self.project / "secrets/guest_password")
        self.assert_private_acl(self.project / "secrets/web_password")

    def test_application_failure_runs_once_and_preserves_exit_status(self):
        self.broken_python3_alias()
        self.usable_py_shim()
        cases = (
            (("init", "--profile", "tcg", "--tls-host", "not/a-host", "--image", "fixture:latest"), 1),
            (("init", "--profile", "tcg", "--unknown-option"), 2),
        )
        for arguments, expected in cases:
            with self.subTest(exit_status=expected):
                before = len(self.setup_invocations())
                result = self.run_setup(*arguments)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(len(self.setup_invocations()), before + 1)
                for name in (".env", "shared", "secrets"):
                    self.assertFalse((self.project / name).exists())

    def test_no_usable_python_does_not_create_deployment_inputs(self):
        self.broken_python3_alias()
        self.shim("py", "exit /b 9009")
        result = self.run_setup("init", "--profile", "tcg", "--tls-host", "desktop.example",
                                "--image", "fixture:latest")
        self.assertEqual(result.returncode, 127, result.stderr)
        for name in (".env", "shared", "secrets"):
            self.assertFalse((self.project / name).exists())
