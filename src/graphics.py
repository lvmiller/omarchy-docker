"""Select a validated graphics backend without weakening the native DRM path."""
import json
import os
from pathlib import Path
import platform
import stat
import subprocess

from state import StateError

GRAPHICS_ROOT = Path("/opt/omarchy/graphics")


def wsl_environment(adapter):
    return {
        "PATH": str(GRAPHICS_ROOT / "bin") + ":/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root", "LANG": "C.UTF-8",
        "LD_LIBRARY_PATH": str(GRAPHICS_ROOT / "lib") + ":/usr/lib/wsl/lib",
        "__EGL_VENDOR_LIBRARY_FILENAMES": str(GRAPHICS_ROOT / "share/glvnd/egl_vendor.d/50_mesa.json"),
        "GALLIUM_DRIVER": "d3d12",
        "MESA_D3D12_DEFAULT_ADAPTER_NAME": adapter,
    }


def require_adapter(result, adapter):
    if not isinstance(result, dict):
        raise StateError("Windows GPU probe returned an invalid result object.")
    renderer = result.get("gl_renderer", "")
    if result.get("success") is not True:
        failure = result.get("failure", {})
        raise StateError("Windows GPU probe failed at " + str(failure.get("phase", "unknown"))
                         + ": " + str(failure.get("detail", "external EGL/VirGL is unavailable")))
    if not isinstance(renderer, str) or adapter.casefold() not in renderer.casefold():
        raise StateError("Windows GPU selected an unexpected adapter; check GPU_ADAPTER. No software fallback.")
    return renderer


def validate_graphics(config):
    backend = config["GPU_BACKEND"]
    if backend not in {"drm", "wsl-d3d12"}:
        raise StateError("GPU_BACKEND must be drm or wsl-d3d12.")
    if config["GPU"] == "N":
        if backend != "drm":
            raise StateError("GPU_BACKEND=wsl-d3d12 requires GPU=Y and the Windows GPU Compose profile.")
        return
    if platform.machine() != "x86_64":
        raise StateError("GPU rendering requires an x86-64 host.")
    microsoft = "microsoft" in platform.release().lower()
    if backend == "drm":
        if microsoft:
            raise StateError("The DRM GPU backend requires native Linux; Windows needs the explicit wsl-d3d12 profile.")
        import re
        if not re.fullmatch(r"/dev/dri/renderD[0-9]+", config["RENDERNODE"]):
            raise StateError("RENDERNODE must be a /dev/dri/renderD device.")
        try:
            fd = os.open(config["RENDERNODE"], os.O_RDWR)
            os.close(fd)
        except OSError:
            raise StateError("Selected GPU render node is unavailable.") from None
        return
    if not microsoft or config["KVM"] != "Y":
        raise StateError("The Windows GPU backend requires x86-64 WSL2 and KVM=Y.")
    adapter = config["GPU_ADAPTER"]
    if not adapter.strip() or len(adapter) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in adapter):
        raise StateError("GPU_ADAPTER must be a nonempty adapter-name substring without control characters (for example Radeon).")
    try:
        fd = os.open("/dev/dxg", os.O_RDWR)
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                raise OSError
        finally:
            os.close(fd)
    except OSError:
        raise StateError("Windows GPU access requires an accessible /dev/dxg character device.") from None
    for name in ("libd3d12.so", "libdxcore.so"):
        if not (Path("/usr/lib/wsl/lib") / name).is_file():
            raise StateError("Mount the matching WSL /usr/lib/wsl directory read-only; D3D12/DXCore libraries are missing.")
    if not (GRAPHICS_ROOT / "bin/qemu-system-x86_64").is_file() or not (GRAPHICS_ROOT / "bin/virgl-probe").is_file():
        raise StateError("Build/use the wsl-gpu image target; the standard image has no Windows graphics backend.")
    try:
        probe = subprocess.run([str(GRAPHICS_ROOT / "bin/virgl-probe")],
                               env=wsl_environment(adapter), capture_output=True, timeout=20)
        result = json.loads(probe.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise StateError("Windows GPU probe did not complete with valid output; check the WSL driver and graphics image.") from None
    renderer = require_adapter(result, adapter)
    if probe.returncode:
        raise StateError("Windows GPU probe exited unsuccessfully; no software fallback.")
    print("Windows GPU preflight passed: " + renderer + "; external EGL/VirGL resource and fence checks passed.", flush=True)
