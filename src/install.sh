#!/usr/bin/env bash
# Sourced by the pinned upstream /run/entry.sh, before disk.sh.
set -Eeuo pipefail
BOOT=""
ARGUMENTS=""
BOOT_INDEX=9

if [[ ${OMARCHY_FRESH:-N} == Y ]]; then
  [[ $(python3 /opt/omarchy/src/state.py phase) == download ]] || exit 1
  python3 /opt/omarchy/src/config.py disk
  python3 /opt/omarchy/src/state.py status download 'Downloading and verifying the pinned official installer.'
  install -d -m 700 /storage/omarchy/install /storage/omarchy/ssh
  iso=/storage/omarchy/install/omarchy.iso
  sha=$(jq -r .iso.sha256 /opt/omarchy/versions.json)
  url=$(jq -r .iso.url /opt/omarchy/versions.json)
  if [[ -e $iso ]]; then
    python3 /opt/omarchy/src/state.py verify "$iso" "$sha" || {
      python3 /opt/omarchy/src/state.py fail download
      exit 1
    }
  else
    if ! curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 30 --max-time 14400 \
      --output "$iso.part" "$url" || ! python3 /opt/omarchy/src/state.py promote "$iso.part" "$iso" "$sha"; then
      python3 /opt/omarchy/src/state.py fail download
      exit 1
    fi
  fi
  if [[ ! -f /storage/omarchy/ssh/id_ed25519 ]]; then
    ssh-keygen -q -t ed25519 -N '' -C omarchy-docker-management -f /storage/omarchy/ssh/id_ed25519
  fi
  chmod 600 /storage/omarchy/ssh/id_ed25519
  python3 /opt/omarchy/src/config.py seed
  BOOT="$iso"
  ARGUMENTS='-drive file=/run/omarchy/seed.iso,format=raw,if=none,readonly=on,id=omarchy-seed -device usb-storage,drive=omarchy-seed,id=omarchy-seed-device,removable=on'
  python3 /opt/omarchy/src/state.py transition install
  python3 /opt/omarchy/src/state.py status install 'Installing official Omarchy; no console input is required.'
else
  python3 /opt/omarchy/src/config.py disk
fi
return 0
