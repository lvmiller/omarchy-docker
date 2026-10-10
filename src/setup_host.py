"""Safe host-side initialization and read-only Docker preflight checks."""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
from typing import Any, Iterable

from settings import DEFAULTS, ConfigError, secret_line, size, validate_settings


class SetupError(RuntimeError):
    """An operator-facing setup error which must not produce a traceback."""


PROFILE_FILES = {
    "tcg": ("compose.yml",),
    "kvm": ("compose.yml", "compose.kvm.yml"),
    "gpu": ("compose.yml", "compose.kvm.yml", "compose.gpu.yml"),
    "wsl-gpu": ("compose.yml", "compose.kvm.yml", "compose.wsl-gpu.yml"),
}
MANAGED_COMPOSE_FILES = frozenset(name for files in PROFILE_FILES.values() for name in files) | {"compose.build.yml"}
COMPOSE_KEYS = ("COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "COMPOSE_PATH_SEPARATOR")
ENV_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
PROJECT_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*$")
PROBE_OPTIONS = ("--rm", "--pull=never", "--network", "none", "--read-only",
                 "--mount", "type=tmpfs,dst=/storage,tmpfs-size=1048576",
                 "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=16m")


def _project(project: Path) -> Path:
    try:
        return Path(project).resolve(strict=True)
    except OSError as error:
        raise SetupError("Project directory is unavailable.") from error


def _env_path(project: Path) -> Path:
    return project / ".env"


def _read_env(project: Path) -> tuple[dict[str, str], bytes | None]:
    path = _env_path(project)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}, None
    except OSError as error:
        raise SetupError("Cannot inspect .env safely.") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise SetupError(".env must be a regular file, not a symlink or device.")
    try:
        data = path.read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise SetupError(".env must be readable UTF-8 text.") from error
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = ENV_LINE.fullmatch(line)
        if match:
            values[match[1]] = match[2]
    return values, data


def _render_env(original: bytes, updates: dict[str, str]) -> bytes:
    """Replace only named assignments, preserving every unknown line byte-for-byte."""
    text = original.decode("utf-8")
    seen: set[str] = set()
    lines: list[str] = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        match = ENV_LINE.fullmatch(body)
        if match and match[1] in updates:
            lines.append(match[1] + "=" + updates[match[1]] + ending)
            seen.add(match[1])
        else:
            lines.append(line)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines.append("\n")
    for key, value in updates.items():
        if key not in seen:
            lines.append(f"{key}={value}\n")
    return "".join(lines).encode("utf-8")


def _atomic_write_new_or_replace(path: Path, data: bytes, mode: int = 0o600) -> None:
    temporary = path.with_name("." + path.name + ".setup.tmp")
    if temporary.exists() or temporary.is_symlink():
        raise SetupError("Refusing to replace an existing setup temporary file.")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except OSError as error:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise SetupError(f"Cannot write {path.name} safely.") from error


def _private_directory(path: Path, preserve_existing: bool = False) -> None:
    created = False
    try:
        info = path.lstat()
    except FileNotFoundError:
        try:
            if not path.parent.exists():
                _private_directory(path.parent, preserve_existing=True)
            path.mkdir(mode=0o700)
            created = True
        except OSError as error:
            raise SetupError(f"Cannot create {path.name}.") from error
    except OSError as error:
        raise SetupError(f"Cannot inspect {path.name} safely.") from error
    else:
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise SetupError(f"{path.name} must be a directory, not a symlink or device.")
    if preserve_existing and not created:
        return
    if os.name != "nt":
        try:
            path.chmod(0o700)
        except OSError as error:
            raise SetupError(f"Cannot protect {path.name} permissions.") from error
    else:
        _protect_windows(path)


def _protect_windows(path: Path) -> None:
    """Use the actual Windows principal, not the guest's USERNAME setting."""
    try:
        identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"],
                                  capture_output=True, check=True, timeout=15)
        principal = next(csv.reader(identity.stdout.decode(errors="replace").splitlines()))[-1]
        if not re.fullmatch(r"S-\d+(?:-\d+)+", principal):
            raise ValueError("Invalid Windows SID")
        result = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "*" + principal + ":(F)"],
                                text=True, capture_output=True, check=False, timeout=15)
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as error:
        raise SetupError("Cannot determine or apply the current Windows account's private-file ACL.") from error
    if result.returncode:
        raise SetupError("Cannot protect private files with the current-user Windows ACL.")


def _secret(path: Path, label: str, other: str | None = None, allow_empty: bool = False) -> str:
    try:
        info = path.lstat()
    except FileNotFoundError:
        while True:
            value = secrets.token_urlsafe(32)
            if value != other:
                break
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as output:
                output.write(value.encode("utf-8"))
                output.flush()
                os.fsync(output.fileno())
        except OSError as error:
            raise SetupError(f"Cannot create {label.lower()} safely.") from error
        if os.name == "nt":
            _protect_windows(path)
        return value
    except OSError as error:
        raise SetupError(f"Cannot inspect {label.lower()} safely.") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise SetupError(f"{label} must be a regular file, not a symlink or device.")
    if allow_empty:
        return ""
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError as error:
            raise SetupError(f"Cannot protect {label.lower()} permissions.") from error
    else:
        _protect_windows(path)
    try:
        return secret_line(path, label)
    except ConfigError as error:
        raise SetupError(str(error)) from None


