#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
source /run/omarchy/settings.sh
source /opt/omarchy/src/ssh.sh
fresh=${1:-N}
# Download has its own curl deadline. Start the installation SSH budget only
# after the verified media/seed are prepared and the runtime can launch QEMU.
if [[ $fresh == Y ]]; then
  while [[ $(python3 /opt/omarchy/src/state.py phase) == download ]]; do
    sleep 2
  done
fi
phase=$(python3 /opt/omarchy/src/state.py phase)
timeout_seconds=600
if [[ $phase == download || $phase == install || $fresh == Y ]]; then
  timeout_seconds=2400
  [[ $KVM == N ]] && timeout_seconds=14400
fi
if ! wait_for_ssh "$timeout_seconds"; then
  python3 /opt/omarchy/src/state.py fail install
  exit 1
fi
phase=$(python3 /opt/omarchy/src/state.py phase)
[[ $phase != install ]] || python3 /opt/omarchy/src/state.py transition configure
if [[ $fresh == Y ]]; then
  python3 /opt/omarchy/src/qmp.py || {
    python3 /opt/omarchy/src/state.py fail media
    exit 1
  }
  rm -rf /run/omarchy/seed /run/omarchy/seed.iso
fi

phase=$(python3 /opt/omarchy/src/state.py phase)
if [[ $phase != ready ]]; then
  python3 /opt/omarchy/src/state.py status configure 'Configuring the stock Omarchy session and browser media.'
  if ! ssh_guest 'test -f /var/lib/omarchy-docker/staged-boot-id'; then
    ssh_guest 'umask 077; mkdir -p ~/.cache/omarchy-docker/bootstrap'
    tar -C /opt/omarchy -cf - guest payload versions.json |
      ssh_guest 'tar -xf - -C ~/.cache/omarchy-docker/bootstrap'
    # Keep the actual bootstrap transport open until a separate connection has
    # proved the narrowed firewall. Ready boots never need this or sudo.
    BOOTSTRAP_SOCKET=/run/omarchy/bootstrap-ssh.sock
    ssh "${ssh_options[@]}" -M -S "$BOOTSTRAP_SOCKET" -fN "$USERNAME@127.0.0.1"
    trap 'ssh "${ssh_options[@]}" -S "$BOOTSTRAP_SOCKET" -O exit "$USERNAME@127.0.0.1" 2>/dev/null || true' EXIT
    # The validated Linux username has no shell metacharacters.
    sudo_guest "bash /home/$USERNAME/.cache/omarchy-docker/bootstrap/guest/provision.sh $USERNAME"
    # Prove the restricted firewall permits a NEW connection before proceeding.
    ssh_guest true
    ssh "${ssh_options[@]}" -S "$BOOTSTRAP_SOCKET" -O exit "$USERNAME@127.0.0.1"
    unset BOOTSTRAP_SOCKET
    trap - EXIT
    ssh_guest 'rm -rf ~/.cache/omarchy-docker/bootstrap'
  fi
fi

# Stream the current privacy policy on every boot, including already-ready
# guests. Its user-unit drop-in also runs before remoting on in-guest reboots.
ssh_guest python3 < /opt/omarchy/guest/reconcile-camera.py

# Stage the browser extension without editing the installed Selkies package.
# This also updates already-ready guests without sudo or the Linux password.
keyboard_revision=$(tar -C /opt/omarchy -cf - guest/reconcile-keyboard.py \
  web/keyboard-wire.js web/keyboard.js web/keyboard.css |
  ssh_guest 'set -eu
    umask 077
    stage=$(mktemp -d /tmp/omarchy-keyboard.XXXXXX)
    trap "rm -rf -- \"$stage\"" EXIT
    tar -xf - -C "$stage"
    python3 "$stage/guest/reconcile-keyboard.py" "$stage/web"')

# Reconcile credentials/origin on every boot, including already-provisioned guests.
python3 /opt/omarchy/src/config.py environment "$keyboard_revision" |
  ssh_guest /usr/local/bin/omarchy-reconcile-remoting
mode_changed=$(printf '%s\n' "$GPU" | ssh_guest /usr/local/bin/omarchy-reconcile-graphics)
boot_id=$(ssh_guest cat /proc/sys/kernel/random/boot_id)
staged_id=$(ssh_guest cat /var/lib/omarchy-docker/staged-boot-id)
if [[ $mode_changed == changed || ( $phase != ready && $staged_id == "$boot_id" ) ]]; then
  exit 75
fi

# The staged marker avoids package reinstalls; only an observed new boot permits completion.
deadline=$((SECONDS + 600))
until ssh_guest /usr/local/bin/omarchy-check-session && python3 /opt/omarchy/src/config.py desktop; do
  if (( SECONDS >= deadline )); then
    python3 /opt/omarchy/src/state.py fail configure
    exit 1
  fi
  sleep 5
done
if [[ $phase != ready ]]; then
  sudo_guest /usr/local/bin/omarchy-complete-provisioning
  python3 /opt/omarchy/src/state.py transition ready
fi
python3 /opt/omarchy/src/state.py transition ready
python3 /opt/omarchy/src/state.py status ready 'Stock Omarchy graphical session and authenticated desktop are live.'

# Refresh live status after ordinary in-guest reboots; never re-run package provisioning.
while sleep 15; do
  if timeout 15 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" /usr/local/bin/omarchy-check-session && python3 /opt/omarchy/src/config.py desktop; then
    python3 /opt/omarchy/src/state.py transition ready
    python3 /opt/omarchy/src/state.py status ready 'Stock Omarchy graphical session and authenticated desktop are live.'
  else
    python3 /opt/omarchy/src/state.py fail health
  fi
done
