#!/usr/bin/env bash
# Sourced by the pinned upstream /run/entry.sh, before disk.sh.
set -Eeuo pipefail
BOOT=""
ARGUMENTS=""
# Sourced entrypoint API consumed after this file returns.
# shellcheck disable=SC2034
BOOT_INDEX=9

if [[ ${OMARCHY_FRESH:-N} == Y ]]; then
  [[ $(python3 /opt/omarchy/src/state.py phase) == download ]] || exit 1
  python3 /opt/omarchy/src/config.py disk
  python3 /opt/omarchy/src/state.py status download 'Acquiring pinned installer media.' iso-download
  iso=/storage/omarchy/install/omarchy.iso
  if ! python3 /opt/omarchy/src/installer.py acquire; then
    python3 /opt/omarchy/src/state.py fail download
    exit 1
  fi
  install -d -m 700 /storage/omarchy/ssh
  if [[ ! -f /storage/omarchy/ssh/id_ed25519 ]]; then
    ssh-keygen -q -t ed25519 -N '' -C omarchy-docker-management -f /storage/omarchy/ssh/id_ed25519
  fi
  chmod 600 /storage/omarchy/ssh/id_ed25519
  python3 /opt/omarchy/src/config.py seed
  # Sourced entrypoint API consumed after this file returns.
  # shellcheck disable=SC2034
  BOOT="$iso"
  # Sourced entrypoint API consumed after this file returns.
  # shellcheck disable=SC2034
  ARGUMENTS='-drive file=/run/omarchy/seed.iso,format=raw,if=none,readonly=on,id=omarchy-seed -device usb-storage,drive=omarchy-seed,id=omarchy-seed-device,removable=on'
  python3 /opt/omarchy/src/state.py transition install
  python3 /opt/omarchy/src/state.py status install 'Installing official Omarchy; no console input is required.' os-install
else
  python3 /opt/omarchy/src/config.py disk
fi
return 0
