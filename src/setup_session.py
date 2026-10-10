"""Host-side lifecycle commands for a selected Omarchy Compose project."""
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import time

from settings import STATUS_STAGES
from setup_host import SetupError, compose, model


SERVICE = "omarchy"
STATUS_PATH = "/run/omarchy/web/status.json"
CERTIFICATE_PATH = "/storage/tls/caddy/pki/authorities/local/root.crt"
DEFAULT_WAIT_SECONDS = 4 * 60 * 60
COMMAND_TIMEOUT = 20
POLL_SECONDS = 2


class SessionError(SetupError):
    """A lifecycle operation could not prove the requested session state."""


def _compose(project, *arguments, timeout=COMMAND_TIMEOUT, check=True):
    try:
        return compose(project, *arguments, timeout=timeout, check=check)
    except subprocess.TimeoutExpired:
        raise SessionError("Docker Compose did not respond before its command deadline.") from None
    except OSError:
        raise SessionError("Docker Compose could not be started; check Docker Desktop or Docker Engine.") from None


def _json(value, label):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        raise SessionError(f"Docker returned invalid {label} data.") from None


def _containers(project, timeout=COMMAND_TIMEOUT):
    result = _compose(project, "ps", "--all", "--format", "json", SERVICE, timeout=timeout, check=False)
    if result.returncode:
        raise SessionError("Cannot inspect the Omarchy container; check the selected project and Docker daemon.")
    text = result.stdout.strip()
    if not text:
        return []
    decoded = _json(text, "container status")
    return decoded if isinstance(decoded, list) else [decoded]


def _container_state(containers):
    if not containers:
        return "missing", None
    if not all(isinstance(container, dict) for container in containers):
        raise SessionError("Docker returned an invalid container status record.")
    # During a Compose recreation, an old exited record can briefly coexist with
    # the replacement. Prefer the live service instead of mistaking that record
    # for a persistent failure.
    container = next((item for item in containers
                      if isinstance(item.get("State") or item.get("state"), str)
                      and (item.get("State") or item.get("state")).casefold() == "running"), containers[0])
    state = container.get("State") or container.get("state")
    health = container.get("Health") or container.get("health")
    if not isinstance(state, str):
        raise SessionError("Docker did not report the Omarchy container state.")
    return state.casefold(), health.casefold() if isinstance(health, str) else None


def _public_status(project, timeout=COMMAND_TIMEOUT):
    result = _compose(project, "exec", "-T", SERVICE, "cat", STATUS_PATH, timeout=timeout, check=False)
    if result.returncode:
        return None
    status = _json(result.stdout, "public status")
    if not isinstance(status, dict):
        raise SessionError("Public status has an invalid shape.")
    phase = status.get("phase")
    stage = status.get("stage")
    if not isinstance(phase, str) or phase not in STATUS_STAGES:
        raise SessionError("Public status has an invalid installation phase.")
    if stage is not None and (not isinstance(stage, str) or stage not in STATUS_STAGES[phase]):
        raise SessionError("Public status has an invalid installation stage.")
    return phase, stage

def _persistent_checkpoint(project, timeout=COMMAND_TIMEOUT):
    result = _compose(project, "exec", "-T", SERVICE, "cat", "/storage/omarchy/state.json",
                      timeout=timeout, check=False)
    if result.returncode:
        return None
    state = _json(result.stdout, "persistent installation checkpoint")
    phase = state.get("phase") if isinstance(state, dict) else None
    if not isinstance(phase, str) or phase not in {"download", "install", "configure", "ready"}:
        raise SessionError("Persistent installation checkpoint is invalid; inspect the selected project before retrying.")
    error = state.get("error")
    if not isinstance(error, str):
        raise SessionError("Persistent installation checkpoint is invalid; inspect the selected project before retrying.")
    return phase, error


def _runtime_health(project, timeout=COMMAND_TIMEOUT):
    """Ask the image's healthcheck rather than treating an HTTP listener as healthy."""
    result = _compose(project, "exec", "-T", SERVICE, "/opt/omarchy/src/healthcheck.sh",
                      timeout=timeout, check=False)
    return result.returncode == 0


