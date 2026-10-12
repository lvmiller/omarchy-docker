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
- Clipboard and synthetic playback/microphone backend probes passed again in accelerated mode, including Unicode/multipart/reconnect and duplex/stop/resume behavior. Unauthenticated landing/desktop/console HTTP and desktop WSS returned 401; foreign/null Origin returned 403, while authenticated exact Origin returned 200. Physical media, webcam operation in this accelerated comparison, and a second LAN client were not qualified by that run.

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

## Prerequisites and private release delivery

The operator needs Python 3.10+, a running Linux Docker daemon, Docker Compose v2.30+, Docker registry access for the selected image, a dedicated project directory, and an intended TLS DNS name/IP. KVM profiles also require an x86-64 Docker daemon exposing `/dev/kvm`; standard ARM64/macOS use a native-architecture container with an x86 guest under TCG, not KVM. WSL GPU is amd64-only and requires KVM, `/dev/dxg`, matching daemon-visible `/usr/lib/wsl` libraries, and the dedicated WSL image. Native Linux GPU remains a separate x86-64 render-node profile.

Private setup prereleases are published on the [releases page](https://github.com/lvmiller/omarchy-docker/releases). Select a tag explicitly rather than a moving `latest`; replace `CHOSEN_TAG` below with that selection:

```text
gh auth login
gh release list --repo lvmiller/omarchy-docker
gh release download CHOSEN_TAG --repo lvmiller/omarchy-docker --pattern "omarchy-docker-*.zip"
```

Extract into a new dedicated directory and run subsequent commands there. Authenticate Docker separately with `docker login ghcr.io -u YOUR_GITHUB_LOGIN`; use a PAT (classic) with `read:packages` and package access at its password prompt, with organization SSO authorization when applicable. Never put tokens in command arguments or `.env`.

GitHub Release credentials do not grant registry access by implication. A release is selected by its operator-chosen tag and immutable image digest, never a moving `latest` tag. Before use, check `release.json`: it records the release version, source repository/revision, standard and WSL image references/digests, pinned dependencies, and SHA-256 hashes of the release assets. Verify every release file listed in `SHA256SUMS`. The assembled ZIP contains required helpers/settings and image-only Compose definitions; it cannot introduce a normal implicit source build.

### Safe initialization and persisted profile selection

For a new deployment:

```text
python setup.py init --profile kvm --tls-host desktop.example.test
docker compose pull
python setup.py doctor
python setup.py up
```

The root `--project-dir PATH` option may precede any command when operating on another extracted project. `init` supports `--profile {tcg,kvm,gpu,wsl-gpu}`, `--tls-host`, `--project-name`, `--image`, `--base-image`, `--build`, and repeatable `--compose-file PATH`. It copies `.env.example` only when `.env` is absent, fills missing defaults/TLS host, creates only missing protected `shared/` and `secrets/` inputs, and generates distinct protected guest/web passwords only when their files are absent. It preserves existing `.env`, password files, private override paths, and persistent deployment rather than resetting an instance.

`init` persists `COMPOSE_FILE`, `COMPOSE_PROJECT_NAME`, and `COMPOSE_PATH_SEPARATOR`. It retains pre-existing private entries in `COMPOSE_FILE` and appends `--compose-file` entries after the selected managed files. The persisted selection is why normal lifecycle commands are plain `docker compose …`. An explicit `-f` replaces that entire list: it must repeat every managed and private override, or it can silently select different mounts/secrets. Do not export conflicting Compose-selection variables; `doctor` warns if inherited values differ. `--project-name` cannot change an existing deployment name.

Resolve the prospective managed/private Compose selection before creating inputs. Preserve the existing resolved project name, retained private overrides and their actual secret/shared paths; failure must not silently select another deployment. Existing named shared volumes are supported without creating or changing them.

For standard/TCG/Linux-GPU profiles, `init` takes the standard immutable image from `release.json` or accepts `--image <immutable-standard-reference>`. The WSL profile takes both release references from `release.json`; `--image <immutable-wsl-reference>` and `--base-image <immutable-standard-reference>` remain explicit custom-reference options, and the latter is required when no standard base image is already persisted.

Source builds are developer opt-in only:

```text
python setup.py init --profile kvm --tls-host desktop.example.test --build
docker compose build --pull
python setup.py doctor
python setup.py up
```

`--build` is incompatible with `--image` and `--base-image`, adds `compose.build.yml`, and selects the final target (or the WSL GPU target for `wsl-gpu`). Normal base and WSL overlays remain image-only and must not build implicitly.

`guest_password` and `web_password` are separate 1–256-byte UTF-8 secrets (after one optional terminal LF/CRLF); embedded newlines, NUL, BOM and invalid UTF-8 are rejected. Use distinct values; `init` generates distinct missing credentials, but runtime validation does not reject equal existing values. The guest secret is only for first-install Linux login/lock/sudo provisioning; the web secret is always required for gateway authentication. Do not store either in `.env`, commands, logs, source control, screenshots, or tickets. After durable `ready`, the guest secret is not read, but its Compose mount source must remain as an existing file and may be empty. Changing it never changes the installed Linux password.

`USERNAME`, `TZ`, and `KEYBOARD` are protected first-install identity settings. Windows operators must set the guest `USERNAME` in `.env`; the ambient Windows variable is not the guest identity. `DISK_SIZE` is qcow2 capacity rather than preallocated host consumption; it can increase but cannot shrink an existing disk, and filesystem growth remains a guest operation.

### Read-only doctor and launch phases

`python setup.py doctor` never initializes inputs, creates volumes, pulls images, or starts the VM. It resolves the persisted model and checks daemon/Linux availability, settings/secret contract, actual shared/secret mounts, port ownership, installed identity, KVM API version 12, and the configured GPU validator. The selected image must already be local: a missing image is an explicit prerequisite failure, not evidence of a missing KVM device or timezone. Pull the authenticated private image or explicitly build the source image first; image-dependent checks are not run until it is available. Existing storage/checkpoints are inspected read-only; inaccessible or malformed metadata is an error. Capacity results and warnings are not workload-sizing guarantees.

```text
python setup.py up --no-wait
python setup.py wait --timeout 14400
```

`up` uses `docker compose up --detach --no-build`; one explicit `--timeout` budget covers pull/recreation and the subsequent wait. `wait` prints phase/substage changes and requires both a durable `ready` checkpoint and live runtime health. A transient public failure during a ready guest's reboot or service restart is not a reset instruction; wait for recovery, subject to the same deadline. An exited/dead container or an installation/configuration failure requires diagnostics and a storage-preserving retry. After an intentional remoting restart, run `python setup.py wait` before starting media probes.

### Profiles, installation media, and cache

| Profile | Image/Compose selection | Scope |
|---|---|---|
| `kvm` | Standard immutable image + `compose.yml`, `compose.kvm.yml` | Primary Windows/Linux x86-64 path; KVM fails closed instead of falling back to TCG. |
| `tcg` | Standard immutable image + `compose.yml` | Experimental x86 guest emulation on native container architecture; macOS and Linux ARM64 remain unverified. |
| `gpu` | Standard immutable image + base/KVM/native-Linux GPU overlays | Native Linux x86-64 only; selected render node, software remoting encoding. |
| `wsl-gpu` | Standard base plus dedicated immutable WSL GPU image + base/KVM/WSL overlays | Windows/WSL amd64 only; `/dev/dxg` and read-only matching WSL libraries; shared VirGL/D3D12, not PCI/VFIO, CUDA, Vulkan/Venus, zero-copy, or hardware encoding. |

The optional WSL stack remains a private pinned Mesa/virglrenderer/QEMU build. It does not change the ordinary software profile, its shipped 30-FPS software-x264 stream cap, or the existing qualification limits for geometry, browser/media, Windows client/LAN, driver variants, and performance gates. `compose.gpu.yml` is not a WSL substitute.

On empty dedicated storage, startup downloads the pinned official ISO, binds partial data to the exact URL/version/digest, resumes only matching bytes, verifies SHA-256 before promotion, installs unattended, provisions packages, and performs a controlled reboot. Refused byte ranges restart cleanly; corrupt complete media/binding fails closed. The guarded repair operation is allowed only for a disk-free `download` checkpoint and removes only installer media/partial/binding state under the exclusive claim. It is never a reset of installed storage:

```text
docker compose stop omarchy
docker compose run --rm --no-deps --entrypoint python3 omarchy /opt/omarchy/src/installer.py repair
docker compose up -d
```

`compose.iso-cache.yml` is an explicit overlay for an existing absolute `INSTALLER_CACHE_DIR`. It mounts the cache read-only, with host-path creation disabled. A regular, nonsymlink entry named `<pinned ISO SHA-256>.iso` is copied and verified into private storage; the cache is never populated, modified, moved, or hard-linked. A miss uses pinned HTTPS, and a corrupt cache entry fails explicitly. Only these immutable ISO bytes may be shared between deployments.

## HTTPS, LAN access, and browser trust

Only one public container port is published: host `HTTPS_PORT` to container TLS port `8443`. Caddy provides `https://TLS_HOST:8443` internally with an internal persistent CA; the client-facing public origin uses `HTTPS_PORT` (or omits `:443`). Every public route is protected by HTTP Basic authentication: the landing page, status endpoint, recovery console and its assets/WebSockets, static assets, and `/desktop/` including desktop WebSockets.

The gateway rejects `Origin: null` and any nonempty Origin that is not the exact configured public origin. Top-level navigation without an Origin remains available after authentication. Recovery console VNC is loopback-bound inside the container; raw remoting, SSH, VNC, QMP, and plain HTTP are not published.

Export only the public root certificate after the gateway exists:

```text
python setup.py ca-export --output omarchy-root.crt
```

The command prints its SHA-256 fingerprint, refuses to overwrite a different certificate without explicit `--force`, and never installs trust. Compare the fingerprint and manually import the public certificate into the intended client store; remove trust by deleting that fingerprint from that same store. Do not export the private CA key, auto-install trust, bypass a certificate warning, disable certificate validation, add a browser exception, or expose plain HTTP. Explicit browser trust and user permission remain prerequisites for browser media; backend TLS checks with the exported public CA are not physical-device/browser acceptance.

The CA directory persists in `/storage/tls` with private material. The operator controls DNS, client trust, and LAN firewall exposure; the service changes none of them.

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
- Only `/storage/data.qcow2` is managed. Unknown disks/media and every pinned upstream root/numbered disk, device, secondary-storage and media fallback—including dangling links—are rejected before initialization or opening a guest disk. An initialized checkpoint with a missing primary disk is a recovery error, never permission to recreate it.

The guest remains intentionally unencrypted. Treat the stopped volume, `secrets/`, management key material, CA private key, and backups as equivalent in sensitivity to the guest's files.

## Explicit update and configuration operations

After `init`, ordinary lifecycle operations use the persisted selection:

```text
docker compose ps
docker compose logs --tail 100 omarchy
docker compose stop
docker compose up -d
docker compose down                         # deliberately no -v
```

Do not add `-v` or prune the volume. Explicit `-f` replaces the persisted file list and is safe only when it repeats every managed and private override. Recreating a selected immutable release image uses `docker compose up -d --force-recreate`; it restarts the guest but does not reinstall or roll it back. A source build is selected only by rerunning `init --build`, never as an ordinary Compose fallback.

### Native guest and virtual-camera updates

Run `omarchy update` (or its supported unattended `omarchy update -y` form) in the stock Omarchy terminal; do not replace it with bare `pacman -Syu` or bypass its snapshot/keyring/migration safeguards. Reboot when it requires one. Container restarts do not reinstall the guest, and a post-update health failure must preserve the disk for diagnosis.

The virtual camera is the pinned custom `v4l2loopback-omarchy-dkms` package, `0.15.4.omarchy1-1`, built from pinned upstream source. Its package/DKMS ownership includes a 1000 ms privacy timeout and I420-black behavior; neither a browser nor the host owns or can safely replace that module. A fresh install provisions it and requires an observed controlled reboot.

The guest deletes a stale receipt before this complete package block. It writes the root-owned receipt only after the supported Omarchy update, headers/utilities, pinned Selkies archive, custom camera archive, package versions, policy hashes, and selected-kernel `modinfo` agree. A staged boot ID requires an observed *different* boot before provisioning can complete; this is a correctness/safety condition, not a speed measurement.


For an already-ready older guest, use the explicit interactive migration:

```text
docker compose exec -it omarchy /opt/omarchy/src/camera-upgrade.sh
```

The guest user supplies `sudo`; the migration never reads password files or stores credentials. It verifies regular-file inputs into root-owned staging and runs privileged Python with `-I`, without trusting the guest user's working directory or imports. It never unloads an active camera. A requested reboot must recover within the 600-second readiness window with a different boot ID, the selected installed kernel, matching loaded/on-disk module, and a passing runtime healthcheck; a dropped SSH connection is not sufficient. A matching installation is a no-op. An actual migration from stock `v4l2loopback-dkms 0.15.4-2` passed, including hidden sudo input, unchanged guest identity, and a subsequent complete webcam probe. A future kernel-changing update still requires its own post-update remoting/media qualification; physical browser-camera behavior and revocation are not established by this backend migration.

### Rotating web credentials or public port

On a ready instance, privately replace `secrets/web_password`; edit `.env` only for `WEB_USERNAME`, `HTTPS_PORT`, or `TLS_HOST`; then run:

```text
docker compose up -d --force-recreate
```

The recreated gateway reconciles the new web secret and exact public origin before live readiness. Old credentials must stop working. A ready instance neither reads nor requires the Linux password, but the shipped Compose mount source for `secrets/guest_password` must remain as an existing (possibly empty) file. `web_password` remains required. Changing the guest secret does not rotate the Linux password; do not change `USERNAME`, `TZ`, or `KEYBOARD` during credential rotation. Use the new exact URL and update DNS/firewall exposure if the public host/port changes.

This operation has transport/service evidence only; it is not browser-media qualification.

## Offline backup and restore

Back up only after the source instance is stopped. A live qcow2 copy is not a consistent backup. The complete stopped storage volume is the offline backup unit; `shared/` is outside it and must be backed up separately if desired.

The examples below use an archive in the repository directory for clarity. Store that archive privately, outside version control, and do not overwrite a live source volume.
Replace `<selected-immutable-image-reference>` below with the locally available standard immutable image reference selected for this deployment. The archive helper neither changes the deployment image nor pulls a mutable tag.


### POSIX shell

```text
docker compose down                         # deliberately no -v
project=omarchy-docker
source_volume=$(docker volume ls --format '{{.Name}}' \
  --filter "label=com.docker.compose.project=$project" \
  --filter 'label=com.docker.compose.volume=omarchy-storage')
test -n "$source_volume"
docker run --rm --entrypoint tar -v "$source_volume:/storage:ro" -v "$PWD:/backup" <selected-immutable-image-reference> \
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
docker run --rm --entrypoint tar -v "$restore_volume:/storage" -v "$PWD:/backup:ro" <selected-immutable-image-reference> \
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
docker run --rm --entrypoint tar -v "${sourceVolume}:/storage:ro" -v "${PWD}:/backup" <selected-immutable-image-reference> `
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
docker run --rm --entrypoint tar -v "${restoreVolume}:/storage" -v "${PWD}:/backup:ro" <selected-immutable-image-reference> `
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

The complete guest/lifecycle test suite requires Linux (`fcntl` storage locking). Run it in the built image without KVM, networking, secrets, or a guest disk:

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

Native Windows host setup is covered separately by `.github/workflows/windows-setup.yml`, called by the push/PR `Checks` workflow. It requires Python and the real Docker Compose CLI before running the host/session suites. The PowerShell entrypoint regressions exercise both Windows PowerShell and PowerShell Core with disposable project directories, argument boundaries, interpreter discovery, preserved application exit statuses, and Windows credential ACLs. The launcher must probe interpreter availability before starting setup: a broken Store alias may fall back, but a real setup operation must never be repeated merely because it failed.

For the Windows entrypoint regression suite locally:

```text
py -3 -m unittest discover -s tests -p test_setup_windows.py -v
```

This is host-tool coverage, not Windows guest/GPU/browser qualification. It neither changes certificate trust nor boots a VM.

The reusable `Security` workflow scans all reachable Git history with a checksum-verified pinned Gitleaks binary. Any finding or scanner/report failure blocks the check. Only a redacted location report is uploaded; raw scanner output and detected values are deleted on the runner.

Relevant source/setup/build changes run `.github/workflows/image-checks.yml`: build the standard Linux/AMD64 image locally without registry credentials or publication, execute real host `init` and `doctor` operations against a UUID-named disposable project, and scan the resulting immutable image ID. The setup smoke is loopback-only, does not start a guest, refuses pre-existing containers/volumes for its identity, and removes only its own project resources. The checksum-verified pinned Trivy policy fails on scanner/schema errors and fixable `CRITICAL` vulnerabilities; every severity and unfixed finding remains represented in the redacted artifact. `.github/workflows/build-matrix.yml` repeats this weekly for Linux/ARM64 and WSL GPU image variants; manual `Checks` dispatch can request the heavy matrix.

The aggregate workflow also runs `tools/ci_static.py` with pinned Ruff 0.14.14 correctness rules targeting Python 3.10 and the hosted runner's ShellCheck, then validates every workflow with a checksum-verified pinned actionlint 1.7.12 binary. The scope is syntax, undefined-name/control-flow correctness, shell warnings, and workflow semantics; formatting and broad style rewrites are deliberately excluded.

`.github/workflows/vm-integration.yml` is limited to relevant trusted `main` pushes, a weekly schedule, and manual dispatch. It requires a Linux/AMD64 Docker daemon with `KVM_GET_API_VERSION=12`; there is no TCG fallback. The workflow builds and vulnerability-scans the exact source image, completes a fresh install in a UUID-named disposable project, verifies the exported public CA and authenticated HTTPS routes, and proves machine identity, package/receipt digests, and a Btrfs home marker across a graceful container restart and forced recreation. Cleanup is label/name scoped to that fixture. Its uploaded JSON contains hashes, status codes, bounded resource/checkpoint observations, and a sanitized failure phase/error; it excludes credentials, private keys, guest disks, and complete command logs.

The VM job owns an ephemeral GitHub-hosted runner: it removes unused Android/.NET/Haskell/Swift/Java/Rust SDKs, CodeQL bundles, Homebrew, and Conda, retains Docker/system Python/C/C++ build tools/swap, and requires at least 40 GiB free before building. After loading the runtime image and exporting its GitHub Actions build cache, it prunes only the selected builder's cache before starting the VM; the loaded image is retained. These reclamation steps refuse non-hosted runners and never run against an operator workstation. On failure, the owned fixture records bounded disk capacity/checkpoint/SSH-port observations and fixed log-error classifications before cleanup, rather than uploading complete logs or storage.

The bootstrap image layer upgrades all already-installed Debian packages before installing runtime dependencies. This avoids retaining fixable inherited-base vulnerabilities merely because those packages were not named in `apt-get install`. Scheduled image builds bypass layer caches to refresh those packages; immutable base references and payload checksums remain pinned.

Linux behavior CI explicitly selects Python 3.12 and Node.js 24. The stable `Required CI` aggregate requires successful mandatory jobs and validates selected-versus-skipped image/Windows jobs. The repository enforces full commit-SHA action pins, read-only default tokens, and no workflow pull-request approval. Enforcing `Required CI` as a merge requirement remains blocked by GitHub's private-repository plan: branch protection and ruleset APIs return HTTP 403 requesting a plan upgrade or public visibility. Neither billing nor visibility is changed by this project automation.

The executable backend probes are included in `.omarchy-media/`. They require host Python with `websocket-client` and `Pillow`, host FFmpeg, Docker access, and a ready disposable test guest. Run from the repository root, replacing the container, origin, username, and password-file path:

```text
python .omarchy-media/run.py --container TEST_CONTAINER --origin https://HOST:PORT --user WEB_USERNAME --password-file ./secrets/web_password --case clipboard
```

Repeat with `--case audio` for playback and microphone or `--case webcam` for the virtual camera. These probes change clipboard contents and exercise real guest audio/video devices; do not use an active personal desktop. They explicitly trust a temporary copy of the guest's public CA, never bypass TLS or modify browser trust, and write their measured outcome to `validation/backend-CASE.json`. A recorded failure is not a passing acceptance result.

## Acceptance scenarios and release status

Every row below remains an acceptance requirement. “Unverified” means no claim of success; it does not reduce the requirement.

| Scenario | Required observable outcome | Current status |
|---|---|---|
| Fresh install | On empty dedicated KVM storage without `/dev/dri`, official Omarchy installs without console typing; root is Btrfs; automatic stock Hyprland and browser desktop reach ready. | **Backend setup verified; physical browser qualification remains separate.** The final helper-driven empty-storage KVM `up` reached healthy `ready` in 336.54 seconds using the verified read-only ISO cache, including native packages and the observed controlled reboot, without manual guest fixes. The custom module, full webcam lifecycle, remoting restart/recovery and public-CA export passed. [Current setup evidence](validation/setup-fresh-install.json). Earlier Btrfs, stock Hyprland, guest Docker, media removal and decoded desktop evidence is retained below; this duration is one cached-install observation, not a performance guarantee. |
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
- A TERM-resistant session-check fault on a disposable, previously ready KVM guest exhausted the production 600-second startup gate, reaped all 27 blocked remote commands, and preserved machine/package/receipt identity and the package log. Restoring the checker and restarting the same disk returned to ready with authenticated HTTPS and desktop responses. The recurring-health probe's 17-second budget also reaped a real stalled guest command. TLS-validated Chrome connected to the 1280×720 noVNC framebuffer during failure; interactive VT recovery is not claimed. See [readiness deadline evidence](validation/readiness-deadline.json).
- Matching-module interactive migration was also a real no-op: the hidden sudo prompt passed, boot ID was unchanged, and no native camera-package transaction was added. See [idempotence evidence](validation/camera-upgrade-noop.json).
- Final empty-storage setup and post-remoting-restart webcam checks passed. An immediate probe during the intentional service restart saw the transient failed status; ordinary readiness waiting recovered without repair/reset before the complete probe passed. Public-CA export printed its exact fingerprint without installing trust. See [fresh-install evidence](validation/setup-fresh-install.json).
- The published private prerelease's actual registry manifests, digest lock, checksums and extracted standalone KVM/WSL bundle initialization were verified. Publication checked package privacy with `GITHUB_TOKEN`. Existing local credentials lacked GHCR access; no local pull/boot of that registry image or credential changes are claimed. Runtime acceptance used the local source build. See [release evidence](validation/private-release.json).
- The expanded [full hosted CI run](https://github.com/lvmiller/omarchy-docker/actions/runs/38109796495) passed Linux Python/Node behavior, native Windows setup under both PowerShell editions, static/workflow validation, complete-history secret scanning, standard AMD64/ARM64 and WSL image builds/scans, isolated standard-image initialization/doctor, and the strict `Required CI` aggregate. The package-refreshed scans had no fixable critical findings; they still reported unfixed critical/high findings, tracked in [issue #10](https://github.com/lvmiller/omarchy-docker/issues/10). This is not a vulnerability-free claim.
- A separate local lifecycle run of that package-upgraded standard image passed real KVM fresh installation, CA-validated authenticated HTTPS, graceful restart, forced container recreation, stable machine/package/receipt/home-marker checks, and owned-fixture cleanup. Repository merge enforcement remains blocked by the private-repository plan, tracked in [issue #11](https://github.com/lvmiller/omarchy-docker/issues/11); full-SHA action pinning and read-only default workflow permissions are enabled.
- The [hosted Linux/AMD64 KVM lifecycle run](https://github.com/lvmiller/omarchy-docker/actions/runs/38111791200) subsequently passed the exact image build/scan, real KVM API, fresh guest installation, all three authenticated HTTPS checkpoints, restart/recreation persistence assertions, and scoped cleanup in an 11m20s job. Its report records three distinct boot hashes and a recreated container while retaining the machine, package, receipt, and home-marker digests. This qualifies headless Linux KVM lifecycle behavior, not physical Linux GPU, interactive browser, or media behavior.

- Fresh-install acquisition was exercised through the real supervisor/upstream `execve` boundary with its inherited exclusive storage claim. The read-only cache supplied the pinned 6,185,304,064-byte official ISO; verification completed and the guest advanced into installation/configuration. This observation does not by itself qualify subsequent provisioning or media.

- The hosted release gate passed all 130 Python behavioral tests without skips and all six Node keyboard tests, plus Compose and both-target Dockerfile checks. Local Windows helper/Compose suites and the actual WSL `/dev/dxg`/read-only-library doctor passed; the socketless Linux gate's Docker-CLI skips and its initial missing-curl fixture error are documented in [local gate evidence](validation/setup-final-gates.json). These checks do not replace actual desktop/media runs.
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

Remaining release gates: the faster-desktop targets and permanent client-attachment geometry reconciliation; physical Windows Chrome/Edge use, browser clipboard and physical audio/microphone/webcam behavior and revocation; five-minute interactive development exercise; supported **kernel-changing** update/media continuity; another physical LAN client; other Windows GPU/driver combinations; Linux physical desktop/GPU qualification; native macOS and Linux ARM64 execution; Firefox/Safari compatibility. User browser/host trust remains unchanged; isolated Chromium keyboard/performance/recovery evidence is not full browser/media qualification. Hosted Linux headless KVM lifecycle evidence is recorded above; no physical Linux GPU, Mac, or ARM runtime host was available. These missing prerequisites are not substituted with build success or a different desktop.
