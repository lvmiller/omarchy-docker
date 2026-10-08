#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ $EUID == 0 ]] || exit 1
username=$1
[[ $username =~ ^[a-z_][a-z0-9_-]{0,31}$ && $username != root ]] || exit 1
home=$(getent passwd "$username" | cut -d: -f6)
uid=$(id -u "$username")
base=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
marker=/var/lib/omarchy-docker
[[ ! -e $marker/staged-boot-id ]] || exit 0
install -d -m 755 "$marker"

# The ISO protects full upgrades with an Omarchy transaction hook. Invoke its
# supported system-package updater, never set OMARCHY_ALLOW_DIRECT_PACMAN.
OMARCHY_UPDATE_UNATTENDED=1 omarchy update system pkgs
pacman -S --noconfirm --needed linux-omarchy-headers v4l2loopback-dkms v4l-utils
sha=$(jq -r .selkies.sha256 "$base/versions.json")
printf '%s  %s\n' "$sha" "$base/payload/selkies.pkg.tar.zst" | sha256sum --check --strict
pacman -U --noconfirm "$base/payload/selkies.pkg.tar.zst"

install -d -m 755 /etc/sddm.conf.d /etc/modules-load.d /etc/modprobe.d
printf '[Autologin]\nUser=%s\nSession=omarchy.desktop\n' "$username" > /etc/sddm.conf.d/autologin.conf
printf 'v4l2loopback\n' > /etc/modules-load.d/omarchy-browser-camera.conf
printf 'options v4l2loopback devices=1 video_nr=10 card_label=BrowserWebcam exclusive_caps=1\n' > /etc/modprobe.d/omarchy-browser-camera.conf
usermod -aG video,docker "$username"

install -m 755 "$base/guest/start-remoting.sh" /usr/local/bin/omarchy-start-remoting
install -m 755 "$base/guest/check-session.sh" /usr/local/bin/omarchy-check-session
install -m 755 "$base/guest/complete-provisioning.sh" /usr/local/bin/omarchy-complete-provisioning
install -m 755 "$base/guest/reconcile-remoting.py" /usr/local/bin/omarchy-reconcile-remoting
install -m 755 "$base/guest/reconcile-graphics.py" /usr/local/bin/omarchy-reconcile-graphics
install -m 644 "$base/guest/omarchy-remoting.service" /etc/systemd/user/omarchy-remoting.service
install -d -m 700 -o "$username" -g "$username" "$home/.config/omarchy-docker" "$home/.config/uwsm/env.d"

as_user() { runuser -u "$username" -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" "$@"; }
as_user systemctl --user daemon-reload
as_user systemctl --user enable pipewire.socket pipewire-pulse.socket wireplumber.service omarchy-remoting.service

# Keep the stock Hyprland session; only initialize its user-owned monitor extension.
install -m 644 -o "$username" -g "$username" "$base/guest/monitor.lua" "$home/.config/hypr/omarchy-docker-monitor.lua"
source_line='require("hypr.omarchy-docker-monitor")'
test -f "$home/.config/hypr/monitors.lua"
if ! grep -Fxq "$source_line" "$home/.config/hypr/monitors.lua"; then
  printf '\n%s\n' "$source_line" >> "$home/.config/hypr/monitors.lua"
fi

# Add restricted rules BEFORE removing the installer's broad SSH rule.
ufw allow from 10.203.0.1 to any port 22 proto tcp
ufw allow from 10.203.0.1 to any port 8080 proto tcp
if ufw status | grep -Eq '^22(/tcp)?[[:space:]]+ALLOW[[:space:]]+Anywhere'; then
  ufw --force delete allow ssh
fi
systemctl enable sshd.service

install -d -m 755 /mnt/host
if ! grep -Eq '^shared[[:space:]]+/mnt/host[[:space:]]' /etc/fstab; then
  printf 'shared /mnt/host 9p trans=virtio,version=9p2000.L,nofail,x-systemd.automount 0 0\n' >> /etc/fstab
fi
if [[ ! -e $home/Shared && ! -L $home/Shared ]]; then
  as_user ln -s /mnt/host "$home/Shared"
fi
systemctl daemon-reload
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
# Omarchy ignores physical power keys by default. QEMU's ACPI shutdown is that
# same event, so restore its poweroff action without changing screen locking.
install -d -m 755 /etc/systemd/logind.conf.d
printf '[Login]\nHandlePowerKey=poweroff\n' > /etc/systemd/logind.conf.d/90-omarchy-docker.conf
systemctl restart systemd-logind.service
printf '%s\n' "$username" > "$marker/username"
chmod 644 "$marker/username"
# Staging is complete; only a DIFFERENT observed boot ID may mark provisioning done.
cat /proc/sys/kernel/random/boot_id > "$marker/.staged-boot-id"
chmod 644 "$marker/.staged-boot-id"
mv "$marker/.staged-boot-id" "$marker/staged-boot-id"
sync -f "$marker"
