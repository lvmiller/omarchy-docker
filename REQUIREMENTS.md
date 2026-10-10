# Omarchy in Docker — requirements and operator guide

## Purpose and current qualification

This project runs one real, single-user **x86-64 Omarchy virtual machine** per container. It is not an X11 replacement, a containerized Omarchy rootfs, or a multi-user remote-desktop service. The guest retains the official installer, Btrfs layout, stock `omarchy.desktop`/Hyprland session, systemd, applications, and guest Docker. Browser access is supplied through an authenticated TLS gateway and the guest's Selkies remoting service.

The requirements below are the product contract, including functionality that has not yet completed release qualification. Status terms used in this document are:

- **Implemented / evidence recorded** — code exists and the specific observation listed in [Current evidence](#current-evidence) was made. It is not a claim that every acceptance scenario passed.
- **Experimental** — supported as an explicit compatibility profile without primary-host performance promises.
- **Unverified release gate** — required behavior that has not been exercised end-to-end on the named host/browser. It must not be represented as working until its acceptance outcome is observed.

No performance, FPS, latency, browser-media, or compatibility claim is implied by a successful image build, an SSH response, a status page, or a non-browser client.

Backend implementation and protocol verification do **not** require a trusted browser. At the user's request, these checks use an authenticated client that validates the service against an explicitly exported public CA, without changing host/browser trust. Browser rendering, physical devices, permissions, and capture indicators are separate end-to-end qualifications; they do not block completion of the backend checks.

The earlier recorded OCI manifests are historical evidence, not identifiers for the current source. Both current image targets have been rebuilt locally. The corrected webcam backend now passes synthetic active/idle/reconnect checks, including after remoting restart, guest reboot, and an actual stock-driver migration; physical browser-camera qualification remains separate.

## Product requirements and boundaries

### Required behavior

- Automatically install the pinned official Omarchy ISO into an empty dedicated persistent volume; do not redistribute or substitute a preinstalled user disk and do not drive installer screens manually.
- Run one complete x86-64 guest per container. The normal owner is one desktop user; use separate containers and storage volumes for separate owners/users.
- Provide a usable CPU-rendered stock Hyprland desktop without Docker GPU passthrough on primary hosts. The optional GPU profile does not replace the desktop or its storage and still uses software remoting encoding.
- Deliver a measurably faster, responsive stock desktop on the primary Windows host without reducing resolution, visual quality, functionality, or security. Opt-in accelerated rendering is implemented; the complete faster-desktop outcome remains a release requirement. The [performance contract and graphics evaluation](#desktop-performance-and-windows-graphics-backend) define its gates.
- Provide browser desktop/input, bidirectional text clipboard, playback audio, browser microphone, browser webcam, and host-folder sharing. These remain release requirements even where the current runtime evidence is incomplete.
- Keep the guest disk unencrypted by deliberate product choice so that it can restart unattended. Host storage permissions and encryption protect it at rest.
- Persist the guest disk, UEFI variables, installation identity, management SSH trust, and local TLS CA across container replacement.
- Use the official Omarchy system-update path for explicit guest updates. Rebuilding or updating the container must never reinstall, reset, or roll back the guest.
- Publish only the authenticated TLS entry point, not raw guest SSH, remoting, VNC, QMP, plain HTTP, or the host Docker socket. Physical host USB/Bluetooth passthrough is outside the requested scope; browser microphone/webcam forwarding remains required.

### Fixed design constraints

- The required initial desktop is one 1280×720 virtual display. Client scaling is available; changing virtual resolution is an Omarchy monitor-setting operation, not a launch-page setting. Browser attachment/reconnection must preserve the realized guest resolution and scale. The current client-attachment drift found during [performance evaluation](#desktop-performance-and-windows-graphics-backend) is an open conformance defect.
- The guest uses a virtual DRM display and stock Hyprland. It is **not** replaced with X11, a nested compositor, or a headless-output-only configuration.
- Guest networking is QEMU user networking (`10.203.0.2` guest, `10.203.0.1` gateway). Provisioning restricts TCP 22 and TCP 8080 to that fixed gateway and removes the installer's broad SSH rule; other stock application firewall rules remain intact. No Docker-bridge-derived address is persisted.
- The project accepts only its documented settings; it does not offer arbitrary QEMU argument or command execution passthrough.
- There is no host Docker socket in the guest. Ordinary guest Docker workloads are required, but nested KVM is not.

## Desktop performance and Windows graphics backend

### Decision and scope

**Windows accelerated rendering is implemented and demonstrated on the named AMD host; full faster-desktop qualification is incomplete.** Keep the ordinary CPU-rendered profile and shipped 30 FPS default while providing the explicit opt-in Windows GPU profile. Do not map `/dev/dxg` as a fake DRM render node or describe shared WSL/VirGL acceleration as physical PCI/VFIO passthrough into the guest.

The implemented backend is **basic VirGL over an explicit QEMU surfaceless EGL backend using Mesa D3D12**. It preserves the existing VM, virtual DRM display, stock Hyprland, storage, authenticated browser access, and guest Selkies service. Hardware video encoding is a separate workstream, not a consequence of renderer acceleration.

### Earlier software/host-capability evaluation

Full [machine-readable evidence](validation/windows-graphics-evaluation.json) includes probe details, workload/instrumentation source, frame counters/timestamps, input observations, CPU samples, and limitations. The [browser screenshot](validation/windows-graphics-workload.png) shows the actual isolated workload, not a mockup.

- Host: AMD Radeon(TM) Graphics, Windows driver `31.0.21923.11000`; no NVIDIA adapter was listed. Docker used WSL kernel `6.6.87.2-microsoft-standard-WSL2`, 16 logical CPUs and approximately 14.1 GiB available memory. Both inspected WSL distributions exposed `/dev/dxg` and the D3D12/DXCore libraries, but no `/dev/dri/renderD*`.
- The retained image runs **QEMU 11.1.0** with `qemu-render 1.2.0`; `7.50` is the qemus runtime tag, not the QEMU binary version. A diskless stock `virtio-vga-gl`/`egl-headless` startup failed with `egl: no drm render node available` and `egl: render node init failed`.
- A separate coherent Ubuntu 24.04/Mesa `25.2.8` capability image successfully created surfaceless EGL/shared GL contexts, drew to an FBO, synchronized with a fence, and read back the expected RGBA bytes. It reported `D3D12 (AMD Radeon(TM) Graphics)` and OpenGL 4.2. This proves real container-side GL functionality on the selected AMD adapter, **not** VirGL or accelerated guest Hyprland. DMA-BUF import/export extensions were absent.
- A stopped source volume was mounted read-only and exclusively locked during copying. Only the disposable clone was booted: KVM, 4 vCPUs, 8 GiB RAM, Hyprland 0.56.2, Selkies 2.0.0, pixelflux/pcmflux 2.1.0. The original guest and deployment configuration were not changed.
- Client: isolated Linux headless Chromium 154, software decoder, two-CPU container limit, loopback connection, CSS viewport 1280×720 and actual DPR 1.25. Only this throwaway browser trusted the exported public CA; certificate validation stayed enabled and Windows/user-browser trust was untouched. This is not a physical Windows-browser or LAN benchmark.
- **Geometry defect:** the stock 1280×720@60 guest changed to actual 1024×768 after browser attachment despite `--enable-resize=false`. All timed comparisons instead used clone-only `--manual-resolution=true --manual-width=1280 --manual-height=720 --scaling-dpi=96`, with realized guest/video dimensions checked. These are normalized comparisons, not measurements of the smaller as-attached default. The override is not a shipped fix: a permanent solution must also honor later operator monitor changes.

Each motion/input block followed a 15-second warm-up and lasted approximately 60 seconds. Guest Chromium displayed a deterministic moving pattern and changed a color marker only on delivered `X` input. The real browser sent those keys through Selkies. Resolution, visual settings and stock compositor effects were unchanged between cases; 60 FPS was explicitly allowed in the clone's launcher, not merely requested by a slider capped at 30.

| Case, in execution order | Browser presentation submissions/s | Observed frame-interval p95, ms | Input-marker latency p50 / p95, ms | VM-container CPU cores | Marker acknowledgements / inputs |
|---|---:|---:|---:|---:|---:|
| 30 FPS, default client A | 30.14 | 33.4 | 118.0 / 148.0 | 2.80 | 81 / 83 |
| 60 FPS, default client B | 49.50 | 33.4 | 117.8 / 166.9 | 3.17 | 84 / 84 |
| 30 FPS, default client A2 | 29.98 | 50.0 | 131.3 / 213.2 | 2.99 | 81 / 81 |
| 30 FPS, `offscreen_worker=false` C | 30.61 | 33.5 | 131.0 / 161.3 | 2.85 | 83 / 83 |
| 60 FPS, `offscreen_worker=false` D | 50.05 | 33.4 | 119.2 / 186.6 | 3.17 | 84 / 84 |

“Presentation submissions” uses `requestVideoFrameCallback`'s `presentedFrames` delta; it is not physical monitor scanout. Frame intervals use observed callback timestamps and include callback gaps. Input latency uses the same client clock from DOM keydown to the callback observing the returned marker; it is not physical key-to-photon latency. CPU cores are cgroup CPU-time delta divided by elapsed time; 1.0 means one fully occupied logical CPU, not one percent of the host.

The first run had two unobserved marker transitions; that is **not a passing no-lost-input result**, nor proof of a particular transport defect. Both client configurations reported the same page-side `MediaStreamTrackGenerator` sink; independent active-worker state was not recorded. These five exploratory runs are not three complete order-balanced A/B pairs, did not establish instrumentation overhead or perceptual-quality scores, and did not exercise the editor/build/media acceptance workloads.

**Conclusion:** a higher software frame cap improved cadence but increased CPU cost and did not consistently improve input latency. The worker switch did not establish a repeatable benefit. Encoding interval means were approximately 4–6 ms, while end-to-end input feedback was substantially longer; optimizing encoding alone is not an evidence-backed complete fix. The measured capture path was readback/software x264, not zero-copy or hardware encoding. `stream_info.renderer=pixman` describes Selkies' renderer, not the external Hyprland GL renderer; the guest separately retained its llvmpipe environment.

### Implemented Windows GPU backend and current evidence

The [Windows GPU evidence](validation/windows-wsl-gpu.json) and [accelerated browser workload](validation/windows-wsl-gpu-workload.png) cover the same Windows/AMD host using a stopped, exclusively locked, read-only source-volume copy. Only the disposable clone was booted; the original guest volume, `.env`, private overrides and browser trust were unchanged.

- `Dockerfile --target wsl-gpu` builds a coherent private Debian-compatible stack under `/opt/omarchy/graphics`: Mesa **25.2.8**, virglrenderer **1.3.0** at a pinned commit, and QEMU **11.1.0**. `versions.json` records artifact hashes/commit pins. The ordinary final target retains the standard runtime without compiling or activating this stack.
- `compose.wsl-gpu.yml` explicitly selects `GPU=Y`, `GPU_BACKEND=wsl-d3d12`, `/dev/dxg` and read-only `/usr/lib/wsl`; combine it with the KVM override. `GPU_ADAPTER` selects a required hardware adapter-name substring. Native-Linux DRM mode remains separate.
- The preflight reported host **D3D12 (AMD Radeon(TM) Graphics)**, OpenGL 4.2, three created/destroyed external shared contexts, both VirGL capability sets, matching resource-transfer pixels, and a renderer fence callback. Wrong-adapter, missing-device and wrong-image cases failed explicitly. It does not silently accept WARP/llvmpipe or a different adapter.
- QEMU's explicit `egl-headless,surfaceless=on` branch uses caller-owned EGL contexts/display with callback ABI v4 and texture/FBO readback. It does not pretend to support DMA-BUF scanout/cursors, blobs, Venus, native-DRM contexts or zero-copy. The Windows VNC branch remains loopback-only.
- A real shutdown deadlock was reproduced and fixed in Mesa: Linux `eventfd()` may return zero after QEMU closes stdin; casting that to `HANDLE` supplies NULL to D3D12 `SetEventOnCompletion`, synchronously waiting before the command queue is signalled. The patch preserves a nonzero event handle and checks allocation failure. The closed-stdin reproducer and diskless QMP quit then passed; the full accelerated guest powered off normally without forced termination. Cleanup is not bypassed.
- Stock Omarchy 4.0.4 / Hyprland 0.56.2 on kernel 7.2.5-3-omarchy reported **virgl (D3D12 (AMD Radeon(TM) Graphics))**. The browser stream independently reported that renderer, readback capture and software x264. Changing video and individually correlated keys worked. An accelerated lock/unlock cycle is not separately recorded in this evidence.
- The same disk successfully switched GPU→software→GPU, with guest llvmpipe in software mode and VirGL/D3D12 restored after recreation. The authenticated [noVNC browser console](validation/windows-wsl-gpu-recovery.png) displayed the accelerated framebuffer and advanced the guest's unique input sequence from 82 to 83; the normal desktop reconnected with sequence 83. This is not a console lock/unlock test.
- Clipboard and synthetic playback/microphone backend probes passed again in accelerated mode, including Unicode/multipart/reconnect and duplex/stop/resume behavior. Unauthenticated landing/desktop/console HTTP and desktop WSS returned 401; foreign/null Origin returned 403, while authenticated exact Origin returned 200. Physical media, the existing webcam defect and a second LAN client remain unqualified.

The normalized runs below used the same image/disk, 4 vCPUs, 8 GiB guest RAM, actual 1280×720 video, a 60 FPS test cap, CSS viewport 1280×720/DPR 1.25, unchanged quality/effects and a two-CPU isolated Linux Chromium client. Each had a 15-second warm-up and at least 60 seconds of animation/input. Sixteen-bit marker stripes encode a unique delivered-key sequence; input latency uses one client clock. The clone-only manual geometry override is still not a production geometry fix.

| Normalized case, execution order | Presentation submissions/s | Frame-interval p95, ms | Input p95 / maximum, ms | VM CPU cores | Acknowledgements / inputs |
|---|---:|---:|---:|---:|---:|
| GPU A | 59.85 | 16.8 | 118.6 / 120.2 | 1.30 | 81 / 81 |
| Software B, normalized rerun | 53.39 | 33.4 | 142.3 / 357.9 | 3.16 | 83 / 83 |
| GPU A2, after recreation | 59.85 | 16.8 | 115.6 / 123.5 | 1.44 | 82 / 82 |

An intervening software block unexpectedly used CSS 780×437/DPR 1. Its raw observations are retained and explicitly excluded from this comparison; the software block was rerun after restoring and verifying the viewport/DPR. Comparing normalized B with A2 gives **54.3% lower VM CPU use and 18.8% lower input p95**, at the same 60 FPS cap. These are exploratory results, not three order-balanced pairs or an end-to-end host/client power comparison. All GPU inputs were acknowledged in order, but both GPU runs **miss the ≤100 ms input-p95 gate**. Software B also exceeded the 250 ms maximum-input gate. Browser CPU/headroom, instrumentation overhead, perceptual-quality scoring, editor/build contention, physical Windows browsers and full media/update qualification remain open. Keep the shipped frame cap at 30 FPS.

### Required graphics-backend work

| Work item | Required implementation and observable proof | Present status |
|---|---|---|
| Fixed geometry | Reconcile the intended guest monitor with capture startup, density and reconnect behavior; verify actual guest/video dimensions on first attach and reconnect, including client DPR/zoom changes and an intentional operator monitor change. Do not hard-code 720p forever or lower resolution to meet a speed target. | Defect reproduced; clone-only normalization worked. Production fix unimplemented. |
| Coherent Windows GL runtime | Build/pin a compatible D3D12-enabled Mesa, EGL/GL dispatch, virglrenderer and QEMU/module set. Expose only necessary `/dev/dxg` and read-only matching WSL driver libraries. Verify selected hardware renderer and shared-context draw/fence/readback; reject software/WARP/unintended adapters. Do not mix arbitrary Ubuntu libraries into the Debian runtime. | Implemented in the optional image; host EGL/VirGL/resource/fence checks passed on AMD Radeon. Other adapters/drivers remain unqualified. |
| QEMU/VirGL backend | Implement explicit Linux no-DRM surfaceless EGL initialization with compatible pbuffer/no-surface configs and correct shared-context callbacks. Handle missing DMA-BUF capabilities honestly, retain texture scanout/readback for recovery, and verify VirGL capsets, resource transfers and fences. Start with basic VirGL, not Venus/native-DRM/blob assumptions. | Implemented and exercised by the stock guest, changing browser video, noVNC framebuffer/input and clean shutdown. Unsupported scanout paths remain explicit. |
| Stock accelerated guest | On disposable storage, establish guest `virtio_gpu`/Mesa `virgl` and host AMD D3D12 simultaneously; prove required GL/GLES capabilities, unchanged stock Hyprland, changing capture, lock/unlock, recovery console and reboot. Remove llvmpipe overrides only in the explicit accelerated mode. | Stock Hyprland, guest GL 4.2, capture, recovery input and GPU/software recreation passed on the clone. Accelerated lock/unlock, full media and kernel-changing-update qualification remains open. |
| Operator profile and failure handling | Add an opt-in, documented Windows graphics profile only after backend proof; retain the software profile and existing native-Linux GPU contract. Preflight errors must identify the failing layer, preserve storage and avoid silent software fallback. Pin dependencies and qualify upgrades/recreation. | `compose.wsl-gpu.yml` and adapter-checked preflight implemented; wrong image/adapter and missing device rejected. Software rollback and GPU return passed. Driver/dependency upgrades require requalification. |
| Streaming and client | Measure renderer, capture/readback, encode, transport, decode and presentation separately. Expose any selected performance controls through supported settings, not undocumented live patches. Preserve text/chroma quality, final repaint, bounded queues and reconnect behavior. Ship higher FPS/worker changes only when the complete workload passes. | Exploratory 30/60 FPS and worker-toggle measurements recorded; defaults unchanged. |
| Hardware encoder, if later justified | Require an actual encoder available to the process performing encoding, capability/output proof and full media integration. Host D3D12/VA-API does not automatically become a guest encoder. A guest-pixel-to-host encoder bridge is a separate architecture with measured copy/transport costs, not an existing Selkies switch. | Not tested or implemented. Rendering work has priority; no NVENC/CUDA claim on this AMD host. |

The upstream constraints remain concrete: [qemus v7.50 display setup](https://github.com/qemus/qemu/blob/v7.50/src/display.sh) expects DRM device/sysfs identity; [QEMU 11.1 EGL helpers](https://github.com/qemu/qemu/blob/v11.1.0/ui/egl-helpers.c) initialize GBM and require DMA-BUF extensions; the [qemu-render 1.2.0 build](https://github.com/qemus/qemu-render/blob/v1.2.0/Dockerfile) does not enable D3D12. The optional image addresses these with explicit patches and a private build, not just `EGL_PLATFORM=surfaceless`. Its integration uses [Mesa D3D12](https://docs.mesa3d.org/drivers/d3d12.html), [WSL container device/library access](https://github.com/microsoft/wslg/blob/main/samples/container/Containers.md), [QEMU VirGL callbacks](https://github.com/qemu/qemu/blob/v11.1.0/hw/display/virtio-gpu-virgl.c) and [texture/readback display handling](https://github.com/qemu/qemu/blob/v11.1.0/ui/egl-headless.c). Local AMD evidence is not an upstream compatibility guarantee.

### Faster-desktop acceptance gates

These are **new release targets, not achieved measurements or universal hardware promises**. Qualify the named primary Windows/AMD host at 4 guest vCPUs, 8 GiB guest RAM, actual 1280×720@60/scale 1, stock effects and readable baseline image quality. Record Windows/WSL/GPU-driver/image/guest/browser versions, display refresh/DPR, resource limits and exact effective settings. Other resolutions, hardware or network conditions require separately labelled results.

| Requirement | Passing outcome |
|---|---|
| Smooth fast profile | At a 60 FPS cap during continuous scrolling/animation, at least 55 browser presentation submissions/s, observed frame-interval p95 ≤33.4 ms, and no steady-state visible stall >250 ms. Confirm changing guest content, not duplicate/stale frames or a screensaver. |
| Responsive interaction | At least 50 individually correlated keyboard/mouse actions per measured block: input-to-returned-visible-update p95 ≤100 ms, maximum ≤250 ms, and every action acknowledged in order. Use unique sequence markers in release qualification; a two-color marker alone can miss intervening transitions. Record physical input/scanout validation separately. |
| Measurable improvement | Across at least three order-balanced baseline/candidate pairs, median per-run input p95 improves by ≥20% against the shipped software profile without a missed-input, visual-quality, security or media regression. Raising the frame cap alone is insufficient. |
| Rendering efficiency | Compare accelerated and software modes at the **same 60 FPS cap**, geometry, quality and workload: reduce mean VM-container CPU consumption by ≥20%, while meeting responsiveness/cadence gates. Record browser CPU, guest CPU, memory, throttling and host headroom separately; a shift of work into another process is not an unqualified CPU saving. |
| Visual fidelity and geometry | No lower source resolution, increased compression, removed effects, blurred terminal/editor text, stale damage regions or unreported scale changes. Capture text/color/checker fixtures before/after and assess motion plus final repaint; CSS upscaling is not source detail. |
| Daily development | Complete the existing five-minute terminal/editor/save, workspace, web-page, native build/run and guest Docker scenario while remaining responsive. Include typing/scrolling during a build, not just an isolated animation. |
| Full-path regression | Repeat representative motion/input with playback audio and explicitly enabled microphone/webcam; qualify clipboard, Super-key mapping, permission denial/revocation, lock/unlock, remoting restart, recovery console, container recreation and supported guest update. Passing synthetic webcam backend evidence does not close physical-device or browser-permission gates; no features may be disabled to claim success. |
| Windows browser and LAN | Exercise real Windows Chrome and Edge with actual presentation, trusted origin/permissions and a second LAN client. Use explicit operator-approved trust or an isolated trust store, never a certificate bypass or unapproved host-trust change. Record RTT and client decode path; loopback Linux Chromium does not pass this gate. |

For every comparison, warm up at least 15 seconds and collect at least 60 seconds per workload per run. Include idle readable text, scrolling, continuous animation, workspace/window transitions and editor/build contention; low idle FPS alone is normal damage gating. Test order must be balanced and repeated, with one parameter changed at a time. Validate realized dimensions and visible/unlocked workload before **and after** each run. Preserve raw samples, failures, per-run distributions and representative screenshots; do not average away stalls or failed input.

Use the actual visible video sink's [`requestVideoFrameCallback`](https://developer.mozilla.org/en-US/docs/Web/API/HTMLVideoElement/requestVideoFrameCallback), including frame-counter gaps, or an independently observed unique-content sequence for a canvas sink. Measure instrumentation overhead. Do not use a local cursor, `requestAnimationFrame`, received-frame counters, configured FPS or backpressure estimates as proof of remote presentation. Keep timestamps on one client clock for input feedback. The pinned [Selkies stats implementation](https://github.com/selkies-project/selkies/blob/2.0.0/src/selkies/stream_stats.py) reports interval means, not input-latency percentiles; [client sink/worker logic](https://github.com/selkies-project/selkies/blob/2.0.0/addons/selkies-web-core/selkies-ws-core.js) can select the same sink after different initial requests.

## Host support labels

| Host/profile | Label | Required conditions and scope |
|---|---|---|
| Windows 11 x86-64 + Docker Desktop/WSL2 | **Primary target; partial evidence recorded** | Docker must expose usable nested KVM. The KVM profile opens `/dev/kvm` and requires `KVM_GET_API_VERSION=12`; it fails rather than silently using TCG. The present Windows host has this KVM ioctl evidence. |
| Windows 11 x86-64 WSL GPU | **Opt-in; accelerated AMD runtime evidence recorded** | Requires KVM, `/dev/dxg`, matching read-only WSL libraries, the dedicated image and an adapter-checked successful probe. This is shared VirGL/D3D12 acceleration, not PCI/VFIO assignment. Other adapters and the full faster-desktop gate remain unqualified. |
| Linux x86-64 + Docker Engine/KVM | **Primary target; unverified on a supplied host** | Use the KVM profile. CPU-rendered desktop is required; the optional native-DRM GPU profile is for this host class. |
| Linux x86-64 GPU | **Optional, Linux-only profile; unverified** | Requires the selected readable/writable render node. It changes the guest graphics environment only; it does not change storage or the remoting encoder contract. |
| macOS Intel or Apple Silicon | **Experimental; unverified** | Use the portable profile (`KVM=N`). The native container architecture runs an x86 guest under TCG; no primary-host performance promise applies. A browser on a Mac is not evidence of a Mac container runtime. |
| Linux ARM64 | **Experimental; unverified** | Use the portable profile (`KVM=N`) and native host-architecture image/container with x86 guest TCG. There is no Linux ARM64 runtime proof. |

There is currently no accessible Linux, macOS, or ARM runtime host evidence. A multi-platform artifact build is not runtime validation. Do not force an amd64 container on ARM, which would add an avoidable emulation layer.

## Prerequisites

1. Docker must be running. For primary profiles, the host must be x86-64 and expose a working `/dev/kvm` to Docker.
2. Use a dedicated project directory and a dedicated named storage volume. Never attach a preexisting or unknown disk to this service.
3. Choose one client-reachable LAN DNS name or IP address for `TLS_HOST`. It must be entered without a scheme, path, or port. Arrange DNS/IP reachability and the host/LAN firewall yourself; the container does not change host trust stores or firewall rules.
4. Create a private `secrets/` directory containing distinct guest and web password files, and create `shared/` before launch. Both passwords must contain 1–256 UTF-8 bytes without a byte-order mark: exactly one terminal LF/CRLF is removed before counting; leading/trailing spaces and punctuation are preserved. Embedded line breaks, NUL, BOM, invalid UTF-8 and longer values are rejected with a web/guest-specific error before any persistent-storage probe or initialization. This byte limit prevents the recovery/guest SHA-512-crypt path from silently truncating a value accepted by the gateway. After durable readiness, the guest password is no longer read; the shipped Compose secret mount still needs an existing file, which may then be empty.
5. Protect the project directory, the named volume, secret files, backup archives, and exported CA material as sensitive data. The volume holds an unencrypted guest disk and private CA/management key material.

The Compose definition creates neither `shared/` nor secret files. It intentionally rejects missing inputs before destructive disk work.

### Safe local setup

For a new deployment without an existing `.env`, copy the example configuration and edit the copy:

```text
copy .env.example .env                 # PowerShell
# or
cp .env.example .env                   # POSIX shell
```

Create `secrets/` and `shared/`, then use a private editor to create `secrets/guest_password` and `secrets/web_password`. Do not put passwords in `.env`, shell history, Compose command lines, source control, screenshots, or this document. On POSIX hosts, make `secrets/` owner-only (for example, `chmod 700 secrets`) before editing the files.

Docker Desktop must be able to bind-mount the selected shared/secret paths. A mapped SMB drive was not mountable on the Windows validation host, although sending its Docker build context worked. Use Docker-accessible local paths or an explicit Compose mount/secret-path override; build success alone does not prove bind-mount access.

Set `TLS_HOST` in `.env` to the selected LAN DNS name or IP. Keep `guest_password` and `web_password` distinct.

### Windows `USERNAME` collision

Windows commonly supplies an ambient `USERNAME` for the signed-in Windows account. That is not the Omarchy guest identity. This Compose project reads the guest `USERNAME` from the project `.env` through a raw `env_file`; set it explicitly in `.env` (default: `omarchy`) and do **not** rely on `$env:USERNAME` or a shell-exported value. Avoid running Compose with an explicit `-e USERNAME=...` override unless it is the same intentionally chosen, valid guest identity.

On an initialized instance, `USERNAME`, `TZ`, and `KEYBOARD` are installation identity settings. Changing any of them is rejected rather than resetting or adopting a guest. The guest name must be a lowercase, non-root Linux username.

## Configuration contract

The committed [`.env.example`](.env.example) is the authoritative operator template.

| Setting | Default | Contract |
|---|---:|---|
| `TLS_HOST` | none | **Required.** One client-reachable LAN DNS name or IP, without scheme/path/port. This is the TLS name and is used to build the exact permitted public browser origin. |
| `HTTPS_PORT` | `8006` | Host-side HTTPS port, 1–65535. It maps to container port 8443 and is part of the public origin except when set to 443. |
| `CPU_CORES` | `4` | Positive integer virtual CPU count. |
| `RAM_SIZE` | `8G` | Supported upstream memory size syntax (for example `8G`; `MAX`/`HALF` are also accepted by the runtime). |
| `DISK_SIZE` | `64G` | Virtual qcow2 capacity, not preallocated host consumption. It must leave room for the 2 GiB ESP and GPT reserves. Increasing capacity is permitted; shrinking an existing disk is rejected and filesystem growth remains an explicit guest operation. |
| `USERNAME` | `omarchy` | First-install Linux account; immutable installation identity after initialization. See the Windows collision note above. |
| `WEB_USERNAME` | `omarchy` | Separate gateway/remoting Basic-auth username, ASCII letters/digits plus `.`, `_`, `@`, or `-`. |
| `TZ` | `UTC` | First-install IANA time zone; immutable installation identity after initialization. |
| `KEYBOARD` | `us` | First-install keyboard-layout identifier; immutable installation identity after initialization. |
| `RENDERNODE` | `/dev/dri/renderD128` | Optional Linux x86-64 GPU profile render node only. It must be a `/dev/dri/renderD…` node. |
| `GPU_ADAPTER` | `Radeon` in Windows GPU override | Required adapter-name substring for the Windows backend; nonempty, at most 128 characters, no control characters. The actual hardware renderer must match case-insensitively. |
| `PASSWORD_FILE` | `/run/secrets/guest_password` | Compose supplies this from `secrets/guest_password`. Required until the guest reaches ready state. |
| `WEB_PASSWORD_FILE` | `/run/secrets/web_password` | Compose supplies this from `secrets/web_password`. Required on every start. |

`KVM`, `GPU` and `GPU_BACKEND` are intentionally selected by Compose override files, not edited as arbitrary runtime options. Base/native-Linux mode uses `GPU_BACKEND=drm`; the Windows override selects `wsl-d3d12` with `GPU=Y`. `GPU=N` with `wsl-d3d12` is rejected as inconsistent. No shipped default password exists.

## Build and launch profiles

Build locally; this project does not configure a registry, cloud CI, or self-hosted CI destination.

```text
docker build -t omarchy-docker:local .
```

### Multi-architecture delivery

The native `linux/amd64` and `linux/arm64` images are exported together in `omarchy-docker.oci.tar`. Their image/config architecture metadata and artifact checksum are recorded in [`validation/image-manifests.json`](validation/image-manifests.json). Both builds succeeded; this is not ARM64 or macOS VM-runtime qualification.

An isolated Buildx builder was used so the operator's default builder was not changed:

```text
docker buildx create --name omarchy-export --driver docker-container --bootstrap
docker buildx build --builder omarchy-export --platform linux/amd64,linux/arm64 -t omarchy-docker:local --output type=oci,dest=omarchy-docker.oci.tar .
docker buildx rm omarchy-export
```

Choose another builder name if that name already belongs to an existing builder. On a current x86-64 Docker engine, load the exported native variant with `docker image load --platform linux/amd64 --input omarchy-docker.oci.tar`; use `linux/arm64` on ARM. No registry publishing is required. The archive is deliberately ignored by Git and remains a local delivery artifact.


### Primary Windows/Linux x86-64 KVM profile

From the repository root:

```text
docker compose -f compose.yml -f compose.kvm.yml config
docker compose -f compose.yml -f compose.kvm.yml up -d
```

The KVM override maps only `/dev/kvm` and sets `KVM=Y`. Startup checks the actual KVM ioctl; a missing/unusable KVM device is an explicit failure, not permission to fall back to TCG.

### Portable experimental profile

For macOS and Linux ARM64, or an intentional x86-64 TCG experiment:

```text
docker compose -f compose.yml up -d
```

This leaves `KVM=N` and announces x86 guest CPU emulation. It is not a passing substitute for primary-host KVM qualification.

### Optional Linux x86-64 GPU profile

Use only on native Linux x86-64 with the desired render node available to Docker:

```text
docker compose -f compose.yml -f compose.kvm.yml -f compose.gpu.yml up -d
```

This maps only `RENDERNODE` and sets `GPU=Y`. It is unsupported on Windows/WSL and non-x86-64 hosts. The ordinary base and KVM profiles do not map `/dev/dri`.

### Opt-in Windows x86-64 WSL GPU profile

Build the dedicated target and combine the base, KVM and Windows GPU overrides:

```text
docker build --target wsl-gpu --build-arg BUILD_JOBS=4 -t omarchy-docker:wsl-gpu .
docker compose -f compose.yml -f compose.kvm.yml -f compose.wsl-gpu.yml config --quiet
docker compose -f compose.yml -f compose.kvm.yml -f compose.wsl-gpu.yml up -d
```

Set `GPU_ADAPTER` to the intended Windows adapter-name substring (`Radeon` on the exercised host). The profile uses daemon-side `/usr/lib/wsl` read-only and `/dev/dxg`, not a Windows drive path masquerading as DRM. It requires usable KVM and a compatible Windows/WSL driver. Neither `--gpus all` nor the standard image substitutes for this backend; unsupported/failing prerequisites must fail closed.

For an existing installation, stop its current container before switching and preserve the same project, volume, identity and every private Compose override. Explicit `-f` replaces the `COMPOSE_FILE` list, so repeat private path/secret overrides after these files. Never use `down -v` for a mode switch. Roll back by stopping the GPU file set and starting the ordinary base+KVM set, with the same private overrides/storage and standard image; the existing helper restores software-rendering settings and can require a controlled guest reboot. The shipped stream remains 30 FPS with software encoding in either mode.

Qualify any Windows driver, WSL, Mesa, virglrenderer or QEMU update against hardware identity, preflight transfers/fences, stock guest/browser/recovery, clean shutdown and same-volume rollback before expanding the support label. No Intel/NVIDIA, native-Linux GPU or ARM GPU qualification is implied.

### What first launch does

The image carries the pinned Selkies bootstrap package but not the full ISO. On a fresh, dedicated storage volume it downloads the pinned official ISO at runtime, verifies its SHA-256, creates the managed qcow2 disk and installation seed, and runs the official unattended install. Partial bytes are bound to the exact URL, version and digest; matching transfers resume, while refused ranges restart explicitly. HTTPS-only transfers have at most five attempts, a four-hour overall deadline, a 30-second connection limit and a 60-second low-speed timeout. Only verified complete bytes are promoted. Corrupt final media or incompatible partial metadata require an explicit, exclusively locked, disk-free-download-only repair that preserves identity, checkpoint and lock. The runtime removes installer/seed media before guest provisioning and later boots only the managed disk.

An optional `compose.iso-cache.yml` overlay mounts an existing `INSTALLER_CACHE_DIR` read-only at `/installer-cache`, with host-path creation disabled. Entries are named by the pinned SHA-256 plus `.iso`; acquisition copies and verifies regular, nonsymlink entries into private instance storage. Cache misses use HTTPS, while corrupt entries fail explicitly without changing the shared source. This cache shares only immutable installer bytes, never guest disks or managed state.

An absent checkpoint plus absent primary disk is the sole condition that authorizes a new managed disk. The following are safe failures, not reset requests: unknown/preexisting disks or ISO media, an initialized checkpoint with a missing disk, corrupt cached ISO, a changed installed identity, multiple managed disks, an inaccessible storage directory, invalid settings, missing secrets, or a second process claiming the same volume. Only `/storage/data.qcow2` is managed: preflight rejects every pinned upstream root image/device alias (`/disk`, `/disk1`–`/disk6`, `/dev/disk1`–`/dev/disk6`, numbered `data`/`disk` image names), secondary storage directory and media fallback, including dangling links, before creating state or opening a guest disk.

The public landing page is available during installation. It exposes a sanitized phase and an authenticated recovery-console link; **Open desktop** stays disabled until the managed guest is ready. The status page is not proof that a graphical session is healthy.

## HTTPS, LAN access, and browser trust

Only one public container port is published: host `HTTPS_PORT` to container TLS port `8443`. Caddy provides `https://TLS_HOST:8443` internally with an internal persistent CA; the client-facing public origin uses `HTTPS_PORT` (or omits `:443`). Every public route is protected by HTTP Basic authentication: the landing page, status endpoint, recovery console and its assets/WebSockets, static assets, and `/desktop/` including desktop WebSockets.

The gateway rejects `Origin: null` and any nonempty Origin that is not the exact configured public origin. Top-level navigation without an Origin remains available after authentication. Recovery console VNC is loopback-bound inside the container; raw remoting, SSH, VNC, QMP, and plain HTTP are not published.

Version-pinned patches keep the upstream software/native-GPU VNC branches and the new Windows GPU branch loopback-only, and replace nginx's colon-delimited plaintext password with an OpenSSL SHA-512-crypt hash generated through stdin. This preserves passwords containing `:` without changing the upstream console authentication requirement. IPv6 hosts and numeric ports are canonicalized before exact-origin comparison. The Windows GPU browser console has been exercised; native-Linux GPU branches and real IPv6 LAN clients remain unverified.

After the gateway has started, export the public root certificate with Compose:

```text
docker compose cp omarchy:/storage/tls/caddy/pki/authorities/local/root.crt ./omarchy-root.crt
```

Import that exported **public root certificate** manually into each intended client trust store, then browse to `https://<TLS_HOST>:<HTTPS_PORT>/` and authenticate with `WEB_USERNAME` and `web_password`. Use the configured IP/DNS name exactly. Do not use certificate-warning bypasses, disable certificate validation, add browser exceptions, or import the CA automatically through the container. Until trust is explicitly installed, sensitive browser APIs may be unavailable; that is expected security behavior, not a condition to work around.

This trust setup applies to browser access, not to backend implementation or protocol verification. The latter can validate TLS using an exported public CA supplied only to the test client. It must not disable certificate checks or claim to bypass browser-enforced secure-context or permission rules.

The CA directory lives in `/storage/tls`, so it persists with the guest. Its private material is sensitive and unencrypted at rest. Exporting the public root certificate does not make a route unauthenticated and must not be implemented as a public download endpoint.

The operator is responsible for exposing only the chosen LAN port through host/network firewalls and for limiting LAN reachability. The service does not open host firewall rules or supply DNS.

## Browser Super-key setting

In the normal `/desktop/` client, open **Super key** at the bottom right. Choose **F8** (default), **F9**, or **Off**. With F8 selected, hold F8 while pressing the usual Omarchy shortcut: **F8+Enter** opens a terminal and **F8+2** selects workspace 2. This is a held modifier, not a sticky toggle. Click the desktop before using shortcuts; laptops may require Fn to send an actual function key.

The choice is saved in this browser's local storage for the current origin, so another browser/profile or a changed hostname/port has its own setting. If storage is blocked, the control reports that the setting lasts only for this session. **Off** restores ordinary F8/F9 behavior. The guest's stock Super bindings and configuration are not rewritten.

Use the selected function key instead of the physical Windows/Command key. Ordinary web pages cannot guarantee interception of host-reserved shortcuts such as Windows+L or Ctrl+Alt+Delete. The alternate-key setting does not require fullscreen, Keyboard Lock, or any additional browser permission; it does not bypass the desktop connection's existing TLS/authentication requirements. The recovery console is separate and does not use this selector.

Provisioning publishes the pinned native Selkies client plus the keyboard control in an owned guest web root. Asset changes are reconciled on existing guests as well as fresh installs; their revision participates in the remoting-service environment so updated assets restart that service. No upstream package files are patched.

## Guest desktop, media, and sharing contract

After provisioning, the guest autologins its configured user into the stock `omarchy.desktop` session. The software profile uses the documented user UWSM extension (`LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe`); it does not inject obsolete global `WLR_*` settings. The optional GPU profile omits those overrides. This ISO's Hyprland uses Lua configuration; the initial resolution extension is `~/.config/hypr/omarchy-docker-monitor.lua`, loaded by the stock user `monitors.lua`. Guest suspend/hibernate is disabled; screen locking remains enabled. A scoped logind power-key override lets QEMU's ACPI shutdown power the guest off instead of being ignored.

Selkies is configured as a user service within the stock graphical session and connects to the actual UWSM Wayland socket. It uses CPU capture/encoding, authenticated `/desktop/` WebSockets, the resolved PipeWire default-sink monitor, native virtual microphone handling, and `/dev/video10` (`BrowserWebcam`) supplied by guest-only `v4l2loopback`. Microphone and webcam capture are off initially and begin only when the user enables them in the browser client. Command execution, session sharing, printing, dual display, and second-screen features are disabled. Browser upload/download uses the separate upstream `file_transfers` setting, which the launcher does not override; it is not disabled by the session-sharing switch and remains unqualified here.

The pinned microphone uplink carries **Opus packets**, not raw PCM, despite older server-side comments describing PCM. The bundled native libraries are `pcmflux`/`pixelflux` 2.1.0 inside the Selkies 2.0.0 package. Microphone toggle-off stops the client sender; the idle playback stream remains until socket disconnect. Disconnect removes the connection-owned playback stream and virtual-source module, while the reusable input null sink remains. Playback was also verified concurrently with microphone input and after reconnect, using the actual default sink rather than a test-only routing override.

The configured guest user is added to the `video` group for the virtual camera and to the guest `docker` group for ordinary guest Docker workloads. Docker-group membership is root-equivalent **inside the guest**; do not treat it as a reduced-privilege boundary. It neither exposes the host Docker socket nor grants the container access to it.

The host folder is the existing `./shared` bind mount. The guest mounts the upstream 9p tag at `/mnt/host` with `nofail,x-systemd.automount` and exposes `~/Shared` as a link to it. The project will not `chown` or `chmod` the host tree to force a test to pass. The host controls ownership and read-only state; a read-only host mount must remain read-only in the guest. `shared/` is external user data and is not included in a storage-volume backup.

## Persistence, restart, and recovery

The named Compose volume `omarchy-storage` holds at least the managed qcow2 disk, UEFI state, installation checkpoint/identity, installer cache, management key and pinned guest-host trust, and persistent TLS CA. Compose uses `restart: unless-stopped` and a two-minute stop grace period.

- Use `docker compose stop` for an intentional stopped instance. The wrapper converts SIGINT/SIGTERM into one controlled guest-runtime stop and waits for upstream ACPI cleanup.
- Use `docker compose down` **without `-v`** to remove the container while retaining its state. Never use `docker compose down -v` on data you intend to keep.
- A guest reboot preserves the disk and recovery console; the wrapper refreshes live checks after it returns. An in-progress install/configure restart preserves its checkpoint and disk rather than reformatting it.
- If installation, provisioning, runtime, or health fails, use the authenticated recovery console and container/guest diagnostics. The checkpoint records a sanitized error while retaining the last safe phase. Restarting is an explicit retry; it is not a disk-reset command.
- A stale/second container against the same storage volume is rejected by an exclusive storage lock before it can open the disk.

The guest remains intentionally unencrypted. Treat the stopped volume, `secrets/`, management key material, CA private key, and backups as equivalent in sensitivity to the guest's files.

## Explicit update and configuration operations

### Native guest updates

Run `omarchy update` in the stock Omarchy terminal for normal updates; `omarchy update -y` is its supported unattended mode. This retains Omarchy's snapshot/keyring/package/migration/update orchestration. Initial bootstrap uses its supported `omarchy update system pkgs` transaction before installing the remoting dependencies. Do not use bare `pacman -Syu` or bypass Omarchy's safeguards. Reboot when the native updater requires it. Matching kernel headers and DKMS are installed for the virtual camera; a kernel-update scenario is not qualified until remoting and `/dev/video10` are rechecked after that reboot.

Container rebuilds and restarts do not reinstall the guest. A post-update start/health failure is actionable: inspect it and preserve state; do not wipe the volume or suppress the check.

### Rotating web credentials or public port

On a ready instance, rotate the web Basic-auth password by privately replacing `secrets/web_password`; update `.env` if changing `WEB_USERNAME`, `HTTPS_PORT`, or `TLS_HOST`; then recreate the service with its selected profile, for example:

```text
docker compose -f compose.yml -f compose.kvm.yml up -d --force-recreate
```

Use the portable/GPU file set instead when that is the active profile. The recreated gateway uses the new web secret; the wrapper reconciles the credentials and exact public origin into guest remoting before live readiness. Old credentials must stop working. A ready instance does **not** read or require knowledge of the Linux password, but the shipped Compose file still mounts `secrets/guest_password`: retain an empty file there rather than deleting the mount source. `web_password` remains required. If the public port or TLS host changes, use the new exact URL and update LAN firewall/DNS as needed. Do not change `USERNAME`, `TZ`, or `KEYBOARD` to rotate web credentials.

This operation was exercised with an empty guest-password file, changed web username/password/port, and a long UTF-8 password containing spaces, quotes, backslash, dollar/backtick characters, and later a colon. New credentials worked at the gateway and guest remoting; old credentials were rejected, old Origin was rejected, and the original CA was preserved. This is transport/service evidence, not browser-media qualification.

## Offline backup and restore

Back up only after the source instance is stopped. A live qcow2 copy is not a consistent backup. The complete stopped storage volume is the offline backup unit; `shared/` is outside it and must be backed up separately if desired.

The examples below use an archive in the repository directory for clarity. Store that archive privately, outside version control, and do not overwrite a live source volume.

### POSIX shell

```text
docker compose down                         # deliberately no -v
project=omarchy-docker
source_volume=$(docker volume ls --format '{{.Name}}' \
  --filter "label=com.docker.compose.project=$project" \
  --filter 'label=com.docker.compose.volume=omarchy-storage')
test -n "$source_volume"
docker run --rm --entrypoint tar -v "$source_volume:/storage:ro" -v "$PWD:/backup" omarchy-docker:local \
  --sparse --acls --xattrs -C /storage -czf /backup/omarchy-storage-backup.tar.gz .
```

The default Compose project name is the repository directory name (`omarchy-docker`). If a different `-p` project name was used to launch the source, set `project` to that exact name. Confirm that the filtered query returns the one intended source volume before archiving.

Restore into a deliberately distinct project and named volume, never over the live source:

```text
restore_project=omarchy-restore
restore_volume="${restore_project}_omarchy-storage"
if docker volume inspect "$restore_volume" >/dev/null 2>&1; then
  echo "Choose a new restore project: target volume already exists." >&2
  exit 1
fi
docker volume create \
  --label "com.docker.compose.project=$restore_project" \
  --label 'com.docker.compose.volume=omarchy-storage' \
  "$restore_volume"
docker run --rm --entrypoint tar -v "$restore_volume:/storage" -v "$PWD:/backup:ro" omarchy-docker:local \
  --acls --xattrs --same-permissions -C /storage -xzf /backup/omarchy-storage-backup.tar.gz
docker compose -p "$restore_project" -f compose.yml -f compose.kvm.yml up -d
```

For an intentional portable or GPU restore, use the corresponding Compose file set in the final command. Stop the source before starting the restore because the default host port cannot be shared. A distinct restore volume must retain the same guest identity and CA without modifying the source volume.

### PowerShell

```powershell
docker compose down                         # deliberately no -v
$project = 'omarchy-docker'
$sourceVolume = docker volume ls --format '{{.Name}}' `
  --filter "label=com.docker.compose.project=$project" `
  --filter 'label=com.docker.compose.volume=omarchy-storage'
if ([string]::IsNullOrWhiteSpace($sourceVolume)) { throw 'Managed source volume not found.' }
docker run --rm --entrypoint tar -v "${sourceVolume}:/storage:ro" -v "${PWD}:/backup" omarchy-docker:local `
  --sparse --acls --xattrs -C /storage -czf /backup/omarchy-storage-backup.tar.gz .
```

```powershell
$restoreProject = 'omarchy-restore'
$restoreVolume = "${restoreProject}_omarchy-storage"
docker volume inspect $restoreVolume *> $null
if ($LASTEXITCODE -eq 0) { throw 'Choose a new restore project: target volume already exists.' }
docker volume create `
  --label "com.docker.compose.project=$restoreProject" `
  --label 'com.docker.compose.volume=omarchy-storage' `
  $restoreVolume
docker run --rm --entrypoint tar -v "${restoreVolume}:/storage" -v "${PWD}:/backup:ro" omarchy-docker:local `
  --acls --xattrs --same-permissions -C /storage -xzf /backup/omarchy-storage-backup.tar.gz
docker compose -p $restoreProject -f compose.yml -f compose.kvm.yml up -d
```

If `$sourceVolume` contains more than one line, stop and identify the intended source rather than archiving ambiguously. The restore is a verification copy, not an instruction to replace the source. When done, stop the restore with `docker compose -p omarchy-restore ... down` without `-v` if it should remain available for inspection.

## Pinned components and sources

Normal startup does not resolve a moving `latest` installer or remoting URL. The pins are recorded in [`versions.json`](versions.json):

| Component | Pin |
|---|---|
| QEMU runtime | `qemux/qemu:7.50@sha256:e7f6fda52503a546fd649670ba46e4bc23dc6dcef275bc3fac48877fbbc430df` |
| Caddy | `caddy:2@sha256:f2a1290d0463aad60660d4ec134943f183ee2a5f6c3eb7bf32dd984f2f020772` (2.11.7) |
| Omarchy ISO | `https://iso.omarchy.org/omarchy-4.0.4.iso` (4.0.4), SHA-256 `ddeded2758c48318d201dfdac905ecb28f570441883f0c052ea3cd5d05acf92d` |
| Selkies package | 2.0.0 x86-64 package, SHA-256 `39d195ac7acb2924f57cfa564aa97f2ede0d6a5f3c92720c1906142c824a8f74` |

Implementation/source anchors:

- [qemus v7.50 entry lifecycle](https://github.com/qemus/qemu/blob/v7.50/src/entry.sh)
- [official Omarchy unattended-install documentation](https://github.com/basecamp/omarchy/blob/master/manual/51-unattended-installs.md) and [Omarchy ISO integration fixture](https://github.com/omacom/omarchy-iso/blob/HEAD/test/integration.d/base-test.sh)
- [official Omarchy 4.0.4 checksum](https://iso.omarchy.org/omarchy-4.0.4.iso.sha256)
- [Omarchy login/session implementation](https://github.com/omacom/omarchy-iso/blob/HEAD/configs/airootfs/usr/share/omarchy-iso/orchestrator/phases_impl.py)
- [Selkies 2.0.0 settings](https://github.com/selkies-project/selkies/blob/2.0.0/src/selkies/settings.py) and [host-capture documentation](https://github.com/selkies-project/pixelflux#host-capture-external-compositors)
- [Caddy internal TLS documentation](https://caddyserver.com/docs/caddyfile/directives/tls#internal)

## Running the behavioral tests

The tests require Linux (`fcntl` storage locking). Run them in the built image without KVM, networking, secrets, or a guest disk:

```text
docker create --name omarchy-tests --network none --entrypoint python3 omarchy-docker:local -m unittest discover -s /opt/omarchy/tests -v
docker cp ./tests omarchy-tests:/opt/omarchy/tests
docker start --attach omarchy-tests
docker rm -v omarchy-tests
```

Check the test result before removing the container. The final command removes only this isolated test container and its anonymous volume, not a Compose guest volume.

The Super-key held-state regression tests require Node.js:

```text
node --test tests/test_keyboard.cjs
```

They cover release/heartbeat behavior, Off, physical-Super coexistence, and changing preferences while a key is held. Browser-to-guest shortcuts still require an actual interactive smoke run.

The executable backend probes are included in `.omarchy-media/`. They require host Python with `websocket-client` and `Pillow`, host FFmpeg, Docker access, and a ready disposable test guest. Run from the repository root, replacing the container, origin, username, and password-file path:

```text
python .omarchy-media/run.py --container TEST_CONTAINER --origin https://HOST:PORT --user WEB_USERNAME --password-file ./secrets/web_password --case clipboard
```

Repeat with `--case audio` for playback and microphone or `--case webcam` for the virtual camera. These probes change clipboard contents and exercise real guest audio/video devices; do not use an active personal desktop. They explicitly trust a temporary copy of the guest's public CA, never bypass TLS or modify browser trust, and write their measured outcome to `validation/backend-CASE.json`. A recorded failure is not a passing acceptance result.

## Acceptance scenarios and release status

Every row below remains an acceptance requirement. “Unverified” means no claim of success; it does not reduce the requirement.

| Scenario | Required observable outcome | Current status |
|---|---|---|
| Fresh install | On empty dedicated KVM storage without `/dev/dri`, official Omarchy installs without console typing; root is Btrfs; automatic stock Hyprland and browser desktop reach ready. | **Partially evidenced.** The final image completed a fresh unattended install through `ready`, including its controlled reboot, with Linux user `devuser` distinct from web user `browser.owner`. Btrfs, stock software-rendered Hyprland, Docker, and media removal passed; actual H.264 decoded to a 1280×720 desktop frame. Real-browser qualification remains unverified. |
| Development desktop | In browser: terminal/editor type and save `omarchy-container-check`, workspace switch, web page, native build/run, and guest `docker run --rm hello-world` over a five-minute exercise without frozen/missed input. | **Partially evidenced.** Native compilation and ordinary unprivileged-user guest Docker passed, including after restore. An isolated real Chromium client rendered the desktop, unlocked the guest, opened the stock terminal with F8+Enter, switched workspaces with F8/F9, and typed a command that wrote an exact marker. Preference persistence, Off, key release, and remoting reconnect passed. The editor/web-page/five-minute scenario remains unverified. |
| Faster Windows desktop | Pass the [cadence, latency, efficiency, fidelity and full-path performance gates](#faster-desktop-acceptance-gates) on the named Windows host and actual Windows browsers; retain raw repeated A/B evidence. | **Unverified release gate; measured GPU benefit recorded.** Normalized 60 FPS GPU/software comparison improved cadence and reduced VM CPU use; GPU input p95 remained 115.6–118.6 ms, above the 100 ms gate. Three balanced pairs, physical Windows/LAN, development/fidelity and full media gates remain open. Shipped defaults are unchanged. |
| Windows accelerated rendering | Explicit backend preflight, actual AMD host GL plus guest VirGL/stock Hyprland, recovery/capture/reboot and performance improvement; no silent software fallback. | **Implemented with AMD evidence.** Coherent optional runtime, external EGL/VirGL transfers/fences, accelerated stock guest/browser, noVNC input, graceful poweroff and software→GPU recreation passed on disposable storage. Other drivers/adapters and full faster-desktop/media/update qualification remain open. |
| Stable desktop geometry | First browser attach/reconnect and client density changes preserve actual guest/video resolution and scale; intentional operator monitor changes remain honored. | **Current defect reproduced.** Client attachment changed 1280×720 to 1024×768. Explicit clone-only manual geometry normalized the benchmarks; permanent reconciliation remains open. |
| Clipboard | Copy `clipboard-check-Ω-42` host→guest and guest→host exactly; permission denial exposes actionable UI rather than silent loss. | **Backend verified.** Exact Unicode text round-tripped between authenticated WSS and real `wl-copy`/`wl-paste` on the stock Wayland session. Multipart transfers preserved Unicode, CRLF, tabs, and trailing spaces; reconnect read the current guest clipboard. Browser clipboard permissions and denial UI remain unverified. See [backend evidence](validation/backend-clipboard.json). |
| Audio and microphone | Guest clip plays audibly; enabled browser microphone records intelligible speech; disabling/revoking/disconnecting stops capture. | **Backend verified with synthetic signals.** A 733 Hz guest playback fixture survived WSS/Opus decoding before, during, and after microphone use. A distinct 997 Hz uplink reached the real guest microphone recorder; sender stop produced silence, resume restored it, and disconnect removed owned resources and left silence. No downlink packets followed `AUDIO_STOPPED`. Physical speakers/microphones, browser permissions, and capture-track release remain unverified. See [backend evidence](validation/backend-audio.json). |
| Webcam | Enabled browser camera reaches guest `BrowserWebcam`; `/dev/video10` has a live changing image and `v4l2-ctl --device=/dev/video10 --all` succeeds; revocation/reconnect leaves no stale unauthorized capture. | **Synthetic backend verified; physical browser qualification remains open.** The [baseline](validation/backend-webcam-before-timeout.json) retained private frames. The corrected pinned `v4l2loopback-omarchy-dkms` package clears stale timeout state on new frames and initializes the pending I420 format to black. The [current probe](validation/backend-webcam.json) proves correct changing 1280×720 frames, ongoing black output after the 1000 ms stop/disconnect timeout, same-socket restart, and reconnect without prior-session patterns. Complete probes also pass after [remoting restart](validation/backend-webcam-after-remoting-restart.json), [guest reboot](validation/backend-webcam-after-guest-reboot.json), and [actual interactive migration](validation/camera-upgrade.json). Physical capture, browser permission denial/revocation, and browser indicators remain separate acceptance gates. |
| Same session / recovery | Lock guest, unlock through authenticated QEMU console, reboot, retain recovery console, then reconnect normal desktop/media. | **Partially evidenced.** TLS-validated RFB input previously unlocked the native lock. Normal-browser unlock/reconnect and stock desktop return after reboot/recreation have evidence. The accelerated noVNC browser console displayed changing content, delivered a unique key and returned to the same normal desktop sequence. Browser-console lock/unlock and full browser-media reconnection remain unverified. |
| Host sharing | Host-created unique file is read through `~/Shared`, guest edit round-trips to host, and a read-only host mount stays read-only. | **Evidence recorded on Windows.** Exact round trip succeeded without changing host ownership; recreation with a read-only bind rejected guest writes with `Read-only file system`. |
| Persistence | Guest-only file/package, container `down` without `-v`, recreate: same file/package/machine identity/CA and no ISO provisioning. | **Evidence recorded on Windows.** Guest file, installed `tree` package, machine identity, and exact public CA persisted through removal/recreation; disk-only boot and live services returned without a Linux-password secret. |
| Interrupted install/configure | Stop/restart preserves disk; either recovers or reports a preserved-disk recovery error; interrupted configuration resumes without reinstall. | **Evidence recorded on Windows at two distinct boundaries.** During early growing disk writes, before installer reboot, forced interruption preserved the incomplete disk and reached the explicit SSH-deadline recovery error; authenticated recovery remained live. Interruption at the installer's first reboot instead resumed configuration to `ready`. Earlier package/network configuration failures also resumed on the installed disk. This does not claim every possible power-loss timing was tested. |
| Isolation and errors | Missing credentials, unavailable KVM primary profile, wrong ISO checksum, unknown disk, and second writer fail explicitly before destructive work; no stock/default web password. | **Evidence recorded.** Actual negatives covered missing credentials, CPU 0, unavailable KVM, unknown disk, concurrent storage lock, and corrupt cached ISO. |
| LAN security | Another LAN client receives refusal for unauthenticated landing/status/desktop/console/WebSocket routes; only intended TLS port is published; untrusted CA cannot use sensitive browser APIs until explicit trust. | **Partially evidenced.** Gateway authentication/origin checks were exercised (401 all routes, 403 foreign/null Origin, 200 exact Origin); browser trust was correctly blocked with `ERR_CERT_AUTHORITY_INVALID` and was not bypassed. Trusted-browser sensitive-API qualification remains unverified. |
| Guest update | Create Omarchy snapshot, run supported update, reboot, and retain files, remoting, microphone, and rebuilt webcam module; otherwise fail release qualification rather than weaken safeguards. | **Partially evidenced.** Native snapshots and `omarchy update -y` completed, then a real reboot retained files, stock desktop, remoting, and camera-device checks. The repository offered no newer kernel, so post-kernel-upgrade DKMS rebuild and browser-media continuity remain unverified. |
| Backup/restore | Stop, copy whole storage, restore into a distinct named volume: same guest files/identity/CA; never overwrite live source. | **Evidence recorded on Windows.** Complete stopped-volume copy compared equal with `diff -qr`, then booted in a separate Compose project with the same guest identity/file/package/CA and working remoting/Docker. Source remained stopped and untouched. Archive examples above were not the copy method used in that scenario. |
| Web credential and port rotation | On initialized guest, rotate web credentials and public port: new desktop/console origin works, old credentials fail, no guest password/reprovisioning required. | **Evidence recorded at service/transport level on Windows.** New credentials worked at gateway, remoting, and recovery transport; old credentials/Origin failed. Empty Linux-password secret and persistent CA verified. Browser-media reconnection remains unverified. |
| Compatibility: macOS | Native container architecture with `KVM=N` completes install and interactive desktop check; record actual Mac architecture/performance/integrations. | **Experimental; unverified.** |
| Compatibility: Linux ARM64 | Native ARM64 container architecture with `KVM=N` runs x86 guest under TCG on real hardware. | **Experimental; unverified.** Multi-architecture build success alone is insufficient. |

## Current evidence

The following observations are deliberately narrow:

- The corrected camera package was installed through native pacman/DKMS hooks. The real consumer passed all five active/idle/reconnect stages after remoting restart and an in-guest reboot. An explicit `docker compose exec -it omarchy /opt/omarchy/src/camera-upgrade.sh` migration from the stock driver then passed with a hidden sudo prompt, unchanged guest machine identity, verified new boot/kernel/module/health, and a complete subsequent probe. Deliberate user-working-directory Python import sentinels were not executed by the privileged migration. See [migration evidence](validation/camera-upgrade.json) and [reboot evidence](validation/camera-guest-reboot.json). These are synthetic backend checks, not physical browser-camera qualification.
- A real provisioning resume reused the completed native package receipt: both the receipt and `/var/log/pacman.log` retained their exact hashes and modification times while session configuration and the required controlled reboot reached ready. See [package-resume evidence](validation/setup-package-resume.json). Later deliberate stock-driver replacement belonged to the separate migration fixture and is not part of that reuse claim.

- Fresh-install acquisition was exercised through the real supervisor/upstream `execve` boundary with its inherited exclusive storage claim. The read-only cache supplied the pinned 6,185,304,064-byte official ISO; verification completed and the guest advanced into installation/configuration. This observation does not by itself qualify subsequent provisioning or media.

- Twenty isolated Python `unittest` behavioral tests passed in the Linux image: the existing sixteen state/locking/checkpoint and endpoint/password boundaries plus four graphics-mode/adapter cases. Earlier shipped Bash/Python parsing and six keyboard tests have recorded passes; those unchanged checks were not rerun for the graphics backend. These checks do not replace actual desktop/media runs.
- On the current Windows x86-64 Docker Desktop/WSL2 host, the actual `/dev/kvm` ioctl returned API version 12. No `/dev/dri` device was mapped.
- After two earlier unattended ISO runs reached SDDM, the final reviewed image completed a new disk-free install through `download → install → configure → ready`, including its controlled ACPI stop/start, without console typing or manual guest fixes. Linux user `devuser` differed from web user `browser.owner`. Root was Btrfs; stock Hyprland used the Lua 1280×720 monitor extension and software-rendering environment; ordinary guest Docker passed; installer/seed media were absent. See [`validation/windows-final-fresh-install.txt`](validation/windows-final-fresh-install.txt).
- A separate final-image install was deliberately interrupted with container SIGKILL on the real guest-reset event after disk writes, while its durable phase was still `install`. Restart used the same primary disk inode (`313871`), reached `configure`, performed the controlled reboot, and became `ready`; QMP then confirmed no attached installer/seed. See [`validation/windows-interrupted-install.txt`](validation/windows-interrupted-install.txt). The interruption occurred at installer reboot, not mid-format.
- A second interruption targeted early disk writes, before installer reboot: qcow2 grew from 2,686,976 to 3,276,800 bytes before the VM was paused and its container killed. After restart, the unmodified production SSH deadline expired with “Installation did not reach management SSH; disk preserved. Use the recovery console.” Disk inode (`185771`) and size (`3,276,800`) remained unchanged. Authenticated HTTPS exposed that failure, and certificate-validated recovery WSS still returned the real RFB greeting. See [recorded outcome](validation/windows-format-interruption.txt) and [actual interrupted installer surface](validation/windows-format-interruption.png).
- `v4l2-ctl` reports `/dev/video10` as a real `BrowserWebcam` v4l2loopback output. The resolved PipeWire default sink is `auto_null`. Neither observation proves browser webcam forwarding, audio playback, or microphone capture.
- Browser-independent clipboard checks compared exact bytes between WSS and real Wayland clipboard producers/consumers, including 60,800-byte inbound and 60,816-byte outbound multipart content and reconnect. Audio checks decoded the expected 733 Hz playback signal from WSS and recorded a separate 997 Hz microphone stimulus inside the guest, including simultaneous duplex operation. Microphone stop and disconnect recordings had zero measured PCM RMS; downlink stop emitted no further audio packets. These are real backend paths driven by explicitly synthetic fixtures, not physical-device or browser claims. See [clipboard evidence](validation/backend-clipboard.json) and [audio/microphone evidence](validation/backend-audio.json).
- Host-folder round trip and read-only enforcement both passed without host permission changes.
- A native `cc -Wall -Wextra -Werror` build printed `omarchy-container-check`. Ordinary `docker run --rm hello-world` succeeded as the configured user after Docker-group provisioning and again after offline restore; the host Docker socket was never mounted.
- Native Selkies 2.0.0 captured the stock external Wayland session over authenticated, certificate-validated WSS. Earlier JPEG decoding produced two 1280×180 stripes. On the final fresh guest, the default CPU H.264 encoder produced a stream that FFmpeg decoded to a real 1280×720 stock desktop frame, including wallpaper, panel, cursor, and notifications. The client explicitly trusted only an exported public CA; host/browser trust was unchanged. This proves backend capture/encoding/transport, **not** browser rendering, audio, microphone, webcam, clipboard, or sustained interactive performance.
- Paced TLS-validated RFB input opened the stock terminal, wrote exact `AaZz09_:-`, and unlocked the native Omarchy screen lock. Earlier unpaced test keystrokes did not unlock it; that was not passing evidence. The newer GPU evaluation also exercised actual browser noVNC framebuffer/input; browser-console lock/unlock remains unqualified.
- Gateway checks observed HTTP 401 for unauthenticated routes; HTTP 403 for foreign/null Origin; HTTP 200 for exact Origin; a long UTF-8 special-character password; and IP TLS `default_sni`. Those tests do not qualify browser media or a trusted real-browser session.
- The initial Windows-browser attempt correctly refused the untrusted internal CA with `ERR_CERT_AUTHORITY_INVALID`; its trust store was not changed. Later keyboard validation used a disposable Linux Chromium container with the exported public CA trusted only inside that container's NSS store. No certificate-validation bypass was used.
- The actual `/desktop/` client in that isolated Chromium browser had `isSecureContext=true` and exercised the real guest's stock shortcuts: default F8+Enter opened `foot`; F8+2 and F9+3 changed workspaces; F9 remained held across the backend's two-second stale-key window via the native heartbeat. Ordinary typing after release wrote exactly `omarchy-super-key-check`; unselected F8 and Off-mode F9 did not switch workspaces. Selector focus released Super, native keyup tracking cleared, Off survived page reload, and the final client reconnected after asset reconciliation without losing the existing terminal. Repeating reconciliation preserved the revision and did not restart remoting. Six held-state Node regression cases passed. See [measured keyboard outcome](validation/browser-super-key.json) and [actual browser surface](validation/windows-super-key.png). This does not qualify physical Windows-key capture or browser media.

- Complete stopped-volume copy/restore, guest file/package/machine identity, web credential/port rotation without the Linux password, and exact CA persistence passed. See [`validation/windows-persistence-rotation.txt`](validation/windows-persistence-rotation.txt) and [`validation/windows-restored-runtime.txt`](validation/windows-restored-runtime.txt).
- The normal native updater completed with no new kernel available. It reported that the shell did not become ready after its SSH-invoked restart; the subsequent real reboot restored the stock shell/desktop. No safeguard or health failure was suppressed.
- Actual console captures: [fresh final-image desktop](validation/windows-fresh-desktop.png), [stock restored desktop](validation/windows-restored-desktop.png), [recovered terminal after screen unlock](validation/windows-recovery-unlocked.png), and [original unattended SDDM result](validation/windows-unattended-sddm.png). [Decoded H.264 desktop output](validation/windows-selkies-h264.png) is an actual remoting frame, not a browser screenshot; the earlier [JPEG stripe](validation/windows-selkies-capture.png) is only a partial frame.
- The [Windows graphics evaluation](validation/windows-graphics-evaluation.json) records actual AMD D3D12 EGL capability, the stock QEMU DRM failure, and five isolated browser-presentation/input/CPU measurement blocks. See the [performance section](#desktop-performance-and-windows-graphics-backend) for interpretation and [visible workload](validation/windows-graphics-workload.png). These observations do not establish accelerated guest graphics, physical Windows-browser performance, or a completed media regression.
- The [implemented WSL GPU evaluation](validation/windows-wsl-gpu.json) adds coherent Mesa/VirGL/QEMU hardware preflight, a reproduced/fixed D3D12 fd-zero shutdown deadlock, stock VirGL/D3D12 Hyprland, real browser input/presentation, software rollback/GPU return, graceful poweroff, actual noVNC recovery input, clipboard/audio/microphone backend regressions and gateway negatives. Both standard and GPU image targets built. The original storage/configuration remained unchanged. Measurements and exclusions are detailed above; this is not a completed faster-desktop release qualification.

Remaining release gates: the faster-desktop targets and permanent client-attachment geometry reconciliation; physical Windows Chrome/Edge use, browser clipboard and physical audio/microphone/webcam behavior and revocation; five-minute interactive development exercise; supported **kernel-changing** update/media continuity; another physical LAN client; other Windows GPU/driver combinations; Linux primary/GPU execution; native macOS and Linux ARM64 execution; Firefox/Safari compatibility. User browser/host trust remains unchanged; isolated Chromium keyboard/performance/recovery evidence is not full browser/media qualification. No native Linux/Mac/ARM runtime host was available. These missing prerequisites are not substituted with build success or a different desktop.
