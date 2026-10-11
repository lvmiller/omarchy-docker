#!/usr/bin/env bash
set -Eeuo pipefail

prefix=/opt/omarchy/graphics
versions=/build/versions.json
jobs=${BUILD_JOBS:-4}
mkdir -p /build/src "$prefix"
export PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
export LD_LIBRARY_PATH="$prefix/lib"

fetch_archive() {
  local component=$1 url sha
  url=$(jq -er ".wsl_graphics.$component.url" "$versions")
  sha=$(jq -er ".wsl_graphics.$component.sha256" "$versions")
  curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 30 --max-time 900 "$url" -o "/build/$component.tar.xz"
  printf '%s  %s\n' "$sha" "/build/$component.tar.xz" | sha256sum --check --strict
  mkdir "/build/src/$component"
  tar -xf "/build/$component.tar.xz" -C "/build/src/$component" --strip-components=1
  rm "/build/$component.tar.xz"
}

case "${1:?Specify mesa, virgl, qemu or probe build phase}" in
mesa)
fetch_archive mesa
patch --batch --fuzz=0 -d /build/src/mesa -p1 < /build/mesa-d3d12-fence-fd.patch
meson setup /build/mesa /build/src/mesa --buildtype=release --prefix="$prefix" --libdir=lib \
  -Dplatforms=[] -Degl-native-platform=surfaceless -Dgallium-drivers=d3d12 \
  -Dvulkan-drivers=[] -Dgallium-rusticl=false -Dgallium-va=disabled -Dgallium-vdpau=disabled \
  -Dvideo-codecs=[] -Dllvm=disabled -Dglx=disabled -Dglvnd=enabled \
  -Degl=enabled -Dgbm=enabled -Dgles1=disabled -Dgles2=enabled \
  -Dbuild-tests=false -Dlibunwind=disabled -Dlmsensors=disabled
meson compile -C /build/mesa -j "$jobs"
meson install -C /build/mesa

;;
virgl)
repository=$(jq -er .wsl_graphics.virglrenderer.repository "$versions")
commit=$(jq -er .wsl_graphics.virglrenderer.commit "$versions")
git init /build/src/virglrenderer
git -C /build/src/virglrenderer remote add origin "$repository"
git -C /build/src/virglrenderer fetch --depth=1 origin "$commit"
git -C /build/src/virglrenderer checkout --detach "$commit"
meson setup /build/virgl /build/src/virglrenderer --buildtype=release --prefix="$prefix" --libdir=lib \
  -Dplatforms=egl -Dvenus=false -Ddrm-renderers=[] -Dvideo=false -Dtests=false
meson compile -C /build/virgl -j "$jobs"
meson install -C /build/virgl

;;
qemu)
fetch_archive qemu
patch --batch --fuzz=0 -d /build/src/qemu -p1 < /build/qemu-wsl-surfaceless.patch
mkdir /build/qemu
cd /build/qemu
/build/src/qemu/configure --prefix="$prefix" --libdir="$prefix/lib" \
  --target-list=x86_64-softmmu --disable-docs --disable-tools --disable-guest-agent \
  --disable-user --disable-modules --disable-gtk --disable-sdl --disable-spice \
  --disable-dbus-display --disable-rust --disable-werror \
  --enable-opengl --enable-virglrenderer --enable-vnc --enable-vnc-jpeg --enable-png \
  --enable-virtfs --enable-kvm --enable-tcg --enable-linux-aio --enable-linux-io-uring \
  --enable-slirp --enable-attr --enable-cap-ng
ninja -j "$jobs"
ninja install

;;
probe)
read -r -a probe_flags <<< "$(pkg-config --cflags --libs virglrenderer epoxy egl)"
cc -O2 -Wall -Wextra -Werror /build/virgl-probe.c -o "$prefix/bin/virgl-probe" \
  -I/build/src/virglrenderer/src "${probe_flags[@]}"
install -d "$prefix/share/licenses"
install -m 644 /build/src/mesa/docs/license.rst "$prefix/share/licenses/Mesa.txt"
install -m 644 /build/src/virglrenderer/COPYING "$prefix/share/licenses/virglrenderer.txt"
install -m 644 /build/src/qemu/COPYING "$prefix/share/licenses/QEMU.txt"
install -m 644 "$versions" "$prefix/versions.json"
# Headers and build metadata are not runtime dependencies.
rm -rf "$prefix/include" "$prefix/lib/pkgconfig" "$prefix/share/man" "$prefix/share/doc"
;;
*) printf '%s\n' 'Unknown graphics build phase' >&2; exit 1 ;;
esac
