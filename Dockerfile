# syntax=docker/dockerfile:1
FROM caddy:2@sha256:f2a1290d0463aad60660d4ec134943f183ee2a5f6c3eb7bf32dd984f2f020772 AS caddy
FROM qemux/qemu:7.50@sha256:e7f6fda52503a546fd649670ba46e4bc23dc6dcef275bc3fac48877fbbc430df AS bootstrap

COPY --from=caddy /usr/bin/caddy /usr/bin/caddy
COPY versions.json /opt/omarchy/versions.json
COPY patches/ /opt/omarchy/patches/
RUN <<'BUILD'
set -eu
apt-get update
apt-get install -y --no-install-recommends openssh-client openssl patch
apt-get clean
rm -rf /var/lib/apt/lists/*
patch --batch --fuzz=0 -d / -p1 < /opt/omarchy/patches/qemu-vnc-loopback.patch
patch --batch --fuzz=0 -d / -p1 < /opt/omarchy/patches/qemu-console-auth.patch
mkdir -p /opt/omarchy/payload /usr/share/licenses/omarchy-docker
url=$(jq -r .selkies.url /opt/omarchy/versions.json)
sha=$(jq -r .selkies.sha256 /opt/omarchy/versions.json)
curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 30 --max-time 900 "$url" -o /opt/omarchy/payload/selkies.pkg.tar.zst
printf '%s  %s\n' "$sha" /opt/omarchy/payload/selkies.pkg.tar.zst | sha256sum --check --strict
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

FROM lifecycle
COPY --chmod=755 guest/ /opt/omarchy/guest/
