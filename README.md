# Omarchy in Docker

Run a real, persistent **x86-64 Omarchy virtual machine** inside Docker and access its stock Hyprland desktop from a browser. The container manages QEMU, unattended installation, authenticated HTTPS access, and guest remoting; Omarchy keeps its own kernel, Btrfs filesystem, applications, systemd, and Docker daemon.

This is **not** an Omarchy root filesystem running directly in a container, a replacement X11 desktop, or a multi-user desktop service. Use a separate instance and storage volume for each owner.

> **Qualification status:** this is a locally buildable implementation with substantial Windows/KVM runtime evidence, not a fully qualified cross-platform release. Browser desktop/keyboard behavior has been exercised in isolated Chromium; clipboard, audio, microphone, and webcam have backend evidence, but physical browser-device qualification remains incomplete. The webcam backend now passes active delivery, privacy clearing, reconnect, remoting restart, and guest reboot. Read [Current verification](#current-verification) before depending on media or compatibility-host support.

## Contents

- [Architecture](#architecture)
- [Host requirements](#host-requirements)
- [Desktop performance and Windows graphics](#desktop-performance-and-windows-graphics)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Using the desktop](#using-the-desktop)
- [Lifecycle, updates, and credentials](#lifecycle-updates-and-credentials)
- [Persistence and backup](#persistence-and-backup)
- [Security model](#security-model)
- [Troubleshooting](#troubleshooting)
- [Current verification](#current-verification)
- [Development and tests](#development-and-tests)
- [Repository map and upstream projects](#repository-map-and-upstream-projects)

[REQUIREMENTS.md](REQUIREMENTS.md) is the detailed implementation contract and operator guide, including acceptance criteria, backup/restore commands, and the complete evidence record. This README is the practical entry point.

## Architecture

```mermaid
flowchart LR
    B[Browser] -->|HTTPS and Basic authentication| C[Caddy gateway]
    C -->|Desktop WebSocket| S[Selkies in Omarchy]
    C -->|Boot and recovery console| N[noVNC]
    N --> Q[QEMU virtual machine]
    Q --> H[Stock Omarchy and Hyprland]
    S --- H
    V[Persistent storage volume] --- Q
    V --- C
    F[Host shared directory] -->|9p mount| H
```

- One public TLS endpoint provides the launch/status page, normal desktop, and boot/recovery console.
- The primary profile uses KVM and software-rendered guest graphics. Docker GPU passthrough is not required.
- The guest starts through the stock `omarchy.desktop` session. It is not replaced by Selkies' compositor.
- The container image carries the pinned remoting package. The official Omarchy ISO is downloaded and verified on first installation, not redistributed as a preinstalled disk.
- A named volume retains the disk, firmware state, installation checkpoint, management keys, and TLS CA across container replacement.
- Host sharing uses a dedicated directory, not the host Docker socket or physical USB/Bluetooth passthrough.

## Host requirements

| Host | Profile | Status and prerequisites |
|---|---|---|
| Windows 11 x86-64 | Docker Desktop Linux containers, WSL2, KVM override | Primary target; runtime evidence exists on the validation machine. Docker must expose usable nested `/dev/kvm`; Docker Desktop alone does not guarantee that. |
| Windows 11 x86-64 with WSL GPU access | KVM plus `compose.wsl-gpu.yml`, dedicated `wsl-gpu` image | Opt-in accelerated rendering demonstrated on AMD Radeon; requires `/dev/dxg` and matching WSL D3D12 libraries. Full performance/media qualification remains open. |
| Linux x86-64 | Docker Engine and KVM override | Primary target; no native Linux-host runtime qualification is recorded. Requires usable `/dev/kvm`. |
| Linux x86-64 with a render device | KVM plus GPU override | Optional and unverified; not supported on Windows/WSL or non-x86-64 hosts. |
| macOS, Intel or Apple Silicon | Portable profile with TCG | Experimental and unverified; runs the x86 guest under CPU emulation without a primary-host performance promise. |
| Linux ARM64 | Portable profile with TCG | Experimental and unverified; an ARM64 image build is not evidence of a working ARM64-host guest. |

You need:

- Git, a running Docker engine, and current Docker Compose v2 supporting [`env_file.format: raw`](https://docs.docker.com/reference/compose-file/services/#format).
- Enough Docker-visible memory for the configured guest **plus** container/host overhead. Defaults are 4 virtual CPUs, 8 GiB guest RAM, and a 64 GiB virtual disk; these are defaults, not a measured minimum host specification.
- Disk space for the installer, growing guest disk, packages, and any backups. The qcow2 capacity is not preallocated host usage.
- Network access to the pinned image/package/ISO sources and guest package repositories during installation.
- One stable LAN DNS name or IP for browser access, plus control of client certificate trust and the relevant host/LAN firewall rules.

The KVM profile checks the actual device ioctl and fails explicitly when KVM is unavailable. It does not silently fall back to TCG. On ARM hosts, build the native container architecture; do not add `platform: linux/amd64` and introduce a second emulation layer.

## Desktop performance and Windows graphics

**Windows GPU-accelerated guest rendering is implemented as an opt-in profile.** On the validation machine, stock Omarchy/Hyprland and the browser capture path report `virgl (D3D12 (AMD Radeon(TM) Graphics))`. The ordinary KVM profile remains software-rendered; `compose.gpu.yml` remains native-Linux-only.

The Windows path uses WSL's `/dev/dxg`, a private Debian-compatible Mesa D3D12/virglrenderer stack, and patched QEMU surfaceless EGL with `virtio-vga-gl`. It is shared GPU acceleration through a virtual GPU, **not exclusive PCI/VFIO passthrough**, CUDA, Vulkan/Venus, zero-copy capture, or hardware video encoding. Adding `--gpus all` to the standard image does not implement this path.

The accelerated desktop sustained approximately 60 presentation submissions/s in an isolated 60 FPS workload. That is not full faster-desktop acceptance: latency, repeated balanced comparisons, physical Windows browsers/LAN, geometry and media gates still apply. **The shipped stream cap remains 30 FPS and encoding remains software x264.** The 60 FPS/1280×720 overrides were confined to a disposable guest clone; no personal guest disk or deployment configuration was changed.

See the [graphics design, measured comparisons and acceptance gates](REQUIREMENTS.md#desktop-performance-and-windows-graphics-backend), [new GPU evidence](validation/windows-wsl-gpu.json), and [actual accelerated workload](validation/windows-wsl-gpu-workload.png). The [earlier software evaluation](validation/windows-graphics-evaluation.json) is retained separately. Both evaluations use isolated Linux Chromium on loopback, not a physical Windows browser or LAN client. Client-attachment geometry reconciliation and the existing webcam defect remain open.

## Quick start

These steps are for a **new checkout and new dedicated guest volume**. Do not overwrite an existing `.env`, replace an existing deployment's identity, or attach an unknown disk.

### 1. Clone into a Docker-accessible directory

```text
git clone https://github.com/lvmiller/omarchy-docker.git
cd omarchy-docker
docker version
docker compose version
```

Use GitHub credentials with repository access if the repository is private. On Windows, prefer a local drive for bind-mounted files. A mapped SMB drive accepted the build context on the validation host but could not supply Docker bind mounts; a successful build does not prove mount access.

### 2. Create local configuration and secret directories

**PowerShell:**

```powershell
Copy-Item .env.example .env
New-Item -ItemType Directory -Path secrets, shared
```

Restrict the `secrets` directory with Windows ACLs to the intended owner and necessary system/administrator accounts. Unix permission commands are not a substitute for Windows ACLs.

**POSIX shell:**

```sh
cp .env.example .env
mkdir -p secrets shared
chmod 700 secrets
```

Using a private editor, create these two files with **different, nonempty passwords**:

| File | Used for |
|---|---|
| `secrets/web_password` | Browser HTTP Basic authentication at the gateway, desktop, and recovery console |
| `secrets/guest_password` | Initial Linux account provisioning and the guest's login, lock screen, and sudo password |

Save one UTF-8 line without a byte-order mark, containing **1–256 bytes** before its optional final LF or CRLF. The limit counts encoded bytes, not characters, and applies to both passwords so gateway, recovery-console and Linux-account hashing agree. Embedded line breaks, NUL and BOM are rejected; spaces and punctuation are preserved. Preflight identifies the invalid web or guest file before writing persistent storage. Do not put actual passwords in `.env`, commands, Git, screenshots, or issue reports. There are **no shipped default passwords**.

On POSIX hosts, also restrict the files after creating them:

```sh
chmod 600 secrets/guest_password secrets/web_password
```

Edit `.env` and set `TLS_HOST` to the exact reachable DNS name or IP clients will use, without `https://`, a path, or a port. Review `USERNAME`, `TZ`, and `KEYBOARD` before the first installation; they become installation identity settings. The default guest name is `omarchy`, not the host account name.

**Windows note:** set `USERNAME` explicitly in `.env`. The project uses a raw environment file to avoid inheriting Windows' ambient `USERNAME` as the guest identity. Do not surround values with shell-style quotes; raw values are passed literally.

### 3. Build and select one launch profile

```text
docker build -t omarchy-docker:local .
```

**Primary Windows/Linux x86-64 KVM profile:**

```text
docker compose -f compose.yml -f compose.kvm.yml config --quiet
docker compose -f compose.yml -f compose.kvm.yml up -d
docker compose -f compose.yml -f compose.kvm.yml logs --follow omarchy
```

**Experimental portable profile:**

```text
docker compose -f compose.yml config --quiet
docker compose -f compose.yml up -d
```

This deliberately selects `KVM=N` and x86 guest CPU emulation. Do not use it to mask a failed KVM prerequisite on a primary host.

**Optional native Linux x86-64 GPU profile:**

Set `RENDERNODE` in `.env` to the intended render device, then use:

```text
docker compose -f compose.yml -f compose.kvm.yml -f compose.gpu.yml config --quiet
docker compose -f compose.yml -f compose.kvm.yml -f compose.gpu.yml up -d
```

This optional profile changes the guest graphics environment; remoting still uses software encoding. The ordinary KVM profile maps no `/dev/dri` device.

**Opt-in Windows x86-64/WSL2 GPU profile:**

Use a current Windows graphics driver and WSL2/Docker Desktop exposing `/dev/dxg`, usable KVM, and `/usr/lib/wsl/lib/libd3d12.so` plus `libdxcore.so` to the Docker daemon. Set `GPU_ADAPTER` in `.env` to an adapter-name substring; `Radeon` is the profile default and the tested hardware. Other adapters/drivers are not qualified.

```text
docker build --target wsl-gpu --build-arg BUILD_JOBS=4 -t omarchy-docker:wsl-gpu .
docker compose -f compose.yml -f compose.kvm.yml -f compose.wsl-gpu.yml config --quiet
docker compose -f compose.yml -f compose.kvm.yml -f compose.wsl-gpu.yml up -d
```

The optional build compiles pinned Mesa, virglrenderer and QEMU; the ordinary build does not. Lower `BUILD_JOBS` if build memory is constrained. The profile mounts the daemon-side `/usr/lib/wsl` read-only and maps `/dev/dxg`; it does not fabricate a `/dev/dri` node or require the NVIDIA container toolkit.

**Existing deployment:** stop its current container first, preserve the project name/volume and identity, and append every existing private Compose override to the commands above. Explicit `-f` arguments replace the `.env`/`COMPOSE_FILE` file list; omitting a private override can select different secrets or shared paths. Never start two containers against one guest disk and never use `down -v` to switch profiles.

Startup proves the selected hardware EGL renderer, shared contexts, VirGL capabilities, resource transfers and fences before starting QEMU. Missing devices/libraries, the standard image, a wrong adapter, or failed/software rendering produce an explicit failure, not silent CPU fallback. The implementation also fixes a Mesa D3D12 fence deadlock when cleanup allocates file descriptor zero; normal QEMU/guest shutdown is retained.

**Rollback:** stop using the Windows GPU file set, then start the ordinary `compose.yml` + `compose.kvm.yml` set with the same project, storage and private overrides. This selects `omarchy-docker:local`, `GPU=N` and the default `GPU_BACKEND=drm`. The existing guest helper restores software-rendering settings; changing graphics mode can require a controlled guest reboot. GPU→software→GPU switching was exercised on the same disposable disk.

**Keep the same Compose file set and project name for subsequent commands.** The remaining examples use the KVM file set; substitute your portable/GPU set if different. If you use `-p NAME`, repeat it consistently: changing the project name normally selects a different named volume. Do not launch several profiles against the same guest storage concurrently.

### 4. Export and explicitly trust the public CA

Once Caddy has started, export its public root certificate:

```text
docker compose -f compose.yml -f compose.kvm.yml cp omarchy:/storage/tls/caddy/pki/authorities/local/root.crt ./omarchy-root.crt
```

Manually import that certificate into the intended client's trusted root store. Use your operating system/browser's certificate-management procedure; some browsers have a separate trust store. Verify that it is the certificate exported from your own instance before granting trust. Never distribute the CA private key.

Then open `https://<TLS_HOST>:<HTTPS_PORT>/` using the values in `.env` (port `8006` by default), and sign in with `WEB_USERNAME` and the contents of `secrets/web_password`. For IPv6, keep `TLS_HOST` unbracketed in `.env` (for example, `TLS_HOST=fd00::1`) but bracket the address in the browser URL: `https://[fd00::1]:8006/`. IPv6 URL canonicalization is tested; a real IPv6 LAN client remains unverified.

Do **not** bypass a certificate warning, disable TLS checks, or expose the service over plain HTTP to obtain browser media access. Clipboard, microphone, and camera APIs remain subject to browser secure-context and permission requirements. Backend protocol probes can trust the exported CA directly without changing a browser's trust store; that is not a bypass of browser security.

### 5. Wait for installation and open the desktop

On empty managed storage, startup downloads and verifies the official ISO, performs unattended installation, removes installation media, provisions remoting, and performs a controlled guest restart. The page reports `download`, `install`, `configure`, and eventually `ready`; failures include a sanitized reason.

- **Open desktop** becomes available when the live guest is ready.
- **Boot / recovery console** is available during installation and recovery. Do not manually drive the installer during the automatic installation path.
- Initial installation can take time and needs network/package access. A running web page or container is not sufficient proof of guest readiness. Docker may report unhealthy while initial installation has not reached `ready`; inspect the reported phase rather than resetting storage.
- `Ctrl+C` stops `logs --follow`; it does not stop the detached container.

## Installer downloads and recovery

Interrupted downloads retain a partial file bound to the exact manifest URL, ISO version and SHA-256. Restarting resumes matching bytes; a server that refuses byte ranges triggers an explicit clean restart rather than unchecked appending. Only a complete SHA-256 match can promote media for installation. Transfers allow at most five attempts within a four-hour download deadline, with bounded connection and low-speed timeouts and HTTPS-only redirects.

A corrupt final ISO or mismatched partial binding fails closed; restart does not silently delete it. For a **disk-free `download` checkpoint only**, stop the instance and explicitly remove the known installer artifacts:

```text
docker compose -f compose.yml -f compose.kvm.yml stop omarchy
docker compose -f compose.yml -f compose.kvm.yml run --rm --no-deps --entrypoint python3 omarchy /opt/omarchy/src/installer.py repair
docker compose -f compose.yml -f compose.kvm.yml up -d
```

Preserve your actual file set, private overrides and project name. Repair takes the same exclusive storage claim and removes only `omarchy.iso`, its partial file and binding metadata. It preserves the checkpoint, installation identity and lock; it refuses any guest disk, later phase, symlinked artifact or running instance. It is not a reset or repair procedure for an installed guest.

### Optional shared ISO cache

For repeated installations, place the pinned official ISO in a pre-existing cache directory as `<iso.sha256 from versions.json>.iso`. Set `INSTALLER_CACHE_DIR` in `.env` to that directory's absolute, Docker-daemon-accessible path and append the cache overlay to the instance's normal Compose file set:

```text
docker compose -f compose.yml -f compose.kvm.yml -f compose.iso-cache.yml up -d
```

The directory is mounted **read-only** at `/installer-cache`; Compose will not create a missing host directory. A matching entry is copied into the instance's private installer area and SHA-256 verified before promotion. It is never hard-linked, moved, modified or automatically populated. A missing entry falls back to the pinned HTTPS download. A corrupt or nonregular entry fails explicitly rather than silently bypassing the cache; replace that entry before retrying, using the guarded repair above if necessary.

Different instances may share this ISO-only directory. Never share their writable `/storage`, guest disks, checkpoints or identity directories.

## Configuration

The committed [`.env.example`](.env.example) is the operator template. Never commit your populated `.env` or password files.

| Setting | Default | Meaning |
|---|---|---|
| `TLS_HOST` | Required | Exact client-reachable LAN DNS name or IP; no scheme, path, or port |
| `HTTPS_PORT` | `8006` | Public host HTTPS port, mapped to container port `8443` |
| `CPU_CORES` | `4` | Positive integer virtual CPU count |
| `RAM_SIZE` | `8G` | Guest memory in the upstream runtime's supported size syntax |
| `DISK_SIZE` | `64G` | Virtual disk capacity; existing disks can grow, not shrink; filesystem expansion is a separate guest operation |
| `USERNAME` | `omarchy` | First-install Linux account; lowercase, non-root username |
| `WEB_USERNAME` | `omarchy` | Separate browser Basic-auth account; may differ from the Linux account |
| `TZ` | `UTC` | First-install IANA time zone |
| `KEYBOARD` | `us` | First-install keyboard layout |
| `RENDERNODE` | `/dev/dri/renderD128` | Render node for the optional Linux GPU profile only |
| `GPU_ADAPTER` | `Radeon` in Windows GPU profile | Case-insensitive adapter-name substring; startup verifies the actual selected hardware renderer |

Compose supplies `PASSWORD_FILE=/run/secrets/guest_password` and `WEB_PASSWORD_FILE=/run/secrets/web_password` from the local secret files. `KVM`, `GPU` and `GPU_BACKEND` are chosen by the Compose overrides rather than edited as free-form runtime settings. `GPU_BACKEND=drm` is the ordinary/native-Linux default; only the Windows GPU override selects `wsl-d3d12` with `GPU=Y`.

After initialization, changes to `USERNAME`, `TZ`, or `KEYBOARD` are rejected rather than resetting the guest. For an intentionally different installation identity, use a separately configured instance and fresh dedicated volume; do not delete the existing volume as a routine configuration step.

## Using the desktop

### Browser login versus guest login

The browser's HTTP authentication prompt uses the **web** account. The Linux lock screen and sudo use the **guest** account. Matching default usernames do not make their passwords interchangeable.

The installed guest autologins its configured user into the stock Omarchy session. Screen locking remains enabled. If a lock screen is visible, unlock it before judging whether desktop shortcuts work. The current Omarchy lock surface can be integrated into Quickshell; absence of a `hyprlock` process alone does not prove that the desktop is unlocked.

### Super shortcuts without using the host Windows/Command key

Open **Super key** at the bottom right of the normal `/desktop/` client:

| Selection | Behavior |
|---|---|
| **F8** | Default alternate Super modifier. Hold F8 while pressing the usual Omarchy shortcut. |
| **F9** | Use F9 as the alternate modifier instead. |
| **Off** | F8 and F9 keep their ordinary function-key behavior. |

For example, **F8+Enter** opens the stock terminal and **F8+2** switches to workspace 2. Click the desktop first. This is a held modifier, not a sticky toggle; laptops may need **Fn** to send an actual function key.

The selection persists in this browser/profile's local storage for the current origin. A different hostname, port, browser, or profile has its own setting. Blocked storage produces a session-only notice. Guest Super bindings are not rewritten, and the selector does not apply to the recovery console.

Fullscreen and Keyboard Lock are not required for this alternate key. The **physical Windows/Command key can still trigger the host OS**; web pages cannot guarantee interception of reserved shortcuts such as Windows+L or Ctrl+Alt+Delete.

![Actual Chromium desktop smoke showing the stock terminal and Super-key selector](validation/windows-super-key.png)

### Clipboard, sound, microphone, and camera

Use the native Selkies desktop controls for media and clipboard integration. The guest's playback path uses its actual PipeWire default-sink monitor; microphone forwarding uses the remoting service's virtual input path. The guest camera device is `/dev/video10`, named **BrowserWebcam**.

Microphone and camera capture start disabled. Enable them explicitly in the desktop client and grant the relevant browser permission. Permission denial or an untrusted origin is not something the container can override. Synthetic webcam backend checks now pass, but physical browser media behavior and permission/revocation handling remain unqualified; see [Current verification](#current-verification).

### Host files and guest Docker

Files in the host's `shared/` directory appear at `~/Shared` in the guest, backed by `/mnt/host`. This mount is the documented host-file exchange path. Host permissions and a read-only bind mount remain authoritative. Do not broadly change host ownership or permissions to work around a sharing error.

Selkies session sharing is disabled. Browser upload/download is a separate [upstream setting](https://github.com/selkies-project/selkies/blob/2.0.0/src/selkies/settings.py), `file_transfers`, which the launcher leaves at its upstream defaults; do not treat `--enable-sharing=false` as a file-transfer restriction. Browser file transfers are not end-to-end qualified here.

Ordinary Docker workloads run against the **guest's** Docker daemon. The guest user belongs to the guest `docker` group, which grants root-equivalent privileges **inside the VM**. No host Docker socket is mounted.

## Lifecycle, updates, and credentials

The following commands use the KVM profile. Preserve your actual profile, project name, local overrides, and storage volume.

### Inspect or stop the instance

```text
docker compose -f compose.yml -f compose.kvm.yml ps
docker compose -f compose.yml -f compose.kvm.yml logs --tail 100 omarchy
docker compose -f compose.yml -f compose.kvm.yml exec omarchy cat /run/omarchy/web/status.json
docker compose -f compose.yml -f compose.kvm.yml stop
```

The last command intentionally stops the instance. Startup again uses `up -d`. The service has a two-minute stop grace period and `restart: unless-stopped`; use Compose `stop` when you want it to remain off, rather than relying on guest poweroff.

To remove the container while retaining its guest volume:

```text
docker compose -f compose.yml -f compose.kvm.yml down
```

**Do not add `-v` unless you deliberately intend to destroy the guest's persistent volume.** Do not use volume pruning as a repair procedure.

### Update the container code

Save work in the guest first; recreating the container restarts the VM and closes running applications.

```text
git pull --ff-only
docker compose -f compose.yml -f compose.kvm.yml build
docker compose -f compose.yml -f compose.kvm.yml up -d --force-recreate
```

Keep the same project/volume. Container updates do not reinstall or roll back the guest. Browser keyboard assets and runtime web credentials are reconciled on existing guests. Refresh the browser after an update.

### Update Omarchy itself

Run the supported updater **inside the guest terminal**:

```text
omarchy update
```

Follow its snapshot/reboot guidance. Do not substitute a bare package-manager upgrade or disable safeguards. Matching headers and DKMS are installed for the virtual camera, but post-kernel-upgrade remoting/media continuity remains a release gate. If health fails after an update, preserve the disk and diagnose through recovery rather than reinitializing storage.

### Rotate web credentials or change the public URL

1. Privately update `secrets/web_password` and, if needed, `WEB_USERNAME`, `TLS_HOST`, or `HTTPS_PORT` in `.env`.
2. Save guest work, then recreate with your selected Compose file set:

   ```text
   docker compose -f compose.yml -f compose.kvm.yml up -d --force-recreate
   ```

3. Open the exact new URL and authenticate with the new web credentials. Update client DNS/firewall configuration if necessary. Browsers may cache old HTTP-auth credentials; close the authenticated session or use a fresh browser session if the old login keeps being retried.

On a ready installation, web credential reconciliation does not require the Linux password and does not change it. The shipped Compose definition still requires the `secrets/guest_password` mount source to exist; it may be empty after durable readiness. Changing that file later does **not** rotate the installed Linux password; use the guest's normal password-management tools for that.

## Persistence and backup

The Compose volume is named `omarchy-storage` within the project, normally materialized as `<project>_omarchy-storage` by Docker. It contains:

- `data.qcow2`: the managed guest disk;
- UEFI variables/firmware state;
- installation metadata and installer cache;
- management SSH keys and pinned guest-host trust;
- persistent TLS CA data, including its private key.

The guest disk is intentionally **unencrypted** for unattended boot. Protect the Docker storage, secret files, and backups with host access controls and encryption where appropriate. Never run two containers against the same disk; the storage lock rejects a second writer.

For a consistent backup:

1. Stop the source instance and confirm it is stopped.
2. Back up the **whole storage volume**, not just the qcow2 file. A live disk copy is not a consistent backup.
3. Back up `shared/` separately; it is outside the volume. Securely preserve the deployment configuration and credentials needed for recovery.
4. Test restoration into a **different** project and fresh named volume. Keep the source untouched, retain the expected guest identity/CA, and avoid a host-port collision.

Use the [complete PowerShell/POSIX backup and restore procedures](REQUIREMENTS.md#offline-backup-and-restore). Those procedures include safeguards for selecting the intended source and refusing an already-existing restore target.

## Security model

- Intended for an owner-controlled LAN, not an unaudited public-Internet deployment or multi-tenant service.
- Every public route requires Basic authentication over HTTPS, including status, static assets, the desktop, and recovery-console WebSockets.
- Only the configured host HTTPS port is published. Raw SSH, remoting, VNC, QMP, and plain HTTP are not published. Recovery VNC is loopback-bound inside the container.
- Nonempty browser Origins must exactly match the configured public origin; `Origin: null` is rejected. Use the configured hostname/IP and port consistently.
- The container does not install host/browser trust, supply DNS, or open host firewall rules. Client CA trust and LAN exposure are explicit operator responsibilities.
- No privileged-container mode, host Docker socket, physical USB/Bluetooth passthrough, or arbitrary user-supplied QEMU-command interface is part of the deployment contract.
- The unencrypted guest disk and CA/management private keys make storage volumes and backups sensitive. The public root certificate is safe to export, but trusting it is still a security decision.
- `.env`, `secrets/`, `shared/`, disk images, exported certificates, and image archives are ignored by Git. Ignore rules are not access controls; inspect changes before committing and never post credentials or private keys with diagnostics.

## Troubleshooting

| Symptom | Check or action |
|---|---|
| Compose rejects `format: raw` | Upgrade to a current Compose v2 supporting the raw environment-file format; do not remove it and accidentally reintroduce the Windows `USERNAME` collision. |
| Missing `TLS_HOST` or an Origin rejection | Set a reachable name/IP without scheme/path/port, use the exact configured public URL, and recreate after changing it. |
| KVM missing or unusable | Check virtualization support and the device exposed to Docker/WSL2. The primary profile must have real KVM; TCG is a separate experimental choice, not an automatic fix. |
| Windows GPU preflight fails | Use the `wsl-gpu` image and Windows GPU override, not `compose.gpu.yml`. Check daemon-visible `/dev/dxg`, the read-only matching `/usr/lib/wsl` mount, and `GPU_ADAPTER`. A failed hardware/adapter/fence probe must be resolved, not bypassed by deleting the guard or mixing foreign Mesa libraries into the image. |
| Secret/shared bind mount fails on Windows | Check that the paths exist and Docker can access them. Prefer a local drive or an explicit private Compose path override over a mapped SMB drive. |
| TLS warning or unavailable browser media API | Export the public CA from this instance, explicitly trust it in the correct client store, and use the matching URL. Never disable certificate verification. |
| Browser authentication fails | Use `WEB_USERNAME` and `web_password`, not the Linux account/password. Check accidental whitespace/encoding in the secret and cached browser credentials. There is no default password. |
| Guest lock screen rejects a password | Use the installed Linux account's current password. Editing `guest_password` after installation does not reset it. |
| Super shortcut reaches Windows/macOS | Use the bottom-right selector and hold F8 or F9 instead of the physical Windows/Command key; click the desktop first and check Fn behavior. |
| Shortcut does nothing or the screen looks blank | Check whether the actual guest is locked/asleep and unlock it first. A missing `hyprlock` process is not proof of an unlocked session. Use the recovery console if needed. |
| Container is running but desktop is unavailable | Read the launch-page phase, `/run/omarchy/web/status.json`, and service logs. Readiness requires the real guest/session/remoting checks, not merely an HTTP server. |
| Unknown disk, changed identity, or storage lock error | Stop and verify project name, mounted storage, original identity settings, and other running instances. Do not delete checkpoints, disks, or locks to bypass the safeguard. |
| Installation was interrupted | Restart to retry the recorded phase. If it reports a preserved-disk recovery error, use the console and diagnostics; restart is not permission to reformat. |
| Clipboard/audio/microphone/camera fails | Check secure context, browser permissions, desktop toggles, and the qualification table. Older ready guests need `docker compose exec -it omarchy /opt/omarchy/src/camera-upgrade.sh`; the verified backend does not establish physical browser-device or permission behavior. |
| `~/Shared` cannot be written | Check the host directory, its ownership/ACLs, and whether the bind mount is read-only. Preserve the intended host permissions. |

For guest remoting diagnostics, run this **in the guest terminal**:

```text
systemctl --user status omarchy-remoting.service
journalctl --user -u omarchy-remoting.service -n 100 --no-pager
```

When reporting a problem, include host OS/architecture, Docker/Compose versions, selected profile, sanitized phase/errors, and whether the recovery console is reachable. Review logs before sharing; exclude passwords, `.env` contents, keys, and personal desktop data.

## Current verification

These labels describe **observed scope**, not a guarantee of complete acceptance. Full details and remaining scenarios are in the [acceptance table](REQUIREMENTS.md#acceptance-scenarios-and-release-status).

| Area | Evidence and remaining limit |
|---|---|
| Windows/KVM installation | Real KVM ioctl, unattended fresh install, stock software-rendered Hyprland, live remoting, and native guest Docker exercised. Does not qualify every Windows machine. |
| Windows GPU rendering | Private Mesa D3D12/VirGL/QEMU stack, stock accelerated Hyprland, changing browser video/input, noVNC framebuffer/input, clean shutdown and software rollback exercised on AMD Radeon. Clipboard and synthetic playback/microphone probes passed again in accelerated mode. Accelerated lock/unlock, full faster-desktop, physical media and other GPU/driver qualification remain open. [Evidence](validation/windows-wsl-gpu.json). |
| Browser desktop and Super selector | Real isolated Linux Chromium on the Windows Docker host rendered the guest, unlocked it, opened the terminal, switched workspaces, and exercised persistence/release/reconnect. No physical Windows-key interception or full daily-development qualification is claimed. [Evidence](validation/browser-super-key.json). |
| Clipboard | Authenticated WSS and actual Wayland clipboard tools round-tripped Unicode/multipart content and reconnect state. Browser permission/denial UI remains unverified. [Evidence](validation/backend-clipboard.json). |
| Playback and microphone | Real guest/backend paths passed synthetic signal, concurrent duplex, stop/resume, and disconnect checks. Physical speakers, microphone, browser permissions, and capture-track release remain unverified. [Evidence](validation/backend-audio.json). |
| Webcam | Synthetic 1280×720 changing frames pass at the real `/dev/video10` consumer on initial connection, same-socket restart, and reconnect with different patterns. Stop/disconnect produce ongoing black frames after the 1000 ms privacy timeout. The lifecycle also passes after remoting restart, guest reboot, and actual interactive stock-driver migration. Physical devices and browser permissions/revocation remain **unqualified**. [Current probe](validation/backend-webcam.json), [restart](validation/backend-webcam-after-remoting-restart.json), [reboot](validation/backend-webcam-after-guest-reboot.json), [migration](validation/camera-upgrade.json). |
| Sharing, persistence, and restore | Host-file round trip, read-only enforcement, recreation, offline volume restore, identity, and CA persistence have recorded Windows evidence. |
| Updates and recovery | Native update/reboot and recovery transport have evidence. The GPU run also exercised actual noVNC browser framebuffer/input and return to the same normal desktop session. Browser-console lock/unlock, a kernel-changing update with media continuity and full browser-media reconnect remain unverified. |
| Other hosts/browsers | Native Linux/GPU, macOS, Linux ARM64, Firefox/Safari compatibility, and another physical LAN client are not qualified. |

The keyboard browser smoke trusted the exported CA **only inside a disposable Chromium container**. It did not change Windows or the user's browser trust store and did not disable TLS validation.

The recorded multi-architecture OCI artifact is historical and predates later fixes/features. It is ignored by Git and is not a current release download. Build from the current source; image architecture metadata alone is not runtime proof.

## Development and tests

### Behavioral tests

Python behavior tests require Linux (`fcntl` storage locking). After building the image, use an isolated container without networking, KVM, secrets, or the live guest volume:

```text
docker create --name omarchy-tests --network none --entrypoint python3 omarchy-docker:local -m unittest discover -s /opt/omarchy/tests -v
docker cp ./tests omarchy-tests:/opt/omarchy/tests
docker start --attach omarchy-tests
docker inspect --format "{{.State.ExitCode}}" omarchy-tests
```

Use a different name if `omarchy-tests` already exists. Confirm the tests passed and the exit code is zero before removing **only that isolated test container and its anonymous volume**:

```text
docker rm -v omarchy-tests
```

The Super-key held-state tests require a Node.js version with the built-in test runner:

```text
node --test tests/test_keyboard.cjs
```

Twenty Python behavioral cases have passing results, including four graphics-mode/adapter boundaries. Six keyboard cases passed in the earlier keyboard change; they were not rerun for the graphics-only change. These tests protect state/configuration boundaries and keyboard transitions; they do not replace actual guest/browser/media acceptance runs.

### Backend integration probes

The probes in [`.omarchy-media/`](.omarchy-media/) require host Python with `websocket-client` and `Pillow`, host FFmpeg, Docker access, and a ready **disposable** guest. Substitute the actual container name, public origin, web username, and private password-file path:

```text
python .omarchy-media/run.py --container TEST_CONTAINER --origin https://HOST:PORT --user WEB_USERNAME --password-file ./secrets/web_password --case clipboard
```

Use `--case audio` for playback/microphone or `--case webcam` for the virtual camera. These probes change clipboard contents and exercise real media devices; do not run them against an active personal desktop. They explicitly validate TLS against an exported public CA and write measured outcomes under `validation/`. A failure record is not passing evidence.

### Native and multi-platform builds

Normal local builds use the host's native container architecture. For an OCI archive containing both supported image architectures, see the [isolated Buildx export procedure](REQUIREMENTS.md#multi-architecture-delivery). No registry publication or cloud/self-hosted CI is configured by this repository.

Keep behavioral changes accompanied by relevant tests and observed smoke evidence. Preserve installation/storage safeguards and the stock desktop; do not substitute a different desktop, weaken TLS, or mark unexercised acceptance scenarios as passed.

## Repository map and upstream projects

| Path | Purpose |
|---|---|
| `Dockerfile`, `versions.json` | Pinned runtime, gateway, installer, and remoting dependencies; image assembly |
| `compose*.yml`, `.env.example` | Portable/KVM/GPU profiles and operator configuration template |
| `graphics/` | Optional pinned Windows D3D12/VirGL/QEMU build and executable EGL/resource/fence preflight |
| `src/` | Container lifecycle, persistent state, installation seed, management SSH, QMP, and health checks |
| `guest/` | Stock-session provisioning and runtime graphics, camera, credentials, and keyboard-asset reconciliation |
| `web/` | Launch/status page and the native desktop's alternate Super-key extension |
| `templates/`, `patches/` | Gateway/install templates and version-pinned upstream security/integration patches |
| `tests/` | Python state/configuration and Node keyboard behavior tests |
| `.omarchy-media/` | Executable backend clipboard/audio/microphone/webcam probes |
| `validation/` | Nonsecret measured outcomes and actual screenshots, including failures and explicit limits |
| `REQUIREMENTS.md` | Detailed product contract, operator procedures, and acceptance/evidence record |

Core upstream components are [Omarchy](https://github.com/basecamp/omarchy), [qemus/QEMU runtime](https://github.com/qemus/qemu), [Selkies](https://github.com/selkies-project/selkies), and [Caddy](https://github.com/caddyserver/caddy). Initial pins are Omarchy ISO **4.0.4**, runtime **7.50**, Selkies **2.0.0**, and Caddy **2.11.7**; exact artifact digests live in [`versions.json`](versions.json). Those initial pins do not roll an explicitly updated guest back to its original packages.

Upstream components retain their respective licenses. The image copies the runtime, Caddy, and Selkies license notices into `/usr/share/licenses/omarchy-docker`; the optional Windows graphics stack includes its notices under `/opt/omarchy/graphics/share/licenses`. No separate top-level project license file is currently supplied; this README does not grant a new license.
