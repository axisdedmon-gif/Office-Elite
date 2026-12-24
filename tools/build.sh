#!/bin/bash
# The whole app from nothing: tools/build.sh aarch64|x86_64 VERSION CODE OUT.apk
# aarch64 is for phones and tablets; x86_64 is for the Android emulator and Chromebooks.
set -euo pipefail
ARCH=$1 VERSION=$2 CODE=$3 OUT=$(realpath -m "$4"); cd "$(dirname "$0")/.."; W=$PWD/work; mkdir -p "$W/dl"
export DL=${DL:-$W/dl} MAMBA_ROOT_PREFIX=${MAMBA_ROOT_PREFIX:-$W/mamba}
say() { printf '\n== %s\n' "$*"; }
say "toolkit"
if [ ! -x "$W/bin/micromamba" ]; then
    curl -fsSL --retry 4 -o "$W/mm.tar.bz2" https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-1.tar.bz2
    echo "ac4e93e4e20c41525042e7c789efc6a3a615a954dfed52afebe83ddafe4199ad  $W/mm.tar.bz2" | sha256sum -c --quiet
    tar xjf "$W/mm.tar.bz2" -C "$W" bin/micromamba
fi
ENV=${TOOLKIT:-/opt/office-elite-android}/$ARCH/runtime                  # a neutral place, since its name ends up inside the parts
mkdir -p "$(dirname "$ENV")"
P=linux-64; [ "$ARCH" = x86_64 ] || P=linux-aarch64
[ -e "$ENV/conda-meta/history" ] || "$W/bin/micromamba" create -y -q -p "$ENV" --platform $P --file "tools/toolkit-$ARCH.lock" 2>&1 | grep -v "ELF\|Syntax error" || true
[ -e "$ENV/lib/libgtk-3.so.0" ] || { echo "the toolkit could not be fetched"; exit 1; }
say "display"
tools/display.sh "$ARCH" "$ENV" "$W/native-$ARCH" > "$W/display-$ARCH.log" 2>&1 || { tail -40 "$W/display-$ARCH.log"; exit 1; }
say "screen keeper and compatibility layer"
N=$W/native-$ARCH; CC=$ARCH-linux-gnu-gcc
$CC -O2 -Wall -o "$N/screen" native/screen.c -I"$ENV/include" -L"$ENV/lib" -Wl,-rpath-link,"$ENV/lib" -Wl,--allow-shlib-undefined -lX11 -lXext -lXtst -lXdamage -lXfixes -lXrandr -s
$CC -O2 -Wall -shared -fPIC -o "$N/libshim.so" native/shim.c -ldl -s -Wl,-z,initfirst
say "parts"
python3 tools/runtime.py "$ARCH" "$ENV" "$N" "$W/out-$ARCH"
say "app"
tools/apk.sh "$ARCH" "$W/out-$ARCH" "$OUT" "$VERSION" "$CODE"
