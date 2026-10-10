"""Cross-platform validation shared by host setup and Linux runtime preflight."""
from decimal import Decimal
import ipaddress
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(ValueError):
    pass


DEFAULTS = {"CPU_CORES": "4", "RAM_SIZE": "8G", "DISK_SIZE": "64G", "KVM": "N", "GPU": "N",
            "USERNAME": "omarchy", "WEB_USERNAME": "omarchy", "TLS_HOST": "", "HTTPS_PORT": "8006",
            "TZ": "UTC", "KEYBOARD": "us", "RENDERNODE": "/dev/dri/renderD128",
            "GPU_BACKEND": "drm", "GPU_ADAPTER": ""}

# Public bootstrap progress is deliberately finite; it must never become a
# transport for command output, errors, or secret-bearing diagnostics.
STATUS_STAGES = {
    "download": frozenset({"iso-download", "iso-verification"}),
    "install": frozenset({"os-install"}),
    "configure": frozenset({"system-packages", "remoting-packages", "session-config", "reboot", "session-readiness"}),
    "ready": frozenset({"ready"}),
    "failed": frozenset(),
}


def secret_line(path, label="Password"):
    try:
        value = Path(path).read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        raise ConfigError(f"{label} file is missing, unreadable, or not UTF-8.") from None
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    if not 1 <= len(value.encode("utf-8")) <= 256 or any(c in value for c in "\r\n\0\ufeff"):
        raise ConfigError(f"{label} must be one nonempty UTF-8 line of at most 256 bytes without BOM or NUL.")
    return value


def size(value, ram=False):
    value = value.upper().replace(" ", "")
    if ram and value in {"MAX", "HALF"}:
        return value.lower(), None
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGT]?)(?:B)?", value)
    if not match:
        raise ConfigError("Invalid RAM_SIZE or DISK_SIZE; use an upstream size such as 8G or 64G.")
    amount = Decimal(match[1])
    unit = match[2] or ("M" if ram and amount >= 130 else "G")
    count = int(amount * (1024 ** ("KMGT".index(unit) + 1)))
    if count <= 0 or count % 512:
        raise ConfigError("Resource sizes must be positive and disk-sector aligned.")
    return f"{match[1]}{unit}", count


def public_endpoint(host, port):
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ConfigError("HTTPS_PORT must be between 1 and 65535.")
    port = str(int(port))
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (len(host) > 253 or not host or any(not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                              for label in host.split("."))):
            raise ConfigError("TLS_HOST must be one DNS name or IP without a scheme, path, or port.") from None
        host = host.lower()
        authority = host
    else:
        if address.is_unspecified or address.is_multicast:
            raise ConfigError("TLS_HOST must identify one client-reachable host.")
        if address.version == 6 and address.scope_id:
            raise ConfigError("Scoped IPv6 addresses are not supported in browser URLs.")
        host = str(address)
        authority = f"[{host}]" if address.version == 6 else host
    return {"TLS_HOST": host, "HTTPS_PORT": port, "TLS_AUTHORITY": authority,
            "PUBLIC_ORIGIN": "https://" + authority + (":" + port if port != "443" else "")}


def validate_settings(values, check_timezone=True):
    config = {key: values.get(key, value) for key, value in DEFAULTS.items()}
    if any(not isinstance(value, str) for value in config.values()):
        raise ConfigError("Settings must be strings.")
    if not re.fullmatch(r"[1-9][0-9]*", config["CPU_CORES"]):
        raise ConfigError("CPU_CORES must be a positive integer.")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", config["USERNAME"]) or config["USERNAME"] == "root":
        raise ConfigError("USERNAME must be a valid lowercase non-root Linux username.")
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", config["WEB_USERNAME"]):
        raise ConfigError("WEB_USERNAME must use ASCII letters, digits, dot, underscore, @ or hyphen.")
    if config["KVM"] not in {"Y", "N"} or config["GPU"] not in {"Y", "N"}:
        raise ConfigError("KVM and GPU must be Y or N.")
    config.update(public_endpoint(config["TLS_HOST"], config["HTTPS_PORT"]))
    if check_timezone:
        try:
            ZoneInfo(config["TZ"])
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfigError("TZ must be an installed IANA timezone.") from None
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", config["KEYBOARD"]):
        raise ConfigError("KEYBOARD must be a keyboard-layout identifier.")
    config["RAM_SIZE"], _ = size(config["RAM_SIZE"], ram=True)
    config["DISK_SIZE"], config["DISK_BYTES"] = size(config["DISK_SIZE"])
    if config["DISK_BYTES"] <= 2 * 1024**3 + 2 * 1024**2:
        raise ConfigError("DISK_SIZE must leave space after the 2 GiB ESP and GPT reserves.")
    return config
