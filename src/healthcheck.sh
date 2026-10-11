#!/usr/bin/env bash
set -euo pipefail
[[ -r /run/omarchy/settings.sh && -r /storage/omarchy/state.json ]] || exit 1
[[ $(python3 /opt/omarchy/src/state.py phase) == ready ]] || exit 1
[[ $(jq -r .phase /run/omarchy/web/status.json) == ready ]] || exit 1
source /run/omarchy/settings.sh
# shellcheck source=src/ssh.sh
source /opt/omarchy/src/ssh.sh
# The bounded SSH check includes the stock session, not just a web-server process.
timeout -k 2 15 ssh "${ssh_options[@]}" "$USERNAME@127.0.0.1" /usr/local/bin/omarchy-check-session </dev/null
python3 /opt/omarchy/src/config.py desktop