def wait(project, timeout=DEFAULT_WAIT_SECONDS, *, poll_seconds=POLL_SECONDS, clock=time.monotonic,
         sleep=time.sleep, emit=print):
    """Wait for durable ready state and actual runtime health under one total budget."""
    if timeout <= 0:
        raise SessionError("Installation wait timeout must be greater than zero.")
    deadline = clock() + timeout
    last_checkpoint = object()
    def command_budget():
        remaining = deadline - clock()
        if remaining <= 0:
            raise SessionError("Installation did not become durably ready before the deadline; "
                               "inspect `docker compose ps` and `docker compose logs omarchy` in the selected "
                               "project, then resume without resetting storage.")
        return min(COMMAND_TIMEOUT, remaining)
    while True:
        containers = _containers(project, command_budget())
        state, health = _container_state(containers)
        if state in {"exited", "dead", "removing", "paused"}:
            raise SessionError("The Omarchy container is " + state + "; inspect container logs and restart it. "
                               "Do not reset the managed storage.")
        status = _public_status(project, command_budget()) if state == "running" else None
        if status is not None:
            phase, stage = status
            checkpoint = (phase, stage)
            if checkpoint != last_checkpoint:
                label = phase if stage is None else f"{phase}/{stage}"
                emit("Omarchy: " + label)
                last_checkpoint = checkpoint
            if phase == "failed":
                durable = _persistent_checkpoint(project, command_budget())
                # A ready guest may briefly report health failure while it is
                # rebooting. Its persistent ready checkpoint proves this is not
                # an installer failure; keep waiting for real health.
                if durable is None or durable[0] != "ready":
                    raise SessionError("Installation recorded a persistent failure; inspect the public status and "
                                       "container logs, then restart to resume. Do not reset managed storage.")
            if phase == "ready":
                durable = _persistent_checkpoint(project, command_budget())
                if durable is not None and durable[0] == "ready":
                    # Docker health is authoritative when reported. Older Compose
                    # output may omit it, so execute the image healthcheck then.
                    healthy = health == "healthy" or (health is None and _runtime_health(project, command_budget()))
                    if healthy:
                        return
        # A short-lived non-running state is expected during the controlled guest
        # reboot / container recreation path; only durable terminal states fail.
        sleep(min(poll_seconds, max(0, deadline - clock())))


def up(args, *, clock=time.monotonic):
    if args.timeout <= 0:
        raise SessionError("Installation wait timeout must be greater than zero.")
    deadline = clock() + args.timeout
    launch_remaining = deadline - clock()
    if launch_remaining <= 0:
        raise SessionError("Image launch exhausted the installation wait deadline; inspect `docker compose ps` "
                           "and `docker compose logs omarchy` in the selected project.")
    _compose(args.project_dir, "up", "--detach", "--no-build", timeout=launch_remaining)
    if not args.no_wait:
        remaining = deadline - clock()
        if remaining <= 0:
            raise SessionError("Image launch exhausted the installation wait deadline; inspect `docker compose ps` "
                               "and `docker compose logs omarchy` in the selected project.")
        wait(args.project_dir, remaining, clock=clock)
    return 0


def certificate_der(certificate):
    """Validate exactly one public PEM X.509 CA with the standard SSL library."""
    if not isinstance(certificate, bytes):
        raise SessionError("The exported CA certificate is not byte data.")
    try:
        text = certificate.decode("ascii")
        lines = text.splitlines()
        if (len(lines) < 3 or lines[0] != "-----BEGIN CERTIFICATE-----"
                or lines[-1] != "-----END CERTIFICATE-----"
                or any("-----" in line for line in lines[1:-1])):
            raise ValueError
        # This isolated context changes neither host trust nor network state.
        # It makes OpenSSL parse the certificate rather than merely base64-decode it.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=text)
        return ssl.PEM_cert_to_DER_cert(text)
    except (UnicodeDecodeError, ValueError, ssl.SSLError):
        raise SessionError("The persisted Caddy root certificate is not a valid PEM X.509 certificate.") from None


def _volume_name(project):
    config = model(project)
    if not isinstance(config, dict):
        raise SessionError("Resolved Compose project configuration is invalid.")
    services = config.get("services")
    service = services.get(SERVICE) if isinstance(services, dict) else None
    mounts = service.get("volumes") if isinstance(service, dict) else None
    source = None
    if isinstance(mounts, list):
        for mount in mounts:
            if isinstance(mount, dict) and mount.get("target") == "/storage" and mount.get("type") == "volume":
                source = mount.get("source")
                break
    volumes = config.get("volumes")
    definition = volumes.get(source) if isinstance(volumes, dict) and isinstance(source, str) else None
    if not isinstance(definition, dict) or not isinstance(definition.get("name"), str):
        raise SessionError("The selected project has no resolved persistent Omarchy storage volume.")
    return definition["name"]


