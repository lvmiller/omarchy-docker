#!/usr/bin/env bash
set -euo pipefail
: "${XDG_RUNTIME_DIR:?UWSM did not supply XDG_RUNTIME_DIR}"
: "${WAYLAND_DISPLAY:?UWSM did not supply WAYLAND_DISPLAY; check the stock graphical session}"
: "${DBUS_SESSION_BUS_ADDRESS:?UWSM did not supply the session bus}"
socket=$WAYLAND_DISPLAY
[[ $socket == /* ]] || socket="$XDG_RUNTIME_DIR/$socket"
[[ -S $socket ]] || { printf '%s\n' 'The actual UWSM Wayland socket is missing.' >&2; exit 1; }
[[ -c /dev/video10 && -w /dev/video10 ]] || { printf '%s\n' 'BrowserWebcam is missing or inaccessible; check DKMS and video group membership.' >&2; exit 1; }
sink=$(pactl get-default-sink)
[[ -n $sink ]] || { printf '%s\n' 'PipeWire has no default playback sink.' >&2; exit 1; }
exec selkies \
  --wayland=true --wayland-host-display="$WAYLAND_DISPLAY" --app-wayland-display="$WAYLAND_DISPLAY" \
  --public --port=8080 --subfolder=/desktop --mode=websockets --enable-dual-mode=false \
  --use-cpu=true --encoder=h264enc,jpeg --framerate=30,8-30 --enable-resize=false --second-screen=false \
  --audio-enabled=true --audio-device-name="$sink.monitor" \
  --microphone-enabled=true --webcam-enabled=true --webcam-device=/dev/video10 \
  --webcam-width=1280 --webcam-height=720 --webcam-pixel-format=I420 \
  --microphone-on-start=false --webcam-on-start=false \
  --mac-cmd-as-ctrl=false --command-enabled=false --enable-sharing=false --printing-enabled=false
