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

- Python 3.10+, a running Linux Docker daemon, and Docker Compose v2.30+; Git is needed only for the source-developer path. Private prerelease download requires a GitHub-authenticated client or browser/API access, and private images may require a separate registry login.
- Enough Docker-visible memory for the configured guest **plus** container/host overhead. Defaults are 4 virtual CPUs, 8 GiB guest RAM, and a 64 GiB virtual disk; these are defaults, not a measured minimum host specification.
- Disk space for the installer, growing guest disk, packages, and any backups. The qcow2 capacity is not preallocated host usage.
- Network access to the pinned image/package/ISO sources and guest package repositories during installation.
- One stable LAN DNS name or IP for browser access, plus control of client certificate trust and the relevant host/LAN firewall rules.

The KVM profile checks the actual device ioctl and fails explicitly when KVM is unavailable. It does not silently fall back to TCG. On ARM hosts, build the native container architecture; do not add `platform: linux/amd64` and introduce a second emulation layer.

## Desktop performance and Windows graphics

**Windows GPU-accelerated guest rendering is implemented as an opt-in profile.** On the validation machine, stock Omarchy/Hyprland and the browser capture path report `virgl (D3D12 (AMD Radeon(TM) Graphics))`. The ordinary KVM profile remains software-rendered; `compose.gpu.yml` remains native-Linux-only.

The Windows path uses WSL's `/dev/dxg`, a private Debian-compatible Mesa D3D12/virglrenderer stack, and patched QEMU surfaceless EGL with `virtio-vga-gl`. It is shared GPU acceleration through a virtual GPU, **not exclusive PCI/VFIO passthrough**, CUDA, Vulkan/Venus, zero-copy capture, or hardware video encoding. Adding `--gpus all` to the standard image does not implement this path.

The accelerated desktop sustained approximately 60 presentation submissions/s in an isolated 60 FPS workload. That is not full faster-desktop acceptance: latency, repeated balanced comparisons, physical Windows browsers/LAN, geometry and media gates still apply. **The shipped stream cap remains 30 FPS and encoding remains software x264.** The 60 FPS/1280×720 overrides were confined to a disposable guest clone; no personal guest disk or deployment configuration was changed.

