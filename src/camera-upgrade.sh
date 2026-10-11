#!/usr/bin/env bash
# Explicit, interactive migration for a ready guest's camera privacy module.
set -Eeuo pipefail
umask 077

if [[ ! -t 0 || ! -t 1 || ! -t 2 ]]; then
  printf '%s\n' 'Run this command from an interactive terminal: docker compose exec -it omarchy /opt/omarchy/src/camera-upgrade.sh' >&2
  exit 2
fi

source /run/omarchy/settings.sh
# shellcheck source=src/ssh.sh
source /opt/omarchy/src/ssh.sh

package=/opt/omarchy/payload/camera.pkg.tar.zst
manifest=/opt/omarchy/payload/camera-manifest.json
helper=/opt/omarchy/guest/reconcile-camera-module.py
stage=""

verify_payload() {
  python3 - "$package" "$manifest" <<'PY'
import hashlib
import json
from pathlib import Path
import re
import sys

package, manifest = map(Path, sys.argv[1:])
try:
    policy = json.loads(manifest.read_text(encoding="utf-8"))
except (OSError, UnicodeError, json.JSONDecodeError) as error:
    raise SystemExit(f"Camera package manifest is unreadable: {error}")
expected = policy.get("sha256")
identity = policy.get("identity")
if (not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)
        or identity != {"name": "v4l2loopback-omarchy-dkms", "version": "0.15.4.omarchy1-1"}
        or policy.get("module_version") != "0.15.4-omarchy1"
        or policy.get("package") != package.name):
    raise SystemExit("Camera package manifest does not match the supported camera module.")
digest = hashlib.sha256(package.read_bytes()).hexdigest()
if digest != expected:
    raise SystemExit("Camera package checksum does not match its manifest; nothing was changed.")
print(expected)
PY
}

ssh_bounded() {
  timeout -k 5 20 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" "$@"
}

remove_stage() {
  local quoted
  [[ -n $stage ]] || return 0
  printf -v quoted '%q' "$stage"
  if ! ssh_bounded "rm -rf -- $quoted" </dev/null; then
    printf '%s\n' 'Warning: could not remove the private guest camera-upgrade stage; it contains no credentials.' >&2
    return 1
  fi
  stage=""
}

cleanup() {
  local status=$?
  trap - EXIT
  remove_stage || true
  exit "$status"
}
trap cleanup EXIT

camera_sha=$(verify_payload)
helper_sha=$(sha256sum "$helper" | awk '{print $1}')
manifest_sha=$(sha256sum "$manifest" | awk '{print $1}')
[[ $helper_sha =~ ^[a-f0-9]{64}$ && $manifest_sha =~ ^[a-f0-9]{64}$ ]] || {
  printf '%s\n' 'Camera upgrade inputs could not be hashed; nothing was changed.' >&2
  exit 1
}

# This is only a short transport/host-key probe. ssh_options keeps strict host
# key checking; this command never learns or accepts a new host key.
previous_boot=$(ssh_bounded cat /proc/sys/kernel/random/boot_id </dev/null)
[[ $previous_boot =~ ^[a-f0-9-]{36}$ ]] || {
  printf '%s\n' 'Cannot identify the current guest boot; nothing was changed.' >&2
  exit 1
}

