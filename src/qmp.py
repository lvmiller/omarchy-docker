#!/usr/bin/env python3
"""Remove unattended media before any provisioning reboot; never use HMP as QMP."""
import json
import socket
import sys
import time


def detach():
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect("/run/omarchy/qmp.sock")
        stream = sock.makefile("rwb", buffering=0)
        greeting = json.loads(stream.readline())
        if "QMP" not in greeting:
            raise RuntimeError("Not a QMP endpoint")
        sequence = 0

        def command(name, arguments=None):
            nonlocal sequence
            sequence += 1
            request = {"execute": name, "id": sequence}
            if arguments is not None:
                request["arguments"] = arguments
            stream.write(json.dumps(request).encode() + b"\n")
            while True:
                line = stream.readline()
                if not line:
                    raise RuntimeError("QMP disconnected")
                response = json.loads(line)
                if response.get("id") != sequence:
                    continue
                if "error" in response:
                    raise RuntimeError("QMP operation failed: " + name)
                return response["return"]

        command("qmp_capabilities")
        blocks = command("query-block")
        if any(block["device"] == "boot" and "inserted" in block for block in blocks):
            command("eject", {"device": "boot", "force": True})
        if any(block["device"] == "omarchy-seed" for block in blocks):
            command("device_del", {"id": "omarchy-seed-device"})
            # USB unplug is asynchronous. Query the device tree before deleting its backend.
            deadline = time.monotonic() + 10
            while True:
                devices = command("qom-list", {"path": "/machine/peripheral"})
                if not any(device["name"] == "omarchy-seed-device" for device in devices):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Seed device unplug timed out")
                time.sleep(0.1)
            # QEMU may destroy the legacy drive together with the unplugged device.
            if any(block["device"] == "omarchy-seed" for block in command("query-block")):
                command("human-monitor-command", {"command-line": "drive_del omarchy-seed"})
        remaining = command("query-block")
        if any(block["device"] == "omarchy-seed" or (block["device"] == "boot" and "inserted" in block) for block in remaining):
            raise RuntimeError("Installation media remains available")
        if any(device["name"] == "omarchy-seed-device" for device in command("qom-list", {"path": "/machine/peripheral"})):
            raise RuntimeError("Seed device remains available")


if __name__ == "__main__":
    try:
        detach()
    except (OSError, ValueError, RuntimeError):
        print("Unable to detach and verify installation media over private QMP.", file=sys.stderr)
        sys.exit(1)
