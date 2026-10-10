#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

progress() {
  printf '%s\n' "$1" > "$marker/progress"
  chmod 644 "$marker/progress"
}

file_sha256() {
  sha256sum "$1" | cut -d' ' -f1
}

installed_kernel() {
  local -a candidates=()
  while IFS= read -r path; do
    case "$path" in
      /usr/lib/modules/*)
        candidate=${path#/usr/lib/modules/}
        candidate=${candidate%%/*}
        [[ -d $modules_dir/$candidate ]] || continue
        if [[ " ${candidates[*]} " != *" $candidate "* ]]; then
          candidates+=("$candidate")
        fi
        ;;
    esac
  done < <(pacman -Qlq linux-omarchy)
  if (( ${#candidates[@]} != 1 )); then
    printf '%s\n' 'Unable to identify exactly one installed linux-omarchy kernel.' >&2
    return 1
  fi
  printf '%s\n' "${candidates[0]}"
}

installed_package() {
  local value
  value=$(pacman -Q "$1") || return 1
  [[ -n $value ]] || return 1
  printf '%s\n' "$value"
}

camera_policy_valid() {
  [[ $(jq -r '.identity.name' "$camera_manifest") == v4l2loopback-omarchy-dkms &&
     $(jq -r '.identity.version' "$camera_manifest") == "$(jq -r '.v4l2loopback.package_version' "$base/versions.json")" &&
     $(jq -r '.module_version' "$camera_manifest") == "$(jq -r '.v4l2loopback.module_version' "$base/versions.json")" &&
     $(jq -r '.source.commit' "$camera_manifest") == "$(jq -r '.v4l2loopback.commit' "$base/versions.json")" &&
     $(jq -r '.source.sha256' "$camera_manifest") == "$(jq -r '.v4l2loopback.sha256' "$base/versions.json")" ]]
}

package_receipt_valid() {
  local manifest_sha versions_sha camera_sha camera_name camera_version module_version kernel
  local kernel_package headers_package v4l_utils_package selkies_package camera_installed
  [[ -f $package_receipt && -f $camera_manifest && -f $camera_package ]] || return 1
  camera_policy_valid || return 1
  manifest_sha=$(file_sha256 "$camera_manifest")
  versions_sha=$(file_sha256 "$base/versions.json")
  camera_sha=$(file_sha256 "$camera_package")
  camera_name=$(jq -r '.identity.name' "$camera_manifest")
  camera_version=$(jq -r '.identity.version' "$camera_manifest")
  module_version=$(jq -r '.module_version' "$camera_manifest")
  [[ $camera_name == v4l2loopback-omarchy-dkms && $camera_version == 0.15.4.omarchy1-1 &&
     $module_version == 0.15.4-omarchy1 ]] || return 1
  [[ $(jq -r '.policy.manifest_sha256' "$package_receipt") == "$manifest_sha" &&
     $(jq -r '.policy.versions_sha256' "$package_receipt") == "$versions_sha" &&
     $(jq -r '.policy.camera_sha256' "$package_receipt") == "$camera_sha" &&
     $(jq -r '.camera.name' "$package_receipt") == "$camera_name" &&
     $(jq -r '.camera.version' "$package_receipt") == "$camera_version" &&
     $(jq -r '.camera.module_version' "$package_receipt") == "$module_version" ]] || return 1
  kernel=$(jq -r '.kernel' "$package_receipt")
  [[ -n $kernel && -d $modules_dir/$kernel ]] || return 1
  kernel_package=$(installed_package linux-omarchy) || return 1
  headers_package=$(installed_package linux-omarchy-headers) || return 1
  v4l_utils_package=$(installed_package v4l-utils) || return 1
  selkies_package=$(installed_package selkies) || return 1
  camera_installed=$(installed_package "$camera_name") || return 1
  [[ $kernel_package == "$(jq -r '.packages.kernel' "$package_receipt")" &&
     $headers_package == "$(jq -r '.packages.headers' "$package_receipt")" &&
     $v4l_utils_package == "$(jq -r '.packages.v4l_utils' "$package_receipt")" &&
     $selkies_package == "$(jq -r '.packages.selkies' "$package_receipt")" &&
     $camera_installed == "$(jq -r '.packages.camera' "$package_receipt")" ]] || return 1
  [[ $(modinfo -k "$kernel" -F version v4l2loopback) == "$module_version" ]]
}

write_package_receipt() {
  local kernel=$1 manifest_sha camera_sha camera_name camera_version module_version temporary
  local kernel_package headers_package v4l_utils_package selkies_package camera_installed
  manifest_sha=$(file_sha256 "$camera_manifest")
  camera_sha=$(file_sha256 "$camera_package")
  camera_name=$(jq -r '.identity.name' "$camera_manifest")
  camera_version=$(jq -r '.identity.version' "$camera_manifest")
  module_version=$(jq -r '.module_version' "$camera_manifest")
  kernel_package=$(installed_package linux-omarchy) || return 1
  headers_package=$(installed_package linux-omarchy-headers) || return 1
  v4l_utils_package=$(installed_package v4l-utils) || return 1
  selkies_package=$(installed_package selkies) || return 1
  camera_installed=$(installed_package "$camera_name") || return 1
  temporary=$(mktemp "$marker/.packages-receipt.XXXXXX")
  jq -n \
    --arg manifest_sha "$manifest_sha" --arg versions_sha "$(file_sha256 "$base/versions.json")" \
    --arg camera_sha "$camera_sha" \
    --arg camera_name "$camera_name" --arg camera_version "$camera_version" \
    --arg module_version "$module_version" --arg kernel "$kernel" \
    --arg kernel_package "$kernel_package" \
    --arg headers_package "$headers_package" \
    --arg v4l_utils_package "$v4l_utils_package" \
    --arg selkies_package "$selkies_package" \
    --arg camera_package "$camera_installed" \
    '{schema: 1,
      policy: {manifest_sha256: $manifest_sha, versions_sha256: $versions_sha, camera_sha256: $camera_sha},
      camera: {name: $camera_name, version: $camera_version, module_version: $module_version},
      kernel: $kernel,
      packages: {kernel: $kernel_package, headers: $headers_package, v4l_utils: $v4l_utils_package,
                 selkies: $selkies_package, camera: $camera_package}}' > "$temporary"
  chown root:root "$temporary"
  chmod 600 "$temporary"
  mv -f "$temporary" "$package_receipt"
  sync -f "$marker"
}

install_package_block() {
  local selkies_sha kernel camera_sha
  rm -f "$package_receipt"
  progress system-packages
  # The ISO protects full upgrades with an Omarchy transaction hook. Invoke its
  # supported system-package updater, never set OMARCHY_ALLOW_DIRECT_PACMAN.
  OMARCHY_UPDATE_UNATTENDED=1 omarchy update system pkgs
  progress remoting-packages
  pacman -S --noconfirm --needed linux-omarchy-headers v4l-utils
  selkies_sha=$(jq -r .selkies.sha256 "$base/versions.json")
  printf '%s  %s\n' "$selkies_sha" "$base/payload/selkies.pkg.tar.zst" | sha256sum --check --strict
  pacman -U --noconfirm "$base/payload/selkies.pkg.tar.zst"
  camera_sha=$(jq -r .sha256 "$camera_manifest")
  kernel=$(installed_kernel)
  python3 "$base/guest/reconcile-camera-module.py" \
    --package "$camera_package" --sha256 "$camera_sha" --kernel "$kernel"
  write_package_receipt "$kernel"
}

ensure_package_block() {
  camera_policy_valid
  package_receipt_valid || install_package_block
}

as_user() {
  runuser -u "$username" -- env XDG_RUNTIME_DIR="/run/user/$uid" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" "$@"
}

configure_session() {
  progress session-configure
  install -d -m 755 /etc/sddm.conf.d /etc/modules-load.d /etc/modprobe.d
  printf '[Autologin]\nUser=%s\nSession=omarchy.desktop\n' "$username" > /etc/sddm.conf.d/autologin.conf
  printf 'v4l2loopback\n' > /etc/modules-load.d/omarchy-browser-camera.conf
  printf 'options v4l2loopback devices=1 video_nr=10 card_label=BrowserWebcam exclusive_caps=1\n' > /etc/modprobe.d/omarchy-browser-camera.conf
  usermod -aG video,docker "$username"

  install -m 755 "$base/guest/start-remoting.sh" /usr/local/bin/omarchy-start-remoting
  install -m 755 "$base/guest/check-session.sh" /usr/local/bin/omarchy-check-session
  install -m 755 "$base/guest/complete-provisioning.sh" /usr/local/bin/omarchy-complete-provisioning
  install -m 755 "$base/guest/reconcile-camera-module.py" /usr/local/bin/omarchy-reconcile-camera-module
  install -m 755 "$base/guest/reconcile-remoting.py" /usr/local/bin/omarchy-reconcile-remoting
  install -m 755 "$base/guest/reconcile-graphics.py" /usr/local/bin/omarchy-reconcile-graphics
  install -m 644 "$base/guest/omarchy-remoting.service" /etc/systemd/user/omarchy-remoting.service
  install -d -m 700 -o "$username" -g "$username" "$home/.config/omarchy-docker" "$home/.config/uwsm/env.d"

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
}

main() {
  [[ $EUID == 0 ]] || exit 1
  username=$1
  [[ $username =~ ^[a-z_][a-z0-9_-]{0,31}$ && $username != root ]] || exit 1
  home=$(getent passwd "$username" | cut -d: -f6)
  uid=$(id -u "$username")
  base=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
  marker=/var/lib/omarchy-docker
  package_receipt=$marker/packages-receipt.json
  camera_manifest=$base/payload/camera-manifest.json
  camera_package=$base/payload/camera.pkg.tar.zst
  modules_dir=/usr/lib/modules
  install -d -m 755 "$marker"
  chown root:root "$marker"
  chmod 755 "$marker"

  # A complete session always requires an observed subsequent boot, regardless
  # of whether the durable package receipt is still valid.
  [[ ! -e $marker/staged-boot-id ]] || exit 0
  ensure_package_block
  configure_session
  printf '%s\n' "$username" > "$marker/username"
  chmod 644 "$marker/username"
  # Staging is complete; only a DIFFERENT observed boot ID may mark provisioning done.
  cat /proc/sys/kernel/random/boot_id > "$marker/.staged-boot-id"
  chmod 644 "$marker/.staged-boot-id"
  mv "$marker/.staged-boot-id" "$marker/staged-boot-id"
  rm -f "$marker/progress"
  sync -f "$marker"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  main "$@"
fi