See the [graphics design, measured comparisons and acceptance gates](REQUIREMENTS.md#desktop-performance-and-windows-graphics-backend), [GPU evidence](validation/windows-wsl-gpu.json), and [actual accelerated workload](validation/windows-wsl-gpu-workload.png). The [earlier software evaluation](validation/windows-graphics-evaluation.json) is retained separately. Both evaluations use isolated Linux Chromium on loopback, not a physical Windows browser or LAN client. Client-attachment geometry reconciliation and full physical browser-media qualification remain open.

## Quick start

These steps create a **new dedicated deployment**. Do not point them at an unknown disk, replace an existing `.env`, or change an existing deployment's identity. The normal path uses a private prerelease ZIP and immutable image references; source builds are an explicit developer alternative.

### 1. Acquire and inspect a private prerelease

Private setup prereleases are available on the [releases page](https://github.com/lvmiller/omarchy-docker/releases). These are not stable/production qualification claims. Choose a tag deliberately and replace `CHOSEN_TAG` below with that exact tag:

```text
gh auth login
gh release list --repo lvmiller/omarchy-docker
gh release download CHOSEN_TAG --repo lvmiller/omarchy-docker --pattern "omarchy-docker-*.zip"
```

Extract the ZIP into a new dedicated directory using Windows Explorer/`Expand-Archive` or `unzip`, then run the remaining commands from that directory.

GitHub repository authentication and GHCR access are separate. Run `docker login ghcr.io -u YOUR_GITHUB_LOGIN`; at its password prompt use a PAT (classic) with `read:packages` and access to the private package, including organization SSO authorization when required. Never place the token in command arguments or `.env`. After initialization, `docker compose pull` retrieves the selected immutable reference; do not substitute `latest`. Before use, inspect `release.json` for the source revision, image digests and dependency pins, then verify the files listed in `SHA256SUMS`. The ZIP contains image-only Compose definitions and does not silently build.

If GitHub CLI is not used, authenticate through the private GitHub release UI or API, download the same ZIP, and perform the same local integrity checks. Never put a GitHub token in `.env`, a Compose file, or shell history.

### 2. Initialize the deployment safely

`setup.py` persists the selected Compose files, project name and image references in `.env`. It creates only missing private inputs and never resets an existing instance. Supply a real, client-reachable TLS name/IP and select one profile:

```text
python setup.py init --profile kvm --tls-host desktop.example.test
docker compose pull
python setup.py doctor
python setup.py up
```

On Windows, `.\setup.ps1` accepts the same arguments as `python setup.py`. It probes for a working Python 3.10+ interpreter before invoking setup and falls back to `py -3` when `python3` is an unusable Microsoft Store alias. A real setup command runs only once; its failure exit status is preserved rather than retried through a different interpreter.

`init` obtains the selected image references from `release.json` when present. Custom references use `--image <immutable-standard-reference>`; a custom WSL selection may use `--image <immutable-wsl-image-reference> --base-image <immutable-standard-image-reference>` (the base is required unless already persisted).

Use `--project-name NAME` only for a new named deployment. `--compose-file PATH` appends a private override while retaining the managed selection. Existing private overrides already listed in `COMPOSE_FILE` are retained by `init`; its `COMPOSE_FILE`, `COMPOSE_PROJECT_NAME`, and `COMPOSE_PATH_SEPARATOR` persist the choice for subsequent plain `docker compose` commands. Do not hand-replace that file list or export conflicting Compose-selection variables; `doctor` warns when inherited selection differs.

Initialization resolves the prospective Compose selection before writing `.env` or creating inputs. It preserves an existing top-level project name and private overrides, including overrides named `private/compose.yml`; shared and secret paths come from that resolved model, not unused defaults. Existing named shared volumes are supported. An unresolvable selection fails without silently falling back to a different deployment.

For source development only, opt in to building:

```text
python setup.py init --profile kvm --tls-host desktop.example.test --build
docker compose build --pull
python setup.py doctor
python setup.py up
```

`--build` is mutually exclusive with `--image`/`--base-image`, selects `compose.build.yml`, and chooses the explicit final or `wsl-gpu` target. Ordinary profiles have no implicit build. The profile choices are `tcg`, `kvm`, `gpu` (native Linux only), and `wsl-gpu` (Windows/WSL x86-64 only).

`init` creates the selected guest and web secret files with protected, distinct random values only when missing; the defaults are `secrets/guest_password` and `secrets/web_password`. Existing values are not rotated. Keep them private, and if deliberately replacing either value, use a different nonempty UTF-8 value of 1–256 encoded bytes after one optional final LF/CRLF. Embedded newlines, NUL, BOM and invalid UTF-8 are rejected. After durable readiness the guest-secret contents are ignored; retain a regular mounted placeholder file. The web secret remains required and validated. The guest secret initializes the Linux login/lock/sudo password; the web secret protects the gateway. There are no shipped passwords. Do not put passwords in `.env`, commands, Git, screenshots, or reports. Selected bind directories must be Docker-accessible; on Windows, a local drive is safer than a mapped SMB drive. Generated-file ACLs use the actual Windows account SID, independently of the guest's `USERNAME`.

`USERNAME`, `TZ`, and `KEYBOARD` are first-install identity settings. After initialization they are protected rather than adopted or reset. On Windows set `USERNAME` explicitly: ambient Windows `USERNAME` is not the guest account.

### 3. Run the read-only preflight and installation-aware launch

`doctor` requires Python 3.10+ and Docker Compose v2.30+. It is read-only: it does not create inputs or volumes, pull images, or run the VM entrypoint. It resolves the persisted model, validates settings/password-file contract and installed identity, checks daemon/Linux availability, exact published-port ownership, selected secret/shared mounts, and the KVM ioctl or graphics validator using only the service's actual device/library grants. Existing stopped storage is inspected read-only, including the ready-state guest-secret exception. Pull the selected image first: image-dependent checks fail actionably when it is unavailable. Reported daemon CPU/RAM and selected-storage free space are capacity observations, not workload-performance guarantees.

```text
python setup.py doctor
python setup.py up --no-wait
python setup.py wait --timeout 14400
```

`up` always uses `docker compose up --detach --no-build`; without `--no-wait` it includes the dedicated wait. Its `--timeout` is one monotonic budget covering image pull/recreation and readiness, not a short probe deadline. `wait` displays installation phase/substage transitions and succeeds only when persistent `ready` and runtime health agree. Public health failure during an already-ready guest's reboot remains transient until the deadline; download/configuration failure is reported immediately. A Docker `unhealthy` state while installation/configuration is in progress is not a reset instruction. An exited/dead container requires diagnostics and restart, never volume deletion.

The container's graphical-session startup has its own shared 600-second deadline for session probes, the desktop HTTP check, and retry sleeps. Guest-side timeouts reap stalled remote probes before the local SSH deadline, including commands that ignore termination. Recurring health probes use the same bounded cleanup path. Expiry reports failure without resetting the disk, checkpoints, or completed package receipt; the authenticated recovery gateway remains available. Correct the guest/session problem and restart normally to retry—do not delete storage.

On empty storage, the managed installer downloads and SHA-256 verifies the pinned official ISO, installs it unattended, provisions packages, and performs a controlled reboot. Partial downloads resume only when their URL/version/digest binding matches; refused byte ranges trigger a clean restart. Complete corruption or incompatible binding fails closed. At most five attempts are made in the four-hour download budget.

For a disk-free `download` checkpoint only, stop the instance and use the guarded repair command; it removes only installer media, partial bytes and binding metadata, refusing a disk, later phase, running instance, symlink, or reset:

```text
docker compose stop omarchy
docker compose run --rm --no-deps --entrypoint python3 omarchy /opt/omarchy/src/installer.py repair
docker compose up -d
```

An optional `compose.iso-cache.yml` overlay mounts an existing absolute `INSTALLER_CACHE_DIR` read-only. Name the immutable cache entry `<ISO SHA-256 from versions.json>.iso`. Cache entries are copied and verified into private storage; they are never created, modified, moved, or linked. A miss uses pinned HTTPS; a corrupt/nonregular cache entry fails explicitly. Different deployments may share this ISO-only cache, never writable storage, disks, checkpoints, or identities.

### 4. Export and manually trust only the public CA

After the gateway starts:

```text
python setup.py ca-export --output omarchy-root.crt
```

The command exports only the persisted public root certificate, prints its SHA-256 fingerprint, refuses to replace a different certificate unless `--force` is used after comparison, and never installs trust. Compare the fingerprint, then manually import that public certificate into the intended client store (the Windows Trusted Root store, the Linux distribution CA store plus its update command, or the intended macOS System keychain). To remove trust, delete that fingerprint from the same store. Never export/distribute the CA private key, bypass a certificate warning, disable TLS validation, add a browser exception, or expose plain HTTP.

Open `https://<TLS_HOST>:<HTTPS_PORT>/` and authenticate with `WEB_USERNAME` and `secrets/web_password`. For IPv6, leave `TLS_HOST` unbracketed in `.env` and bracket it only in the browser URL. Browser media still requires a trusted secure context and explicit browser permission; backend protocol checks are not browser/device qualification.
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

After `init`, use plain Compose: the persisted `COMPOSE_FILE`, `COMPOSE_PROJECT_NAME`, and `COMPOSE_PATH_SEPARATOR` select the profile, private overrides, and volume.

```text
docker compose ps
docker compose logs --tail 100 omarchy
docker compose exec omarchy cat /run/omarchy/web/status.json
docker compose stop
docker compose up -d
docker compose down                         # deliberately no -v
```

`stop` intentionally leaves the instance off despite `restart: unless-stopped`. `down` without `-v` removes only the container; never use `down -v`, volume pruning, or a second concurrently running profile against the same storage. Explicit `-f` options replace the persisted file list, so use them only when repeating the complete managed **and** private override list; they are not a shortcut for switching profiles.

### Update the selected release image

Save guest work, acquire and verify the next private ZIP as in the quick start, authenticate/pull its immutable image reference separately, then rerun `init` with the same project/profile and selected image reference. It preserves the persistent deployment and private inputs. Recreate with `docker compose up -d --force-recreate`; this restarts the VM but neither reinstalls nor rolls back the guest. A normal release definition has no build fallback. Source developers may instead select `--build` explicitly.

### Update Omarchy and the virtual camera

Run the supported updater **inside the guest terminal**:

```text
omarchy update
```

Follow its snapshot/reboot guidance; do not substitute a bare package-manager upgrade or disable safeguards. The camera uses the pinned custom `v4l2loopback-omarchy-dkms` package (version `0.15.4.omarchy1-1`) built from pinned upstream source with the privacy timeout (1000 ms) and I420-black patch. Its module is owned by the guest package/DKMS flow, not by the host or a browser.

Provisioning deletes any stale receipt before the complete package block, then writes its root-owned receipt only after the supported Omarchy package update, headers/utilities, pinned Selkies package, custom camera archive, package versions, manifest/archive hashes, and selected-kernel `modinfo` all agree. The staged boot ID makes a different observed boot mandatory before provisioning can complete; it is a safety boundary, not a startup-speed measurement.


Fresh installation provisions the package and performs the required observed controlled reboot. An older already-ready guest must be migrated interactively, with the guest user's explicit `sudo`, by running:

```text
docker compose exec -it omarchy /opt/omarchy/src/camera-upgrade.sh
```

The migration verifies its package and helper into a root-owned staging directory, runs privileged Python in isolated mode, and never unloads an active camera. It does not read password files or store credentials. After requesting a reboot it waits up to 600 seconds for a different boot ID, the selected installed kernel and matching loaded/on-disk module, and the actual runtime healthcheck; an SSH disconnect alone is not success. A matching installation is a no-op. The actual stock-driver migration, hidden sudo prompt, unchanged guest identity, recovery, and subsequent webcam probe passed on a disposable guest. Physical devices and browser permission/revocation behavior remain separate gates.

### Rotate web credentials or change the public URL

1. Privately replace `secrets/web_password` and, if needed, edit `WEB_USERNAME`, `TLS_HOST`, or `HTTPS_PORT` in `.env`.
2. Save guest work, then run `docker compose up -d --force-recreate`.
3. Open the exact new URL and authenticate with the new web credentials. Update DNS/firewall configuration as needed; browsers may require a fresh authenticated session.

On a durable ready installation, web credential reconciliation does not read or change the Linux password. The `secrets/guest_password` mount source must still exist but may be an empty file; changing it does not rotate the installed Linux password. Use the guest's normal password-management tools for that.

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
| Clipboard/audio/microphone/camera fails | Check secure context, browser permissions, desktop toggles, and the qualification table. Older ready guests need the explicit camera migration above; the verified backend does not establish physical browser-device or permission behavior. |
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
| Windows/KVM installation | The final helper-driven empty-storage install reached healthy `ready` through the observed package/configuration/reboot stages; synthetic webcam checks and public-CA export passed. Earlier stock Hyprland and native guest Docker checks remain recorded. Does not qualify every Windows machine. [Final setup evidence](validation/setup-fresh-install.json). |
| Windows GPU rendering | Private Mesa D3D12/VirGL/QEMU stack, stock accelerated Hyprland, changing browser video/input, noVNC framebuffer/input, clean shutdown and software rollback exercised on AMD Radeon. Clipboard and synthetic playback/microphone probes passed again in accelerated mode. Accelerated lock/unlock, full faster-desktop, physical media and other GPU/driver qualification remain open. [Evidence](validation/windows-wsl-gpu.json). |
| Browser desktop and Super selector | Real isolated Linux Chromium on the Windows Docker host rendered the guest, unlocked it, opened the terminal, switched workspaces, and exercised persistence/release/reconnect. No physical Windows-key interception or full daily-development qualification is claimed. [Evidence](validation/browser-super-key.json). |
| Clipboard | Authenticated WSS and actual Wayland clipboard tools round-tripped Unicode/multipart content and reconnect state. Browser permission/denial UI remains unverified. [Evidence](validation/backend-clipboard.json). |
| Playback and microphone | Real guest/backend paths passed synthetic signal, concurrent duplex, stop/resume, and disconnect checks. Physical speakers, microphone, browser permissions, and capture-track release remain unverified. [Evidence](validation/backend-audio.json). |
| Webcam | Synthetic 1280×720 changing frames pass at the real `/dev/video10` consumer on initial connection, same-socket restart, and reconnect with different patterns. Stop/disconnect produce ongoing black frames after the 1000 ms privacy timeout. The lifecycle also passes after remoting restart, guest reboot, and actual interactive stock-driver migration. Physical devices and browser permissions/revocation remain **unqualified**. [Current probe](validation/backend-webcam.json), [restart](validation/backend-webcam-after-remoting-restart.json), [reboot](validation/backend-webcam-after-guest-reboot.json), [migration](validation/camera-upgrade.json). |
| Sharing, persistence, and restore | Host-file round trip, read-only enforcement, recreation, offline volume restore, identity, and CA persistence have recorded Windows evidence. |
| Updates and recovery | Native update/reboot and recovery transport have evidence. The GPU run also exercised actual noVNC browser framebuffer/input and return to the same normal desktop session. Browser-console lock/unlock, a kernel-changing update with media continuity and full browser-media reconnect remain unverified. |
| Other hosts/browsers | Native Linux/GPU, macOS, Linux ARM64, Firefox/Safari compatibility, and another physical LAN client are not qualified. |

The keyboard browser smoke trusted the exported CA **only inside a disposable Chromium container**. It did not change Windows or the user's browser trust store and did not disable TLS validation.

Current private-image publication, registry digest/platform inspection, hosted checks, and actual extracted-bundle initialization are recorded in [release evidence](validation/private-release.json). Build success is not native ARM64/macOS runtime qualification. Local registry access still requires the operator's separate GHCR authentication.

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

These suites protect state/configuration boundaries and keyboard transitions; they do not replace actual guest/browser/media acceptance runs. The `Checks` workflow runs on pushes and pull requests and calls a separate native Windows host-setup job. That job requires the actual Compose CLI, runs the setup/session suites, and exercises both Windows PowerShell and PowerShell Core entrypoints against disposable project directories, including paths with spaces, unusable interpreter candidates, failure exit codes, and credential ACLs. It does not start a guest VM or require a Linux Docker daemon. Windows-specific cases are intentionally skipped in the Linux suite and executed by the native Windows job; the POSIX mode-bit case remains Linux-specific.

Every `Checks` run also scans the complete reachable Git history with a checksum-verified pinned Gitleaks release. Findings block the workflow. The uploaded report is deliberately limited to rule, commit, path, and line metadata; detected secret bytes and the raw scanner report are never uploaded. Dependabot proposes weekly updates for pinned GitHub Actions and Docker base-image references.

Relevant runtime, setup, Compose, and image changes also build the standard Linux/AMD64 image without publishing it. CI runs real `init` and `doctor` commands against a UUID-named disposable Compose project, loopback-only port, temporary secrets, and an otherwise absent guest-storage volume; it never starts the VM during this stage and removes only resources carrying that unique project identity. The locally built immutable image ID is then scanned with the pinned Trivy policy: scanner/report failures and fixable `CRITICAL` vulnerabilities block, while all severities and unfixed findings remain in the redacted artifact. A weekly workflow builds and scans the Linux/ARM64 standard image and the Linux/AMD64 WSL GPU image under emulation where required. Manual `Checks` runs may request that same heavy matrix.

Focused static correctness checks run Ruff's undefined-name/syntax rules for Python 3.10, ShellCheck warnings for repository shell entrypoints, and a checksum-verified pinned actionlint release over every workflow definition. They do not impose a repository-wide formatting migration.

A separate trusted-main, weekly, and manual `VM integration` workflow requires a hosted Linux/AMD64 runner that exposes the real KVM API; it fails rather than falling back to TCG. It builds and scans the exact source image, performs a fresh installation in a UUID-named disposable volume, verifies CA-backed HTTPS authentication and management SSH, and compares machine identity, package/receipt digests, and a Btrfs home marker across a graceful container restart and forced container recreation. Uploaded evidence contains hashes, status codes, and bounded failure/resource observations—not generated passwords, private keys, disks, or complete command logs. Pull requests do not execute this privileged VM lifecycle.

The always-started `Checks` workflow uses Python 3.12 and Node.js 24 for the Linux behavior suites. Its stable `Required CI` job requires every mandatory job to succeed and accepts a skipped expensive job only when the change selector explicitly excluded it. Documentation-only pushes therefore still receive a conclusive check. Weekly image builds bypass layer caches so Debian package updates are refreshed; ordinary change-driven builds reuse scoped caches.

Repository policy requires full commit-SHA action pins and read-only default workflow tokens; workflow pull-request approval is disabled. `Required CI` is ready to become the required merge check, but GitHub currently rejects both branch protection and rulesets for this private repository with a plan-upgrade requirement. Repository visibility and billing are unchanged; until that prerequisite is resolved, a green check is informative, not an enforced merge barrier.

### Backend integration probes

The probes in [`.omarchy-media/`](.omarchy-media/) require host Python with `websocket-client` and `Pillow`, host FFmpeg, Docker access, and a ready **disposable** guest. Substitute the actual container name, public origin, web username, and private password-file path:

```text
python .omarchy-media/run.py --container TEST_CONTAINER --origin https://HOST:PORT --user WEB_USERNAME --password-file ./secrets/web_password --case clipboard
```

Use `--case audio` for playback/microphone or `--case webcam` for the virtual camera. These probes change clipboard contents and exercise real media devices; do not run them against an active personal desktop. They explicitly validate TLS against an exported public CA and write measured outcomes under `validation/`. A failure record is not passing evidence.

### Native and multi-platform builds

Normal source-developer builds use the host's native container architecture. Private prerelease operators instead pull the selected immutable image reference. For an OCI archive containing both supported image architectures, see the [isolated Buildx export procedure](REQUIREMENTS.md#multi-architecture-delivery); an artifact build is not runtime qualification.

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
