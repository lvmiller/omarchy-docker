#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
source /run/omarchy/settings.sh
# shellcheck source=src/ssh.sh
source /opt/omarchy/src/ssh.sh
check_session() {
  timeout -k 5 30 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" /usr/local/bin/omarchy-check-session </dev/null
}

stop_bootstrap_command() {
  [[ -z ${bootstrap_pid:-} ]] || {
    kill "$bootstrap_pid" 2>/dev/null || true
    wait "$bootstrap_pid" 2>/dev/null || true
    unset bootstrap_pid
  }
}

stop_bootstrap_monitor() {
  [[ -z ${monitor_pid:-} ]] || {
    kill "$monitor_pid" 2>/dev/null || true
    wait "$monitor_pid" 2>/dev/null || true
    unset monitor_pid
  }
}

monitor_bootstrap_progress() {
  local progress
  while kill -0 "$bootstrap_pid" 2>/dev/null; do
    progress=$(timeout -k 2 15 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" \
      'test ! -r /var/lib/omarchy-docker/progress || cat /var/lib/omarchy-docker/progress' \
      </dev/null 2>/dev/null) || progress=""
    case "$progress" in
      system-packages|remoting-packages)
        python3 /opt/omarchy/src/state.py status configure 'Installing guest components.' "$progress"
        ;;
      session-configure)
        python3 /opt/omarchy/src/state.py status configure 'Configuring the graphical session.' session-config
        ;;
    esac
    sleep 2
  done
}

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
  python3 /opt/omarchy/src/state.py status configure 'Configuring the stock Omarchy session and browser media.' session-config
  if ! ssh_guest 'test -f /var/lib/omarchy-docker/staged-boot-id'; then
    ssh_guest 'umask 077; mkdir -p ~/.cache/omarchy-docker/bootstrap'
    tar -C /opt/omarchy -cf - guest payload versions.json |
      ssh_guest 'tar -xf - -C ~/.cache/omarchy-docker/bootstrap'
    # Keep the actual bootstrap transport open until a separate connection has
    # proved the narrowed firewall. Ready boots never need this or sudo.
    BOOTSTRAP_SOCKET=/run/omarchy/bootstrap-ssh.sock
    ssh "${ssh_options[@]}" -M -S "$BOOTSTRAP_SOCKET" -fN "$USERNAME@127.0.0.1"
    trap 'stop_bootstrap_monitor; stop_bootstrap_command; ssh "${ssh_options[@]}" -S "$BOOTSTRAP_SOCKET" -O exit "$USERNAME@127.0.0.1" 2>/dev/null || true' EXIT
    # The validated Linux username has no shell metacharacters.
    sudo_guest "bash /home/$USERNAME/.cache/omarchy-docker/bootstrap/guest/provision.sh $USERNAME" &
    bootstrap_pid=$!
    monitor_bootstrap_progress &
    monitor_pid=$!
    bootstrap_result=0
    wait "$bootstrap_pid" || bootstrap_result=$?
    stop_bootstrap_monitor
    (( bootstrap_result == 0 )) || exit "$bootstrap_result"
    unset bootstrap_pid
    # Prove the restricted firewall permits a NEW connection before proceeding.
    ssh_guest true
    ssh "${ssh_options[@]}" -S "$BOOTSTRAP_SOCKET" -O exit "$USERNAME@127.0.0.1"
    unset BOOTSTRAP_SOCKET
    trap - EXIT
    ssh_guest 'rm -rf ~/.cache/omarchy-docker/bootstrap'
  fi
fi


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
  python3 /opt/omarchy/src/state.py status configure 'Restarting to apply staged guest settings.' reboot
  exit 75
fi

# Reconcile the privacy policy only after the mandatory staged reboot has
# activated the patched camera module.
ssh_guest python3 < /opt/omarchy/guest/reconcile-camera.py

# The staged marker avoids package reinstalls; only an observed new boot permits completion.
python3 /opt/omarchy/src/state.py status configure 'Checking the graphical session and remoting services.' session-readiness
deadline=$((SECONDS + 600))
until check_session && python3 /opt/omarchy/src/config.py desktop; do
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
python3 /opt/omarchy/src/state.py status ready 'Stock Omarchy graphical session and authenticated desktop are live.' ready

# Refresh live status after ordinary in-guest reboots; never re-run package provisioning.
while sleep 15; do
  if timeout -k 2 15 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" /usr/local/bin/omarchy-check-session </dev/null && python3 /opt/omarchy/src/config.py desktop; then
    python3 /opt/omarchy/src/state.py transition ready
    python3 /opt/omarchy/src/state.py status ready 'Stock Omarchy graphical session and authenticated desktop are live.' ready
  else
    python3 /opt/omarchy/src/state.py fail health
  fi
done
