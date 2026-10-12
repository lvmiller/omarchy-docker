#!/usr/bin/env bash
# Internal library; management is always the private forwarded port.
ssh_options=(
  -i /storage/omarchy/ssh/id_ed25519 -p 22
  -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectionAttempts=1
  -o ConnectTimeout=5 -o ServerAliveInterval=5 -o ServerAliveCountMax=2
  -o UserKnownHostsFile=/storage/omarchy/ssh/known_hosts
  -o GlobalKnownHostsFile=/dev/null -o HostKeyAlias=omarchy-managed-guest
  -o StrictHostKeyChecking=yes -o LogLevel=ERROR
)
ssh_guest() {
  ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" "$@"
}
run_with_deadline() {
  local remaining=$1
  shift
  (( remaining > 0 )) || return 1
  # Reserve the hard-kill grace period inside the caller's deadline. For the
  # final seconds, kill directly at the deadline rather than extending it.
  if (( remaining > 5 )); then
    timeout -k 5 "$((remaining - 5))" "$@"
  else
    timeout -s KILL "$remaining" "$@"
  fi
}

check_session() {
  local remaining=$1
  local command_timeout=15 guest_grace=2 terminate_grace=5 connect_budget=5 lead_time=1
  local session_timeout timeout_options=()
  # SSH disconnect alone does not guarantee that a non-PTY remote command
  # exits. Reserve connection, local termination, and scheduling time so the
  # guest timeout can reap the command before local SSH termination begins.
  (( remaining > terminate_grace + connect_budget + lead_time )) || return 1
  session_timeout=$((remaining - terminate_grace - connect_budget - lead_time))
  (( session_timeout <= command_timeout )) || session_timeout=$command_timeout
  if (( remaining >= command_timeout + guest_grace + connect_budget + terminate_grace + lead_time )); then
    timeout_options=(-k "$guest_grace")
  else
    timeout_options=(-s KILL)
  fi
  run_with_deadline "$remaining" ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" \
    timeout "${timeout_options[@]}" "$session_timeout" /usr/local/bin/omarchy-check-session </dev/null
}

wait_for_session_readiness() {
  local deadline=$((SECONDS + $1)) remaining sleep_seconds
  shift
  while :; do
    remaining=$((deadline - SECONDS))
    (( remaining > 0 )) || return 1
    if check_session "$remaining"; then
      remaining=$((deadline - SECONDS))
      if (( remaining > 0 )) && run_with_deadline "$remaining" "$@"; then
        return 0
      fi
    fi
    remaining=$((deadline - SECONDS))
    (( remaining > 0 )) || return 1
    sleep_seconds=5
    (( remaining >= sleep_seconds )) || sleep_seconds=$remaining
    sleep "$sleep_seconds"
  done
}

wait_for_ssh() {
  local deadline=$((SECONDS + $1)) remaining attempt
  local candidate=/run/omarchy/known_hosts.candidate
  while (( SECONDS < deadline )); do
    if [[ ! -f /storage/omarchy/ssh/id_ed25519 ]]; then
      sleep 2
      continue
    fi
    remaining=$((deadline - SECONDS))
    attempt=15
    (( remaining >= attempt )) || attempt=$remaining
    if [[ -s /storage/omarchy/ssh/known_hosts ]]; then
      timeout "$attempt" ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" true && return 0
    else
      # The live ISO also listens on SSH. Never persist a host key from a failed
      # login: trust only the authenticated installed Btrfs system, not its ISO.
      rm -f "$candidate"
      if timeout "$attempt" ssh -o UserKnownHostsFile="$candidate" -o StrictHostKeyChecking=accept-new \
        "${ssh_options[@]}" "$USERNAME@127.0.0.1" \
        'test ! -d /run/archiso && test "$(findmnt -n -o FSTYPE /)" = btrfs'; then
        chmod 600 "$candidate"
        cp "$candidate" /storage/omarchy/ssh/.known_hosts.tmp
        mv /storage/omarchy/ssh/.known_hosts.tmp /storage/omarchy/ssh/known_hosts
        rm -f "$candidate"
        return 0
      fi
      rm -f "$candidate"
    fi
    sleep 2
  done
  return 1
}
sudo_guest() {
  local options=()
  [[ -z ${BOOTSTRAP_SOCKET:-} ]] || options=(-S "$BOOTSTRAP_SOCKET")
  # No interpolation of the password into a shell or process argument.
  { python3 /opt/omarchy/src/config.py guest-password; printf '\n'; } |
    ssh "${ssh_options[@]}" "${options[@]}" "$USERNAME@127.0.0.1" "sudo -S -p '' -- $1"
}
