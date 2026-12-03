# syntax=docker/dockerfile:1
FROM caddy:2@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b AS caddy

# This stage is built only by the explicit wsl-gpu target. The ordinary image
# keeps its pinned upstream graphics stack, including native Linux support.
FROM debian:trixie-slim@sha256:a29215f6a35e51e22adffa17f89e9d2ef06214e64a2bad10d765c46aea49f11f AS wsl-graphics
ARG BUILD_JOBS=4
RUN test "$(dpkg --print-architecture)" = amd64 \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential ca-certificates curl git jq patch xz-utils pkg-config meson ninja-build \
       python3-venv python3-mako python3-ply python3-yaml python3-packaging python3-setuptools \
       python3-pyparsing bison flex directx-headers-dev spirv-tools spirv-headers glslang-tools \
       libdrm-dev libepoxy-dev libegl-dev libglvnd-dev libexpat1-dev libzstd-dev libelf-dev \
       libglib2.0-dev libpixman-1-dev libpng-dev libjpeg-dev zlib1g-dev \
       libcap-ng-dev libattr1-dev libaio-dev liburing-dev libslirp-dev libfdt-dev libgnutls28-dev \
    && rm -rf /var/lib/apt/lists/*
COPY versions.json /build/versions.json
COPY --chmod=755 graphics/build.sh /build/build.sh
COPY patches/mesa-d3d12-fence-fd.patch /build/mesa-d3d12-fence-fd.patch
RUN /build/build.sh mesa
RUN /build/build.sh virgl
COPY patches/qemu-wsl-surfaceless.patch /build/qemu-wsl-surfaceless.patch
RUN /build/build.sh qemu
COPY graphics/virgl-probe.c /build/virgl-probe.c
RUN /build/build.sh probe

FROM qemux/qemu:7.50@sha256:e7f6fda52503a546fd649670ba46e4bc23dc6dcef275bc3fac48877fbbc430df AS bootstrap

COPY --from=caddy /usr/bin/caddy /usr/bin/caddy
COPY versions.json /opt/omarchy/versions.json
COPY patches/ /opt/omarchy/patches/
COPY --chmod=755 tools/build_camera_package.py /opt/omarchy/build_camera_package.py
RUN <<'BUILD'
set -eu
apt-get update
apt-get upgrade -y --no-install-recommends
apt-get install -y --no-install-recommends ca-certificates curl jq openssh-client openssl patch python3 zstd
apt-get clean
rm -rf /var/lib/apt/lists/*
patch --batch --fuzz=0 -d / -p1 < /opt/omarchy/patches/qemu-vnc-loopback.patch
patch --batch --fuzz=0 -d / -p1 < /opt/omarchy/patches/qemu-console-auth.patch
mkdir -p /opt/omarchy/payload /usr/share/licenses/omarchy-docker
url=$(jq -r .selkies.url /opt/omarchy/versions.json)
sha=$(jq -r .selkies.sha256 /opt/omarchy/versions.json)
curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 30 --max-time 900 "$url" -o /opt/omarchy/payload/selkies.pkg.tar.zst
printf '%s  %s\n' "$sha" /opt/omarchy/payload/selkies.pkg.tar.zst | sha256sum --check --strict
python3 /opt/omarchy/build_camera_package.py \
  --versions /opt/omarchy/versions.json \
  --patch /opt/omarchy/patches/v4l2loopback-camera-privacy.patch \
  --output /opt/omarchy/payload/camera.pkg.tar.zst \
  --manifest /opt/omarchy/payload/camera-manifest.json
curl --fail --location https://raw.githubusercontent.com/qemus/qemu/v7.50/license.md -o /usr/share/licenses/omarchy-docker/qemu.txt
curl --fail --location https://raw.githubusercontent.com/caddyserver/caddy/v2.11.7/LICENSE -o /usr/share/licenses/omarchy-docker/caddy.txt
curl --fail --location https://raw.githubusercontent.com/selkies-project/selkies/2.0.0/LICENSE -o /usr/share/licenses/omarchy-docker/selkies.txt
BUILD

FROM bootstrap AS lifecycle
COPY --chmod=755 src/ /opt/omarchy/src/
COPY templates/ /opt/omarchy/templates/
COPY web/ /opt/omarchy/web/
COPY --chmod=755 src/install.sh /run/install.sh
ENV CPU_CORES=4 RAM_SIZE=8G DISK_SIZE=64G KVM=N GPU=N USERNAME=omarchy
EXPOSE 8443
HEALTHCHECK --interval=30s --timeout=25s --start-period=2m --retries=3 CMD ["/opt/omarchy/src/healthcheck.sh"]
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "/opt/omarchy/src/entry.sh"]

FROM lifecycle AS runtime
COPY --chmod=755 guest/ /opt/omarchy/guest/

FROM runtime AS wsl-gpu
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libepoxy0 libegl1 libopengl0 libdrm2 libexpat1 libzstd1 libelf1t64 \
       libpng16-16t64 libjpeg62-turbo libcap-ng0 libaio1t64 liburing2 libslirp0 libfdt1 libgnutls30t64 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY --from=wsl-graphics /opt/omarchy/graphics/ /opt/omarchy/graphics/
RUN patch --batch --fuzz=0 -d / -p1 < /opt/omarchy/patches/qemus-wsl-display.patch

FROM runtime AS final