def _compose_parts(value: str, separator: str) -> list[str]:
    return [part for part in value.split(separator) if part]


def _is_managed_file(project: Path, part: str) -> bool:
    candidate = Path(part)
    if not candidate.is_absolute():
        candidate = project / candidate
    return candidate.resolve(strict=False) in {(project / name).resolve(strict=False) for name in MANAGED_COMPOSE_FILES}


def _profile_selection(project: Path, profile: str, existing: dict[str, str], extra: Iterable[str], build: bool) -> list[str]:
    separator = existing.get("COMPOSE_PATH_SEPARATOR") or os.pathsep
    private = [part for part in _compose_parts(existing.get("COMPOSE_FILE", ""), separator)
               if not _is_managed_file(project, part)]
    selected = list(PROFILE_FILES[profile])
    if build:
        selected.append("compose.build.yml")
    for part in [*private, *extra]:
        if part not in selected:
            selected.append(part)
    return selected


def _release_images(project: Path) -> dict[str, str]:
    path = project / "release.json"
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        images = json.loads(path.read_text(encoding="utf-8"))["images"]
        return {"standard": images["standard"]["reference"], "wsl_gpu": images["wsl_gpu"]["reference"]}
    except (OSError, ValueError, KeyError, TypeError):
        raise SetupError("release.json has invalid image references.") from None


def _image_updates(project: Path, profile: str, image: str | None, base_image: str | None,
                   build: bool, existing_base: str | None) -> dict[str, str]:
    if profile != "wsl-gpu" and base_image:
        raise SetupError("--base-image is only valid with the wsl-gpu profile.")
    if build and (image or base_image):
        raise SetupError("--image/--base-image and --build cannot be used together.")
    if profile == "wsl-gpu":
        if image:
            updates = {"OMARCHY_WSL_GPU_IMAGE": image}
            if base_image:
                updates["OMARCHY_IMAGE"] = base_image
            elif not existing_base:
                raise SetupError("WSL image selection also requires --base-image or an existing OMARCHY_IMAGE.")
            return updates
        if build:
            return {"OMARCHY_IMAGE": "omarchy-docker:local", "OMARCHY_WSL_GPU_IMAGE": "omarchy-docker:wsl-gpu",
                    "OMARCHY_BUILD_TARGET": "wsl-gpu"}
        release = _release_images(project)
        updates = {"OMARCHY_WSL_GPU_IMAGE": release["wsl_gpu"]} if "wsl_gpu" in release else {}
        if base_image:
            updates["OMARCHY_IMAGE"] = base_image
        elif "standard" in release:
            updates["OMARCHY_IMAGE"] = release["standard"]
        return updates
    if image:
        return {"OMARCHY_IMAGE": image}
    if build:
        return {"OMARCHY_IMAGE": "omarchy-docker:local", "OMARCHY_BUILD_TARGET": "final"}
    release = _release_images(project)
    return {"OMARCHY_IMAGE": release["standard"]} if "standard" in release else {}


def _configured_values(values: dict[str, str], tls_host: str | None) -> dict[str, str]:
    settings = {key: value for key, value in values.items() if value != ""}
    if not settings.get("TLS_HOST"):
        if not tls_host:
            raise SetupError("TLS_HOST is required; pass --tls-host with a reachable DNS name or IP.")
        settings["TLS_HOST"] = tls_host
    if tls_host and settings.get("TLS_HOST") and settings["TLS_HOST"] != tls_host:
        raise SetupError("TLS_HOST already has a different configured value; refusing to change it implicitly.")
    try:
        return validate_settings(settings, check_timezone=os.name != "nt")
    except ConfigError as error:
        raise SetupError(str(error)) from None


