#!/bin/bash
# Builds the program's own small display (Xvfb, which draws into memory) for a phone.
# usage: display.sh aarch64|x86_64 ENV OUT      ENV: the folder with the toolkit and its headers
set -euo pipefail
ARCH=$1 ENV=$2 OUT=$(realpath -m "$3"); HERE=$(cd "$(dirname "$0")/.." && pwd)
DL=${DL:-$HERE/work/dl} W=$HERE/work/display-$ARCH; HOST=$ARCH-linux-gnu; J=$(nproc)
[ ! -e "$OUT/Xvfb" ] || [ ! -e "$OUT/us.xkm" ] || exit 0
rm -rf "$W"; mkdir -p "$W" "$OUT" "$DL"
while read -r sum url; do
    f=$DL/$(basename "$url")
    [ -e "$f" ] || curl -fsSL --retry 4 -o "$f" "$url"
    echo "$sum  $f" | sha256sum -c --quiet
done < "$HERE/tools/sources.txt"
for t in "$DL"/*.tar.*; do tar xf "$t" -C "$W"; done
cd "$W"; P=$W/prefix; mkdir -p "$P/lib/pkgconfig"
export CC=$HOST-gcc AR=$HOST-ar STRIP=$HOST-strip PKG_CONFIG_PATH= PKG_CONFIG_LIBDIR=$P/lib/pkgconfig:$P/share/pkgconfig:$ENV/lib/pkgconfig:$ENV/share/pkgconfig
export CFLAGS="-O2 -fPIC -ffile-prefix-map=$W=. -I$ENV/include" LDFLAGS="-L$ENV/lib -Wl,-rpath-link,$ENV/lib -Wl,--allow-shlib-undefined"
(cd xtrans-*; ./configure --host=$HOST --prefix="$P" >/dev/null; make -s install >/dev/null)
(cd libfontenc-*; ./configure --host=$HOST --prefix="$P" --disable-shared --enable-static >/dev/null; make -sj$J install >/dev/null 2>&1)
(cd libXfont2-*; ./configure --host=$HOST --prefix="$P" --disable-shared --enable-static --disable-freetype --disable-fc --disable-devel-docs --without-xmlto --without-bzip2 >/dev/null; make -sj$J install >/dev/null 2>&1)
cat > cross.txt <<X
[binaries]
c = '$HOST-gcc'
ar = '$HOST-ar'
strip = '$HOST-strip'
pkg-config = 'pkg-config'
[properties]
needs_exe_wrapper = true
[built-in options]
c_args = ['-O2', '-ffile-prefix-map=$W=.', '-I$ENV/include', '-I$P/include']
c_link_args = ['-Wl,--push-state,--no-as-needed,-lz,--pop-state', '-L$ENV/lib', '-Wl,-rpath-link,$ENV/lib', '-Wl,--allow-shlib-undefined']
[host_machine]
system = 'linux'
cpu_family = '$ARCH'
cpu = '$ARCH'
endian = 'little'
X
unset CFLAGS LDFLAGS CC AR STRIP
(cd libxcvt-*; meson setup b --cross-file ../cross.txt --prefix="$P" --libdir=lib --default-library=static >/dev/null; ninja -C b install >/dev/null)
cd xorg-server-*; patch -sp1 < "$HERE/native/display.patch"
meson setup b --cross-file ../cross.txt --prefix=/oe --libdir=lib --buildtype=release -Dxorg=false -Dxvfb=true -Dxnest=false -Dxephyr=false -Dglamor=false -Dglx=false \
    -Dxdmcp=false -Dxdm-auth-1=false -Dsecure-rpc=false -Dipv6=false -Dpciaccess=false -Dudev=false -Dudev_kms=false -Dhal=false -Dsystemd_logind=false \
    -Dxf86-input-inputtest=false -Ddri1=false -Ddri2=false -Ddri3=false -Ddrm=false -Dagp=false -Dmitshm=false -Dxselinux=false -Dsha1=libcrypto -Dxvmc=false -Dxv=false -Ddga=false -Dvgahw=false \
    -Dlinux_apm=false -Dlinux_acpi=false -Ddocs=false -Ddevel-docs=false -Ddocs-pdf=false -Dxkb_dir=/oe/xkb -Dxkb_output_dir=/oe/xkb -Dxkb_bin_dir=/oe/bin -Dlog_dir=/oe -Ddefault_font_path=built-ins \
    -Dinput_thread=false >"$W/meson.log" || { tail -30 "$W/meson.log"; exit 1; }
ninja -C b hw/vfb/Xvfb > "$W/ninja.log" 2>&1 || { grep -A8 "error\|undefined" "$W/ninja.log" | head -60; exit 1; }
$HOST-strip -o "$OUT/Xvfb" b/hw/vfb/Xvfb; patchelf --remove-rpath "$OUT/Xvfb"
setxkbmap -layout us -model pc105 -print 2>/dev/null | xkbcomp -w0 -xkm - "$OUT/us.xkm" 2>/dev/null || printf 'xkb_keymap { xkb_keycodes { include "evdev+aliases(qwerty)" }; xkb_types { include "complete" }; xkb_compat { include "complete" }; xkb_symbols { include "pc+us+inet(evdev)" }; xkb_geometry { include "pc(pc105)" }; };' | xkbcomp -w0 -I/usr/share/X11/xkb -xkm - "$OUT/us.xkm"
ls -la "$OUT"
