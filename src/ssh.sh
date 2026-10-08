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