def _candidate_model(project: Path, content: bytes, files: list[str]) -> dict[str, Any]:
    """Resolve prospective settings without temporarily replacing the operator's .env."""
    with tempfile.TemporaryDirectory(prefix="omarchy-init-") as temporary:
        directory = Path(temporary)
        _private_directory(directory)
        environment_file = directory / ".env"
        environment_file.write_bytes(content)
        environment = os.environ.copy()
        for key in COMPOSE_KEYS:
            environment.pop(key, None)
        arguments = ["docker", "compose", "--project-directory", str(project),
                     "--env-file", str(environment_file)]
        for name in files:
            arguments += ["-f", name]

        def resolve(command: list[str]) -> dict[str, Any]:
            try:
                result = subprocess.run(command, cwd=project, env=environment,
                                        capture_output=True, text=True, check=True, timeout=60)
                return json.loads(result.stdout)
            except subprocess.CalledProcessError as error:
                raise SetupError((error.stderr or "Cannot resolve the selected Compose files.").strip()) from None
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                raise SetupError("Cannot resolve the selected Compose files with Docker Compose.") from error

        unresolved = resolve([*arguments, "config", "--no-env-resolution", "--format", "json"])
        # --env-file controls interpolation, not a service's env_file. Preserve
        # private env-file order/format while replacing only our .env input.
        service_files = unresolved.get("services", {}).get("omarchy", {}).get("env_file", [])
        for entry in service_files:
            if isinstance(entry, dict) and Path(entry["path"]).resolve() == _env_path(project).resolve():
                entry["path"] = str(environment_file)
        override = directory / "environment.yml"
        override.write_text("services:\n  omarchy:\n    env_file: !override " +
                            json.dumps(service_files) + "\n", encoding="utf-8")
        return resolve([*arguments, "-f", str(override), "config", "--format", "json"])


def initialize(project: Path, profile: str, tls_host: str | None = None, project_name: str | None = None,
               image: str | None = None, base_image: str | None = None, build: bool = False,
               compose_files: Iterable[str] = ()) -> dict[str, Any]:
    """Initialize only missing private inputs; an existing instance is never reset."""
    project = _project(project)
    if profile not in PROFILE_FILES:
        raise SetupError("Choose one supported deployment profile.")
    values, original = _read_env(project)
    existing_environment = original is not None
    if original is None:
        template = project / ".env.example"
        try:
            original = template.read_bytes()
            template_text = original.decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise SetupError("Cannot initialize .env from .env.example.") from error
        values = {match[1]: match[2] for line in template_text.splitlines()
                  if (match := ENV_LINE.fullmatch(line))}
    config = _configured_values(values, tls_host)
    existing_name = values.get("COMPOSE_PROJECT_NAME")
    separator = values.get("COMPOSE_PATH_SEPARATOR") or os.pathsep
    selected = _profile_selection(project, profile, values, compose_files, build)
    updates = {"COMPOSE_PATH_SEPARATOR": separator, "COMPOSE_FILE": separator.join(selected)}
    if not values.get("TLS_HOST"):
        updates["TLS_HOST"] = config["TLS_HOST"]
    updates.update({key: config[key] for key in DEFAULTS if key in values and not values[key] and key != "TLS_HOST"})
    image_updates = _image_updates(project, profile, image, base_image, build, values.get("OMARCHY_IMAGE"))
    if not image and not base_image and not build:
        image_updates = {key: value for key, value in image_updates.items() if not values.get(key)}
    required_images = ("OMARCHY_IMAGE", "OMARCHY_WSL_GPU_IMAGE") if profile == "wsl-gpu" else ("OMARCHY_IMAGE",)
    if any(not (values.get(key) or image_updates.get(key)) for key in required_images):
        raise SetupError("No release image reference is available; pass --image with --base-image or select --build explicitly.")
    updates.update(image_updates)
    if existing_environment:
        current_files = _compose_parts(values.get("COMPOSE_FILE", "compose.yml"), separator)
        current_updates = {key: value for key, value in updates.items() if key not in COMPOSE_KEYS}
        current = _candidate_model(project, _render_env(original, current_updates), current_files)
        existing_name = current.get("name")
    if project_name and existing_name and existing_name != project_name:
        raise SetupError("COMPOSE_PROJECT_NAME already selects another persistent deployment; refusing to change it.")
    if project_name or existing_name:
        updates["COMPOSE_PROJECT_NAME"] = project_name or existing_name
    rendered = _render_env(original, updates)
    prospective = _candidate_model(project, rendered, selected)
    chosen_name = prospective.get("name")
    if not isinstance(chosen_name, str) or not PROJECT_NAME.fullmatch(chosen_name):
        raise SetupError("COMPOSE_PROJECT_NAME must use lowercase letters, digits, underscores, or hyphens.")
    updates["COMPOSE_PROJECT_NAME"] = chosen_name
    rendered = _render_env(original, updates)
    environment = _service_environment(prospective)
    try:
        validate_settings(environment, check_timezone=os.name != "nt")
    except ConfigError as error:
        raise SetupError(str(error)) from None
    inputs = _resolved_inputs(prospective, environment)
    ready, checkpoint = _stored_checkpoint(prospective, inputs["storage"], _service_image(prospective))
    _validate_existing_identity(prospective, checkpoint)
    selected_shared = _bind_source(inputs["shared"])
    if selected_shared is None and _resolved_mount(prospective, inputs["shared"], "/probe") is None:
        raise SetupError("The selected /shared mount must be a bind directory or an existing named volume.")
    selected_secrets = inputs["secrets"]
    if any(path is None for path in selected_secrets.values()):
        raise SetupError("The selected guest and web credentials must map to regular host secret files.")
    # All selection and identity checks precede durable host-input mutation.
    if selected_shared is not None:
        _private_directory(selected_shared, preserve_existing=True)
    for directory in {path.parent for path in selected_secrets.values()}:
        _private_directory(directory, preserve_existing=True)
    guest = _secret(selected_secrets["guest"], "Guest password", allow_empty=ready)
    _secret(selected_secrets["web"], "Web password", guest)
    if rendered != original or not existing_environment:
        _atomic_write_new_or_replace(_env_path(project), rendered)
    return {"project": str(project), "profile": profile, "compose_files": selected, "project_name": chosen_name}


