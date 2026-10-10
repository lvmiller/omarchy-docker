#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
install -d -m 700 /run/omarchy /run/omarchy/web

if [[ ${1:-} != --locked || -z ${OMARCHY_LOCK_FD:-} || ! -e /proc/$$/fd/$OMARCHY_LOCK_FD ]]; then
  python3 /opt/omarchy/src/config.py prepare
  exec python3 /opt/omarchy/src/state.py claim
fi

source /run/omarchy/settings.sh
export OMARCHY_INSTALL_USERNAME=$USERNAME
export XDG_DATA_HOME=/storage/tls
runtime_pid=""
worker_pid=""
caddy_pid=""
stopping=0
runtime_stop_sent=0

stop_runtime() {
  if [[ -n $runtime_pid && $runtime_stop_sent == 0 ]]; then
    runtime_stop_sent=1
    kill -TERM "$runtime_pid" 2>/dev/null || true
  fi
}
request_stop() {
  stopping=1
  stop_runtime
}
# The detached upstream does not trap SIGINT. Both signals become one SIGTERM.
trap request_stop TERM INT

wait_runtime() {
  [[ -n $runtime_pid ]] || return 0
  # A signal can interrupt wait before the child exits; do not open its disk yet.
  while kill -0 "$runtime_pid" 2>/dev/null; do
    wait "$runtime_pid" 2>/dev/null || true
  done
  wait "$runtime_pid" 2>/dev/null || true
  runtime_pid=""
}
cleanup() {
  trap '' TERM INT
  stop_runtime
  wait_runtime
  if [[ -n $worker_pid ]]; then
    kill -TERM "$worker_pid" 2>/dev/null || true
    wait "$worker_pid" 2>/dev/null || true
  fi
  if [[ -n $caddy_pid ]]; then
    kill -TERM "$caddy_pid" 2>/dev/null || true
    wait "$caddy_pid" 2>/dev/null || true
  fi
}
trap cleanup EXIT

launch_runtime() {
  runtime_stop_sent=0
  rm -f /run/omarchy/qmp.sock
  python3 /opt/omarchy/src/config.py runtime "$fresh" &
  runtime_pid=$!
  /opt/omarchy/src/provision.sh "$fresh" &
  worker_pid=$!
}

python3 /opt/omarchy/src/state.py initialize > /run/omarchy/action
python3 /opt/omarchy/src/config.py disk
phase=$(python3 /opt/omarchy/src/state.py phase)
# A persisted installation checkpoint is not proof of this boot's live desktop.
[[ $phase != ready ]] || phase=configure
python3 /opt/omarchy/src/state.py status "$phase" 'Starting the managed guest; checking live services.'
caddy validate --config /run/omarchy/Caddyfile --adapter caddyfile
caddy run --config /run/omarchy/Caddyfile --adapter caddyfile &
caddy_pid=$!
fresh=N
[[ $(</run/omarchy/action) == create ]] && fresh=Y
[[ $KVM == N ]] && printf '%s\n' 'EXPERIMENTAL: KVM=N, running the x86-64 guest with CPU emulation (TCG).'
launch_runtime

while (( stopping == 0 )); do
  children=("$caddy_pid")
  [[ -n $runtime_pid ]] && children+=("$runtime_pid")
  [[ -n $worker_pid ]] && children+=("$worker_pid")
  ended=""
  rc=0
  wait -n -p ended "${children[@]}" || rc=$?
  (( stopping != 0 )) && break
  [[ -n $ended ]] || continue
  if [[ $ended == "$worker_pid" ]]; then
    worker_pid=""
    if (( rc == 75 )); then
      python3 /opt/omarchy/src/state.py status configure 'Applying staged guest settings with a graceful ACPI stop/start.' reboot
      stop_runtime
      wait_runtime
      (( stopping != 0 )) && break
      fresh=N
      launch_runtime
    else
      python3 /opt/omarchy/src/state.py supervisor-failure configure
      # Keep the gateway and any running console for diagnosis; no automatic retry.
    fi
  elif [[ $ended == "$runtime_pid" ]]; then
    runtime_pid=""
    if [[ -n $worker_pid ]]; then
      kill -TERM "$worker_pid" 2>/dev/null || true
      wait "$worker_pid" 2>/dev/null || true
      worker_pid=""
    fi
    if (( rc == 0 )); then
      # A deliberate guest poweroff follows Docker's configured restart policy.
      exit 0
    fi
    # Preserve a more precise download/provisioning error already recorded.
    python3 /opt/omarchy/src/state.py supervisor-failure runtime
  elif [[ $ended == "$caddy_pid" ]]; then
    caddy_pid=""
    python3 /opt/omarchy/src/state.py fail gateway
    [[ -z $worker_pid ]] || kill -TERM "$worker_pid" 2>/dev/null || true
    worker_pid=""
    # A missing gateway cannot provide authenticated diagnosis. Shut down safely.
    exit 1
  fi
done
exit 0
