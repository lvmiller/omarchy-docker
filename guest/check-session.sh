#!/usr/bin/env bash
set -euo pipefail
uid=$(id -u)
export XDG_RUNTIME_DIR="/run/user/$uid"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
systemctl --user is-active --quiet graphical-session.target
systemctl --user is-active --quiet omarchy-remoting.service
pgrep -u "$uid" -x Hyprland >/dev/null
wayland=""
while IFS= read -r line; do
  [[ $line != WAYLAND_DISPLAY=* ]] || wayland=${line#WAYLAND_DISPLAY=}
done < <(systemctl --user show-environment)
[[ -n $wayland ]]
[[ $wayland == /* ]] || wayland="$XDG_RUNTIME_DIR/$wayland"
[[ -S $wayland ]]
[[ -d /sys/module/v4l2loopback && -c /dev/video10 && -r /dev/video10 && -w /dev/video10 ]]
[[ $(findmnt -n -o FSTYPE /) == btrfs ]]
systemctl --user is-active --quiet pipewire.service pipewire-pulse.service wireplumber.service
pactl get-default-sink >/dev/null