def _compose_environment(project: Path) -> dict[str, str]:
    values, _ = _read_env(project)
    environment = os.environ.copy()
    # A setup-selected profile takes precedence in helpers even if this Python process inherited another profile.
    environment.update({key: values[key] for key in COMPOSE_KEYS if key in values})
    return environment


def compose(project: Path, *arguments: str, timeout: int = 60, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run Docker Compose against the persisted project selection and capture text output."""
    project = _project(project)
    try:
        return subprocess.run(["docker", "compose", *arguments], cwd=project, env=_compose_environment(project),
                              text=True, capture_output=True, timeout=timeout, check=check)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SetupError("Docker Compose could not be executed; start Docker and verify Docker Compose v2.") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "Docker Compose failed.").strip()
        raise SetupError(detail) from None


def model(project: Path) -> dict[str, Any]:
    result = compose(project, "config", "--format", "json")
    try:
        return json.loads(result.stdout)
    except ValueError as error:
        raise SetupError("Docker Compose returned an invalid resolved configuration.") from error


def _diagnostic(level: str, message: str, **data: Any) -> dict[str, Any]:
    return {"level": level, "message": message, **data}


def _command(arguments: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(arguments, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _version_at_least(value: str, wanted: tuple[int, int]) -> bool:
    found = re.search(r"(\d+)\.(\d+)", value)
    return bool(found and (int(found[1]), int(found[2])) >= wanted)


def _service_environment(config: dict[str, Any]) -> dict[str, str]:
    try:
        environment = config["services"]["omarchy"].get("environment", {})
    except (KeyError, TypeError):
        return {}
    if isinstance(environment, dict):
        return {str(key): str(value) for key, value in environment.items() if value is not None}
    values: dict[str, str] = {}
    if isinstance(environment, list):
        for entry in environment:
            if isinstance(entry, str) and "=" in entry:
                key, value = entry.split("=", 1)
                values[key] = value
    return values


def _service_image(config: dict[str, Any]) -> str | None:
    try:
        image = config["services"]["omarchy"].get("image")
    except (KeyError, TypeError):
        return None
    return image if isinstance(image, str) and image else None


def _resolved_inputs(config: dict[str, Any], environment: dict[str, str]) -> dict[str, Any]:
    """Resolve host inputs from the rendered Compose model, never from defaults."""
    service = config.get("services", {}).get("omarchy", {})
    inputs: dict[str, Any] = {"shared": None, "storage": None, "secrets": {}}
    for mount in service.get("volumes", []) if isinstance(service, dict) else []:
        if not isinstance(mount, dict) or not isinstance(mount.get("target"), str):
            continue
        if mount["target"] == "/shared":
            inputs["shared"] = mount
        elif mount["target"] == "/storage":
            inputs["storage"] = mount
    secret_targets: dict[str, str] = {}
    for item in service.get("secrets", []) if isinstance(service, dict) else []:
        if isinstance(item, str):
            secret_targets["/run/secrets/" + item] = item
        elif isinstance(item, dict) and isinstance(item.get("source"), str):
            target = str(item.get("target") or item["source"])
            secret_targets[target if target.startswith("/") else "/run/secrets/" + target] = item["source"]
    definitions = config.get("secrets", {}) if isinstance(config.get("secrets"), dict) else {}
    for label, variable in (("guest", "PASSWORD_FILE"), ("web", "WEB_PASSWORD_FILE")):
        source = secret_targets.get(environment.get(variable, ""))
        definition = definitions.get(source, {}) if source else {}
        path = definition.get("file") if isinstance(definition, dict) else None
        inputs["secrets"][label] = Path(path) if isinstance(path, str) else None
    return inputs


def _bind_source(mount: Any) -> Path | None:
    if not isinstance(mount, dict) or mount.get("type") != "bind" or not isinstance(mount.get("source"), str):
        return None
    return Path(mount["source"])


def _safe_existing_directory(path: Path, label: str, diagnostics: list[dict[str, Any]]) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        diagnostics.append(_diagnostic("fail", f"{label} is missing."))
        return False
    except OSError:
        diagnostics.append(_diagnostic("fail", f"{label} cannot be inspected."))
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        diagnostics.append(_diagnostic("fail", f"{label} must be a real directory, not a symlink or device."))
        return False
    return True


def _safe_secret(path: Path, label: str, diagnostics: list[dict[str, Any]], allow_empty: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        diagnostics.append(_diagnostic("fail", f"{label} is missing."))
        return False
    except OSError:
        diagnostics.append(_diagnostic("fail", f"{label} cannot be inspected."))
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        diagnostics.append(_diagnostic("fail", f"{label} must be a regular file, not a symlink or device."))
        return False
    if allow_empty:
        return True
    try:
        secret_line(path, label.removesuffix(" file"))
    except (ConfigError, OSError):
        diagnostics.append(_diagnostic("fail", f"{label} violates the password file contract."))
        return False
    return True


def _resolved_mount(config: dict[str, Any], mount: Any, target: str) -> str | None:
    if not isinstance(mount, dict) or not isinstance(mount.get("source"), str):
        return None
    if mount.get("type") == "bind":
        return f"type=bind,src={mount['source']},dst={target},readonly"
    if mount.get("type") != "volume":
        return None
    definition = config.get("volumes", {}).get(mount["source"], {})
    name = definition.get("name", mount["source"]) if isinstance(definition, dict) else mount["source"]
    inspected = _command(["docker", "volume", "inspect", str(name)])
    if inspected is None or inspected.returncode:
        return None
    return f"type=volume,src={name},dst={target},readonly"


def _storage_mount(config: dict[str, Any], storage: Any) -> str | None:
    return _resolved_mount(config, storage, "/storage")


def _storage_json(config: dict[str, Any], storage: Any, image: str | None, name: str) -> dict[str, Any] | None:
    mount = _storage_mount(config, storage)
    if not mount:
        return None
    if not image:
        raise SetupError("A local runtime image is required to inspect existing storage safely.")
    code = (
        "import json,sys; from pathlib import Path; from state import read_state; "
        "p=Path('/storage/omarchy')/sys.argv[1]; "
        "value=read_state('/storage') if sys.argv[1]=='state.json' else "
        "(json.loads(p.read_text()) if p.exists() else None); print(json.dumps(value))"
    )
    result = _command(["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
                       "--entrypoint", "python3", "--workdir", "/opt/omarchy/src",
                       "--mount", mount, image, "-c", code, name])
    if result is None or result.returncode:
        raise SetupError("Selected storage metadata is inaccessible or invalid; ensure the runtime image is local and inspect storage without resetting it.")
    try:
        value = json.loads(result.stdout)
    except ValueError:
        raise SetupError("Selected storage metadata is not valid JSON.") from None
    if value is not None and not isinstance(value, dict):
        raise SetupError("Selected storage metadata is not a JSON object.")
    return value


def _stored_checkpoint(config: dict[str, Any], storage: Any, image: str | None) -> tuple[bool, dict[str, Any] | None]:
    state = _storage_json(config, storage, image, "state.json")
    if state is None:
        return False, None
    return state.get("phase") == "ready", state


def _storage_free_bytes(config: dict[str, Any], storage: Any, image: str | None) -> int | None:
    mount = _storage_mount(config, storage)
    if not mount or not image:
        return None
    result = _command(["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
                       "--entrypoint", "/bin/df", "--mount", mount, image, "-Pk", "/storage"])
    if result is None or result.returncode:
        return None
    fields = result.stdout.splitlines()[-1].split() if result.stdout.splitlines() else []
    try:
        return int(fields[3]) * 1024
    except (IndexError, ValueError):
        return None


def _validate_existing_identity(config: dict[str, Any], state: dict[str, Any] | None) -> None:
    environment = _service_environment(config)
    inputs = _resolved_inputs(config, environment)
    if state is None:
        return
    identity = _storage_json(config, inputs["storage"], _service_image(config), "identity.json")
    normalized = validate_settings(environment, check_timezone=False)
    expected = {"username": normalized["USERNAME"], "timezone": normalized["TZ"], "keyboard": normalized["KEYBOARD"]}
    if identity != expected:
        raise SetupError("Installed identity is missing, corrupt, or differs from resolved settings.")


def _daemon_bind_probe(path: Path, image: str | None, label: str, diagnostics: list[dict[str, Any]]) -> None:
    if not image:
        diagnostics.append(_diagnostic("fail", f"Cannot verify daemon access to {label}: resolved image is absent."))
        return
    result = _command(["docker", "run", *PROBE_OPTIONS, "--entrypoint", "/bin/true", "--mount",
                       f"type=bind,src={path},dst=/probe,readonly", image])
    if result is None or result.returncode:
        diagnostics.append(_diagnostic("fail", f"Docker daemon cannot verify bind access to {label}; ensure the path is Docker-accessible and the selected image is locally available/authenticated."))


def _daemon_mount_probe(mount: str | None, image: str | None, label: str, diagnostics: list[dict[str, Any]]) -> bool:
    if not mount or not image:
        diagnostics.append(_diagnostic("fail", f"Docker daemon cannot verify resolved {label}."))
        return False
    result = _command(["docker", "run", *PROBE_OPTIONS,
                       "--entrypoint", "/bin/test", "--mount", mount, image, "-d", "/probe"])
    if result is None or result.returncode:
        diagnostics.append(_diagnostic("fail", f"Docker daemon cannot verify resolved {label}."))
        return False
    return True


def _device_options(service: dict[str, Any], required: str) -> list[str]:
    for mapping in service.get("devices", []):
        if isinstance(mapping, str):
            parts = mapping.split(":")
            source, target = parts[0], parts[1] if len(parts) > 1 else parts[0]
            permissions = parts[2] if len(parts) > 2 else "rwm"
        elif isinstance(mapping, dict):
            source, target = mapping.get("source"), mapping.get("target")
            permissions = mapping.get("permissions", "rwm")
        else:
            continue
        if isinstance(source, str) and isinstance(target, str) and (
                required == target or required.startswith(target.rstrip("/") + "/")):
            return ["--device", f"{source}:{target}:{permissions}"]
    raise SetupError(f"The resolved service does not grant the required device {required}.")


def _kvm_probe(service: dict[str, Any], image: str | None, diagnostics: list[dict[str, Any]]) -> None:
    if not image:
        diagnostics.append(_diagnostic("fail", "KVM profile has no resolved image for an ioctl probe."))
        return
    code = "import fcntl,os,sys; f=os.open('/dev/kvm',os.O_RDWR); v=fcntl.ioctl(f,0xAE00,0); os.close(f); sys.exit(v!=12)"
    result = _command(["docker", "run", *PROBE_OPTIONS, "--entrypoint", "python3",
                       *_device_options(service, "/dev/kvm"), image, "-c", code])
    if result is None or result.returncode:
        diagnostics.append(_diagnostic("fail", "KVM=Y requires Docker-visible /dev/kvm with KVM_GET_API_VERSION=12; no TCG fallback."))


def _graphics_probe(config: dict[str, Any], environment: dict[str, str], image: str | None,
                    diagnostics: list[dict[str, Any]]) -> None:
    if environment.get("GPU") != "Y" or not image:
        return
    command = "from graphics import validate_graphics; import os; validate_graphics(os.environ)"
    arguments = ["docker", "run", *PROBE_OPTIONS, "--entrypoint", "python3",
                 "--workdir", "/opt/omarchy/src"]
    service = config["services"]["omarchy"]
    if environment.get("GPU_BACKEND") == "wsl-d3d12":
        arguments += _device_options(service, "/dev/dxg")
        library = next((mount for mount in service.get("volumes", [])
                        if mount.get("target") == "/usr/lib/wsl"), None)
        mount = _resolved_mount(config, library, "/usr/lib/wsl")
        if mount is None:
            raise SetupError("The resolved WSL graphics service must mount its driver libraries at /usr/lib/wsl.")
        arguments += ["--mount", mount]
    else:
        arguments += _device_options(service, environment.get("RENDERNODE", ""))
    for key in ("GPU", "GPU_BACKEND", "KVM", "RENDERNODE", "GPU_ADAPTER"):
        if key in environment:
            arguments += ["-e", f"{key}={environment[key]}"]
    arguments += [image, "-c", command]
    result = _command(arguments, timeout=45)
    if result is None or result.returncode:
        diagnostics.append(_diagnostic("fail", "Configured graphics access failed the runtime graphics validator; no software fallback is selected."))


def _timezone_probe(environment: dict[str, str], image: str | None, diagnostics: list[dict[str, Any]]) -> None:
    if os.name != "nt" or not image:
        return
    code = "from settings import validate_settings; import os; validate_settings(dict(os.environ))"
    arguments = ["docker", "run", *PROBE_OPTIONS, "--entrypoint", "python3", "--workdir", "/opt/omarchy/src"]
    for key, value in environment.items():
        arguments += ["-e", f"{key}={value}"]
    result = _command([*arguments, image, "-c", code])
    if result is None or result.returncode:
        diagnostics.append(_diagnostic("fail", "TZ is not installed in the Linux runtime image."))


def _port_free_or_owned(project: Path, service: dict[str, Any], port: str,
                        diagnostics: list[dict[str, Any]]) -> None:
    bindings = [binding for binding in service.get("ports", [])
                if str(binding.get("target")) == "8443" and binding.get("protocol", "tcp") == "tcp"]
    if not bindings:
        diagnostics.append(_diagnostic("fail", "The resolved service does not publish its HTTPS endpoint."))
        return
    own = compose(project, "ps", "-q", "omarchy", check=False).stdout.split()
    owned: set[tuple[str, str]] = set()
    if own:
        inspected = _command(["docker", "inspect", "--format", "{{json .NetworkSettings.Ports}}", *own])
        if inspected is not None and inspected.returncode == 0:
            try:
                for line in inspected.stdout.splitlines():
                    for binding in (json.loads(line) or {}).get("8443/tcp") or []:
                        owned.add((binding["HostIp"], binding["HostPort"]))
            except (KeyError, TypeError, ValueError):
                raise SetupError("Cannot inspect the current HTTPS port bindings.") from None
    for binding in bindings:
        published = str(binding.get("published", ""))
        if published != port:
            diagnostics.append(_diagnostic("fail", "The resolved published HTTPS port differs from HTTPS_PORT."))
            continue
        address = binding.get("host_ip") or "0.0.0.0"
        probe = socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((address, int(published)))
        except OSError:
            if (address, published) not in owned:
                diagnostics.append(_diagnostic("fail", f"HTTPS endpoint {address}:{published} is already in use by another process or container."))
        finally:
            probe.close()


def doctor(project: Path) -> dict[str, Any]:
    """Read-only operator diagnostics; it never initializes inputs or creates volumes."""
    project = _project(project)
    diagnostics: list[dict[str, Any]] = []
    server: dict[str, Any] = {}
    if sys.version_info < (3, 10):
        diagnostics.append(_diagnostic("fail", "Python 3.10 or newer is required."))
    docker = _command(["docker", "compose", "version", "--format", "json"])
    if docker is None or docker.returncode or not _version_at_least((docker.stdout or docker.stderr), (2, 30)):
        diagnostics.append(_diagnostic("fail", "Docker Compose v2.30 or newer is required."))
    daemon = _command(["docker", "version", "--format", "{{json .Server}}"])
    if daemon is None or daemon.returncode:
        diagnostics.append(_diagnostic("fail", "Docker daemon is unavailable; start Docker and retry."))
    else:
        try:
            server = json.loads(daemon.stdout)
        except ValueError:
            diagnostics.append(_diagnostic("fail", "Docker daemon returned invalid server information."))
        if str(server.get("Os", "")).lower() != "linux":
            diagnostics.append(_diagnostic("fail", "Docker must use a Linux daemon."))
    try:
        config = model(project)
    except SetupError as error:
        diagnostics.append(_diagnostic("fail", str(error)))
        return {"ok": False, "diagnostics": diagnostics, "model": None}
    values, _ = _read_env(project)
    inherited = {key: os.environ[key] for key in COMPOSE_KEYS if key in os.environ and os.environ[key] != values.get(key)}
    if inherited:
        diagnostics.append(_diagnostic("warn", "Inherited Compose selection differs from persisted selection; plain Docker Compose may use the inherited value.", overrides=inherited))
    environment = _service_environment(config)
    try:
        service = config["services"]["omarchy"]
    except (KeyError, TypeError):
        service = {}
        diagnostics.append(_diagnostic("fail", "Resolved Compose model has no omarchy service."))
    selection = _compose_parts(values.get("COMPOSE_FILE", ""), values.get("COMPOSE_PATH_SEPARATOR") or os.pathsep)
    if service.get("build") and "compose.build.yml" not in [Path(part).name for part in selection]:
        diagnostics.append(_diagnostic("fail", "Resolved normal deployment includes a build definition; select --build explicitly."))
    try:
        validate_settings(environment, check_timezone=os.name != "nt")
    except ConfigError as error:
        diagnostics.append(_diagnostic("fail", str(error)))
    if environment.get("KVM") == "Y" and str(server.get("Arch", server.get("Architecture", ""))).lower() not in {"amd64", "x86_64"}:
        diagnostics.append(_diagnostic("fail", "KVM profiles require an x86-64 Linux Docker daemon."))
    image = _service_image(config)
    if image:
        available = _command(["docker", "image", "inspect", image])
        if available is None or available.returncode:
            diagnostics.append(_diagnostic("fail", "Selected image is not available locally; authenticate to its registry and pull it, or explicitly build the selected source image. Storage, mount, device, and runtime-timezone checks were not run."))
            return {"ok": False, "diagnostics": diagnostics, "model": config}
    else:
        diagnostics.append(_diagnostic("fail", "Resolved Compose model has no image; normal deployment must not build implicitly."))
        return {"ok": False, "diagnostics": diagnostics, "model": config}
    inputs = _resolved_inputs(config, environment)
    shared_mount = _resolved_mount(config, inputs["shared"], "/probe")
    shared_path = _bind_source(inputs["shared"])
    if shared_path is not None:
        shared_dir = _safe_existing_directory(shared_path, "resolved shared directory", diagnostics)
    elif isinstance(inputs["shared"], dict) and inputs["shared"].get("type") == "volume":
        shared_dir = _daemon_mount_probe(shared_mount, image, "shared volume", diagnostics)
    else:
        diagnostics.append(_diagnostic("fail", "Resolved Compose model has no usable shared mount at /shared."))
        shared_dir = False
    secret_paths = inputs["secrets"]
    try:
        ready, checkpoint = _stored_checkpoint(config, inputs["storage"], image)
    except SetupError:
        ready, checkpoint = False, None
        diagnostics.append(_diagnostic("fail", "Cannot inspect the selected persistent storage checkpoint."))
    free_bytes = _storage_free_bytes(config, inputs["storage"], image)
    if free_bytes is None:
        diagnostics.append(_diagnostic("warn", "Selected storage free space could not be measured read-only."))
    else:
        diagnostics.append(_diagnostic("info", "Selected storage free space resolved.", free_bytes=free_bytes))
        try:
            disk_bytes = size(environment.get("DISK_SIZE", ""))[1]
            if disk_bytes > free_bytes:
                diagnostics.append(_diagnostic("warn", "Configured virtual disk exceeds currently free selected storage.", configured=disk_bytes, free_bytes=free_bytes))
        except ConfigError:
            pass
    for label, key in (("Guest password file", "guest"), ("Web password file", "web")):
        path = secret_paths.get(key)
        if path is None:
            diagnostics.append(_diagnostic("fail", f"Resolved Compose model has no {key} password file mapping."))
        else:
            _safe_secret(path, label, diagnostics, allow_empty=key == "guest" and ready)
    if shared_dir and shared_path is not None:
        _daemon_bind_probe(shared_path, image, "resolved shared directory", diagnostics)
    for path in secret_paths.values():
        if path is not None:
            _daemon_bind_probe(path, image, "resolved secret file", diagnostics)
    try:
        if environment.get("KVM") == "Y":
            _kvm_probe(service, image, diagnostics)
        _graphics_probe(config, environment, image, diagnostics)
    except SetupError as error:
        diagnostics.append(_diagnostic("fail", str(error)))
    _timezone_probe(environment, image, diagnostics)
    try:
        _port_free_or_owned(project, service, environment.get("HTTPS_PORT", DEFAULTS["HTTPS_PORT"]), diagnostics)
    except SetupError:
        diagnostics.append(_diagnostic("fail", "Cannot inspect whether the configured HTTPS port belongs to this Compose service."))
    if checkpoint is not None:
        try:
            _validate_existing_identity(config, checkpoint)
        except (ConfigError, SetupError) as error:
            diagnostics.append(_diagnostic("fail", str(error)))
    info = _command(["docker", "info", "--format", "{{json .}}"])
    if info is not None and not info.returncode:
        try:
            capacity = json.loads(info.stdout)
            cpus, memory = capacity.get("NCPU"), capacity.get("MemTotal")
            diagnostics.append(_diagnostic("info", "Docker daemon capacity resolved.", cpus=cpus, memory=memory))
            if isinstance(cpus, int) and int(environment.get("CPU_CORES", "0")) > cpus:
                diagnostics.append(_diagnostic("warn", "Configured CPU cores exceed daemon logical CPUs.", configured=environment["CPU_CORES"], daemon=cpus))
            requested_ram = size(environment.get("RAM_SIZE", ""), ram=True)[1]
            if isinstance(memory, int) and requested_ram is not None and requested_ram > memory:
                diagnostics.append(_diagnostic("warn", "Configured RAM exceeds daemon memory.", configured=requested_ram, daemon=memory))
        except (ConfigError, ValueError, TypeError):
            diagnostics.append(_diagnostic("warn", "Docker daemon capacity could not be compared to resolved resources."))
    diagnostics.append(_diagnostic("info", "Resolved profile inspected.", cpu_cores=environment.get("CPU_CORES"),
                                   ram_size=environment.get("RAM_SIZE"), disk_size=environment.get("DISK_SIZE"),
                                   kvm=environment.get("KVM"), gpu=environment.get("GPU"), image=image))
    return {"ok": not any(item["level"] == "fail" for item in diagnostics), "diagnostics": diagnostics, "model": config}


def _init_command(arguments: argparse.Namespace) -> int:
    initialize(arguments.project_dir, arguments.profile, arguments.tls_host, arguments.project_name,
               arguments.image, arguments.base_image, arguments.build, arguments.compose_file)
    return 0


def _doctor_command(arguments: argparse.Namespace) -> int:
    result = doctor(arguments.project_dir)
    for item in result["diagnostics"]:
        details = {key: value for key, value in item.items() if key not in {"level", "message"}}
        suffix = " " + json.dumps(details, sort_keys=True) if details else ""
        print(item["level"].upper() + ": " + item["message"] + suffix)
    return 0 if result["ok"] else 1


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    init = subparsers.add_parser("init", help="Initialize missing private host inputs safely.")
    init.add_argument("--profile", required=True, choices=tuple(PROFILE_FILES))
    init.add_argument("--tls-host")
    init.add_argument("--project-name")
    init.add_argument("--image")
    init.add_argument("--base-image")
    init.add_argument("--build", action="store_true")
    init.add_argument("--compose-file", action="append", default=[])
    init.set_defaults(func=_init_command)
    diagnose = subparsers.add_parser("doctor", help="Run read-only host diagnostics.")
    diagnose.set_defaults(func=_doctor_command)
