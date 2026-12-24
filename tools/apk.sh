#!/bin/bash
# Puts the app together: apk.sh ARCH PARTS OUT.apk VERSION CODE
# Signs with the key in KEYSTORE (file), KEYSTORE_PASSWORD, KEY_ALIAS, KEY_PASSWORD; without one, with a throw-away key for testing.
set -euo pipefail
ARCH=$1 PARTS=$(realpath "$2") OUT=$(realpath -m "$3") VERSION=$4 CODE=$5; HERE=$(cd "$(dirname "$0")/.." && pwd); W=$HERE/work/apk-$ARCH
ABI=arm64-v8a; [ "$ARCH" = aarch64 ] || ABI=$ARCH
SDK=${ANDROID_HOME:-/usr/lib/android-sdk}
BT=$(ls -d "$SDK"/build-tools/3[4-9]* 2>/dev/null | sort -V | tail -1 || true)          # the newest tools, or the ones on the PATH
[ -z "$BT" ] || export PATH=$BT:$PATH
JAR=$( (ls "$SDK"/platforms/android-3[4-9]/android.jar "$SDK"/platforms/android-23/android.jar 2>/dev/null || true) | head -1)
echo "using $JAR and ${BT:-the installed tools}"
rm -rf "$W"; mkdir -p "$W"/{res,gen,classes,dex,assets,lib/$ABI}
aapt2 compile --dir "$HERE/android/res" -o "$W/res.zip"
cp "$HERE/android/AndroidManifest.xml" "$W/"
case $JAR in *android-23*) sed -i 's/ android:requestLegacyExternalStorage="true"//' "$W/AndroidManifest.xml" ;; esac      # only matters on Android 10; that old kit does not know it
aapt2 link -o "$W/base.apk" -I "$JAR" --manifest "$W/AndroidManifest.xml" --java "$W/gen" --min-sdk-version 26 --target-sdk-version 36 \
    --version-name "$VERSION" --version-code "$CODE" "$W/res.zip"
javac -nowarn -Xlint:-options -source 8 -target 8 -bootclasspath "$JAR" -d "$W/classes" $(find "$HERE/android/src" "$W/gen" -name '*.java')
if command -v d8 >/dev/null; then
    d8 --release --min-api 26 --lib "$JAR" --output "$W/dex" $(find "$W/classes" -name '*.class')
else
    dalvik-exchange --dex --min-sdk-version=26 --output="$W/dex/classes.dex" "$W/classes"
fi
(cd "$PARTS/parts"; find . -type f | LC_ALL=C sort | sed 's|^\./||' | zip -q -9 -X "$W/assets/parts.zip" -@)
cp "$PARTS/version" "$W/assets/version"
cp "$PARTS"/jni/*.so "$W/lib/$ABI/"
cp "$W/base.apk" "$W/all.apk"
(cd "$W/dex"; zip -q -X "$W/all.apk" classes.dex)
(cd "$W"; zip -q -X -0 all.apk assets/parts.zip assets/version; zip -q -X -9 all.apk lib/"$ABI"/*.so)
if unzip -v "$W/all.apk" resources.arsc | grep -q Defl; then      # Android wants this one stored as it is
    (cd "$W"; unzip -qo all.apk resources.arsc; zip -q -d all.apk resources.arsc; zip -q -X -0 all.apk resources.arsc)
fi
zipalign -f 4 "$W/all.apk" "$W/aligned.apk"
if [ -z "${KEYSTORE:-}" ]; then
    echo "NOTE: no signing key given; signing with a throw-away key, for testing only"
    KEYSTORE=$W/test.jks KEYSTORE_PASSWORD=testing KEY_ALIAS=test KEY_PASSWORD=testing
    keytool -genkeypair -keystore "$KEYSTORE" -storepass testing -keypass testing -alias test -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Test" 2>/dev/null
fi
export KEYSTORE_PASSWORD KEY_PASSWORD; KEY_PASSWORD=${KEY_PASSWORD:-$KEYSTORE_PASSWORD}
mkdir -p "$(dirname "$OUT")"
apksigner sign --ks "$KEYSTORE" --ks-key-alias "$KEY_ALIAS" --ks-pass env:KEYSTORE_PASSWORD --key-pass env:KEY_PASSWORD --out "$OUT" "$W/aligned.apk"
rm -f "$OUT.idsig"
apksigner verify --min-sdk-version 26 --print-certs "$OUT" | grep -i "SHA-256\|DN" | head -2
ls -la "$OUT"