def _run(command, *, timeout=COMMAND_TIMEOUT):
    try:
        return subprocess.run(command, capture_output=True, text=False, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise SessionError("Docker did not respond before its command deadline.") from None
    except OSError:
        raise SessionError("Docker could not be started; check Docker Desktop or Docker Engine.") from None


def _certificate_from_volume(project):
    volume = _volume_name(project)
    inspected = _run(["docker", "volume", "inspect", volume])
    if inspected.returncode:
        raise SessionError("The selected project's persistent storage volume does not exist; refusing to create one.")
    config = model(project)
    image = config.get("services", {}).get(SERVICE, {}).get("image") if isinstance(config, dict) else None
    if not isinstance(image, str) or not image:
        raise SessionError("The selected project does not resolve an Omarchy image for CA export.")
    result = _run(["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
                   "--mount", f"type=volume,src={volume},dst=/storage,readonly", "--entrypoint", "cat",
                   image, CERTIFICATE_PATH])
    if result.returncode:
        raise SessionError("The selected persistent volume has no Caddy public root certificate yet; start the instance first.")
    return result.stdout


def _certificate_from_container(project):
    identifiers = _compose(project, "ps", "--all", "-q", SERVICE, check=False)
    if identifiers.returncode or not identifiers.stdout.strip():
        return None
    container = identifiers.stdout.splitlines()[0].strip()
    with tempfile.TemporaryDirectory() as directory:
        destination = Path(directory) / "root.crt"
        result = _run(["docker", "cp", f"{container}:{CERTIFICATE_PATH}", str(destination)])
        if result.returncode or not destination.is_file():
            return None
        return destination.read_bytes()


def _write_certificate(destination, certificate):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name("." + destination.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        raise SessionError("Refusing to replace an existing certificate temporary file.")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(certificate)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise SessionError("Cannot write the public root certificate.") from None


def ca_export(args):
    certificate = _certificate_from_container(args.project_dir)
    if certificate is None:
        certificate = _certificate_from_volume(args.project_dir)
    der = certificate_der(certificate)
    fingerprint = hashlib.sha256(der).hexdigest().upper()
    destination = args.output
    try:
        is_link = destination.is_symlink()
    except OSError:
        is_link = True
    if is_link:
        raise SessionError("Certificate output must not be a symbolic link.")
    if destination.exists():
        try:
            same = certificate_der(destination.read_bytes()) == der
        except (OSError, SessionError):
            same = False
        if not same and not args.force:
            raise SessionError("Refusing to overwrite a different certificate; use --force only after comparing fingerprints.")
        if same:
            print(f"Public root certificate already matches: {destination}")
        else:
            _write_certificate(destination, certificate)
    else:
        _write_certificate(destination, certificate)
    print(f"Public root certificate: {destination}")
    print("SHA-256 fingerprint: " + ":".join(fingerprint[number:number + 2] for number in range(0, len(fingerprint), 2)))
    print("Trust manually only after verifying this fingerprint. Windows: import it into the intended Trusted Root store; "
          "Linux: add it to the distribution's CA store and update certificates; macOS: add it to the intended System keychain.")
    print("To remove trust, delete the certificate with this fingerprint from that same store. This command never installs trust.")
    return 0


def _wait_command(args):
    wait(args.project_dir, args.timeout)
    return 0


def register(subparsers):
    commands = subparsers.add_parser("up", help="start the selected instance without building an image")
    commands.add_argument("--no-wait", action="store_true", help="return after the detached launch")
    commands.add_argument("--timeout", type=int, default=DEFAULT_WAIT_SECONDS,
                          help="total detached launch and wait budget in seconds")
    commands.set_defaults(func=up)

    commands = subparsers.add_parser("wait", help="wait for durable ready state and runtime health")
    commands.add_argument("--timeout", type=int, default=DEFAULT_WAIT_SECONDS, help="total wait budget in seconds")
    commands.set_defaults(func=_wait_command)

    commands = subparsers.add_parser("ca-export", help="export only the persisted public Caddy root certificate")
    commands.add_argument("--output", type=Path, default=Path("omarchy-root.crt"), help="public certificate destination")
    commands.add_argument("--force", action="store_true", help="replace a different existing certificate")
    commands.set_defaults(func=ca_export)
