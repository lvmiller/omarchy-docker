#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 ]]
marker=/var/lib/omarchy-docker
[[ $(cat "$marker/staged-boot-id") != $(cat /proc/sys/kernel/random/boot_id) ]]
username=$(cat "$marker/username")
runuser -u "$username" -- /usr/local/bin/omarchy-check-session
install -m 644 /dev/null "$marker/.provisioned"
mv "$marker/.provisioned" "$marker/provisioned"
sync -f "$marker"