stage_candidate=$(ssh_bounded 'set -eu
  umask 077
  stage=$(mktemp -d "$HOME/.cache/omarchy-camera-upgrade.XXXXXX")
  chmod 700 "$stage"
  printf "%s\\n" "$stage"' </dev/null)
stage_parent=${stage_candidate%/*}
stage_basename=${stage_candidate##*/}
if [[ $stage_candidate == *$'\n'* ||
      $stage_parent != "/home/$USERNAME/.cache" ||
      ! $stage_basename =~ ^omarchy-camera-upgrade\.[A-Za-z0-9]{6,}$ ]]; then
  printf '%s\n' 'Guest returned an unsafe camera-upgrade staging path.' >&2
  exit 1
fi
stage=$stage_candidate

printf -v stage_quoted '%q' "$stage"
tar -C /opt/omarchy -cf - \
  payload/camera.pkg.tar.zst payload/camera-manifest.json \
  guest/reconcile-camera-module.py |
  ssh_guest "set -eu; umask 077; tar -xf - -C $stage_quoted"

# Confirm the user-private copy before requesting sudo. The root bootstrap opens
# each staged file without following links, verifies its digest while copying it
# into a root-only temporary directory, and runs only those root-owned copies.
ssh_bounded "set -eu
  stage=$stage_quoted
  test -d \"\$stage\" && test -O \"\$stage\" && test ! -L \"\$stage\"
  test \"\$(stat -c %a \"\$stage\")\" = 700
  for path in payload/camera.pkg.tar.zst payload/camera-manifest.json guest/reconcile-camera-module.py; do
    test -f \"\$stage/\$path\" && test ! -L \"\$stage/\$path\" && test -O \"\$stage/\$path\"
  done
  test \"\$(sha256sum \"\$stage/payload/camera.pkg.tar.zst\" | cut -d' ' -f1)\" = $camera_sha
  test \"\$(sha256sum \"\$stage/payload/camera-manifest.json\" | cut -d' ' -f1)\" = $manifest_sha
  test \"\$(sha256sum \"\$stage/guest/reconcile-camera-module.py\" | cut -d' ' -f1)\" = $helper_sha" </dev/null

bootstrap=$(cat <<'PY'
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

package, manifest, helper, package_sha, manifest_sha, helper_sha = sys.argv[1:]
if any(not re.fullmatch(r"[a-f0-9]{64}", value)
       for value in (package_sha, manifest_sha, helper_sha)):
    raise SystemExit("Camera upgrade received an invalid pinned digest.")
if not hasattr(os, "O_NOFOLLOW"):
    raise SystemExit("Camera upgrade requires O_NOFOLLOW support.")


def copy_verified(source, destination, expected):
    source_fd = os.open(source, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(source_fd).st_mode):
            raise ValueError("Camera upgrade input is not a regular file.")
        destination_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                 os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            digest = hashlib.sha256()
            while True:
                block = os.read(source_fd, 1024 * 1024)
                if not block:
                    break
                digest.update(block)
                view = memoryview(block)
                while view:
                    written = os.write(destination_fd, view)
                    view = view[written:]
            os.fsync(destination_fd)
        finally:
            os.close(destination_fd)
    finally:
        os.close(source_fd)
    if digest.hexdigest() != expected:
        raise ValueError("Camera upgrade input checksum changed; nothing was installed.")


with tempfile.TemporaryDirectory(prefix="omarchy-camera-", dir="/root") as temporary:
    os.chmod(temporary, 0o700)
    root_package = os.path.join(temporary, "camera.pkg.tar.zst")
    root_manifest = os.path.join(temporary, "camera-manifest.json")
    root_helper = os.path.join(temporary, "reconcile-camera-module.py")
    copy_verified(package, root_package, package_sha)
    copy_verified(manifest, root_manifest, manifest_sha)
    copy_verified(helper, root_helper, helper_sha)
    completed = subprocess.run(
        ["/usr/bin/python3", "-I", root_helper, "--package", root_package,
         "--manifest", root_manifest, "--sha256", package_sha],
        cwd=temporary, text=True, stdout=subprocess.PIPE, check=False)
    if completed.returncode:
        raise SystemExit(completed.returncode)
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise SystemExit(f"Camera module helper did not return valid JSON: {error}")
    required = ("kernel", "installed_module_version", "loaded_module_version",
                "pending_installed_kernel", "reboot_required")
    if (any(key not in result for key in required)
            or not isinstance(result["kernel"], str)
            or not re.fullmatch(r"[A-Za-z0-9._+-]+", result["kernel"])
            or (result["loaded_module_version"] is not None
                and not isinstance(result["loaded_module_version"], str))
            or not isinstance(result["pending_installed_kernel"], bool)
            or not isinstance(result["reboot_required"], bool)
            or result["reboot_required"] !=
               (result["pending_installed_kernel"] or result["loaded_module_version"] != "0.15.4-omarchy1")):
        raise SystemExit("Camera module helper returned an incomplete result.")
    kernel = result["kernel"]
    reboot_required = result["reboot_required"]
    pending_kernel = result["pending_installed_kernel"]

# TemporaryDirectory cleanup completes before the controlled reboot request.
if not reboot_required:
    print(f"Camera module 0.15.4-omarchy1 is already loaded for kernel {kernel}; no reboot is needed.")
else:
    if pending_kernel:
        print(f"The verified camera module is installed for updated kernel {kernel}. "
              "Starting one controlled guest reboot to activate that installed kernel.")
    else:
        print("The verified camera module is installed but not active. Starting one controlled "
              "guest reboot; this does not reset guest state or disks.")
    subprocess.run(["/usr/bin/systemctl", "reboot", "--no-block"], check=True)
    raise SystemExit(75)
PY
)
printf -v bootstrap_quoted '%q' "$bootstrap"

printf '%s\n' 'The guest may now prompt for its Linux password on this terminal. This script does not read password files or store credentials.' >&2
# A PTY is deliberate: sudo reads the password directly from the operator's
# terminal. The root bootstrap captures helper JSON itself, so package logs can
# remain on stderr without mixing into a machine-readable wrapper channel.
migration_status=0
ssh -tt "${ssh_options[@]}" "$USERNAME@127.0.0.1" \
  "/usr/bin/sudo -- /usr/bin/python3 -I -c $bootstrap_quoted $stage_quoted/payload/camera.pkg.tar.zst $stage_quoted/payload/camera-manifest.json $stage_quoted/guest/reconcile-camera-module.py $camera_sha $manifest_sha $helper_sha" \
  || migration_status=$?
case "$migration_status" in
  0|75|255) ;;
  *) exit "$migration_status" ;;
esac

# SSH may lose its exit-status packet during an intentional reboot. A transport
# failure is not success: require a different boot plus the real postconditions.
printf '%s\n' 'Waiting up to 600 seconds for the installed kernel, pinned camera module, and healthy desktop.'
deadline=$((SECONDS + 600))
while (( SECONDS < deadline )); do
  current_boot=$(ssh_bounded cat /proc/sys/kernel/random/boot_id </dev/null 2>/dev/null) || current_boot=""
  if [[ -n $current_boot && ( $migration_status == 0 || $current_boot != "$previous_boot" ) ]] &&
     ssh_bounded /usr/bin/python3 -I - --check-loaded < "$helper" >/dev/null 2>&1 &&
     timeout -k 2 30 /opt/omarchy/src/healthcheck.sh >/dev/null 2>&1; then
    remove_stage || true
    printf '%s\n' 'Camera upgrade verified: the installed kernel and pinned module are active, and the desktop is healthy.'
    exit 0
  fi
  sleep 2
done
printf '%s\n' 'Camera upgrade did not restore verified kernel/module and desktop health within 600 seconds. Inspect guest logs through the recovery console; do not reset storage.' >&2
exit 1
